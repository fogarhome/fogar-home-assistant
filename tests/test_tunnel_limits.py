"""`call_service` through the tunnel: one entity, exposed to Assist, only its service's parameters.

Against HA's real WebSocket API (http and websocket_api on 127.0.0.1), as the "Fogar" user.
"""

import asyncio
from types import SimpleNamespace

import pytest

from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.fogar.bridge import FogarBridge
from custom_components.fogar.const import CONF_TOKEN, CONF_URL, DOMAIN
from custom_components.fogar.ha_user import async_get_access_token
from tests.test_tunnel import fast_backoff, gateway  # noqa: F401


@pytest.fixture(autouse=True)
def no_blueprints():
    from unittest.mock import AsyncMock, patch

    with patch(
        "homeassistant.components.blueprint.models.DomainBlueprints.async_populate",
        AsyncMock(),
    ):
        yield


async def _next(gw, kind: str) -> dict:
    while True:
        msg = await asyncio.wait_for(gw.inbox.get(), 10)
        if msg.get("type") == kind:
            return msg


@pytest.fixture
async def home(hass: HomeAssistant, aiohttp_server, socket_enabled):
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "websocket_api", {})
    server = await aiohttp_server(hass.http.app)
    hass.config.api = SimpleNamespace(port=server.port, use_ssl=False)
    assert await async_setup_component(
        hass, "input_boolean", {"input_boolean": {"visible": {}, "hidden": {}, "garage": {}}}
    )
    assert await async_setup_component(
        hass,
        "alarm_control_panel",
        {
            "alarm_control_panel": [
                {"platform": "manual", "name": "Home", "code": "1234", "arming_time": 0, "delay_time": 0}
            ]
        },
    )
    assert await async_setup_component(
        hass,
        "script",
        {
            "script": {
                "with_variable": {
                    "sequence": [
                        {
                            "action": "input_boolean.turn_on",
                            "target": {"entity_id": "{{ target | default('input_boolean.visible') }}"},
                        }
                    ]
                }
            }
        },
    )
    await hass.async_block_till_done()
    area = ar.async_get(hass).async_create("Garage")
    er.async_get(hass).async_update_entity("input_boolean.garage", area_id=area.id)
    for entity_id in ("input_boolean.visible", "alarm_control_panel.home", "script.with_variable"):
        async_expose_entity(hass, "conversation", entity_id, True)
    for entity_id in ("input_boolean.hidden", "input_boolean.garage"):
        async_expose_entity(hass, "conversation", entity_id, False)
    entry = MockConfigEntry(domain=DOMAIN, version=2, data={CONF_URL: "http://gw", CONF_TOKEN: "fgr_x"})
    entry.add_to_hass(hass)
    return SimpleNamespace(area=area, entry=entry)


@pytest.fixture
async def order(hass: HomeAssistant, home, gateway):  # noqa: F811
    bridge = FogarBridge(
        hass, "entry1", gateway.url, "fgr_x", "0.1.0", lambda: None,
        token_provider=lambda: async_get_access_token(hass, home.entry),
    )
    bridge.start()
    await _next(gateway, "ha_ws_opened")
    n = 0

    async def send(payload: dict) -> dict:
        nonlocal n
        n += 1
        await gateway.ws.send_json({"type": "ha_ws", "payload": {**payload, "id": n}})
        while True:
            msg = await _next(gateway, "ha_ws")
            if msg["payload"].get("id") == n and msg["payload"]["type"] == "result":
                await hass.async_block_till_done()
                return msg["payload"]

    yield send
    await bridge.stop()


def _on(hass: HomeAssistant, entity_id: str) -> bool:
    return hass.states.get(entity_id).state == "on"


def _turn_on(target: object, **data: object) -> dict:
    payload = {"type": "call_service", "domain": "input_boolean", "service": "turn_on", "target": target}
    if data:
        payload["service_data"] = data
    return payload


async def test_one_exposed_entity_goes_through(hass: HomeAssistant, order) -> None:
    reply = await order(_turn_on({"entity_id": "input_boolean.visible"}))
    assert reply["success"] is True
    assert _on(hass, "input_boolean.visible")


@pytest.mark.parametrize(
    "payload",
    [
        _turn_on({"entity_id": "input_boolean.hidden"}),
        _turn_on({"entity_id": "all"}),
        _turn_on({"entity_id": ["input_boolean.visible", "input_boolean.hidden"]}),
        _turn_on({"entity_id": "input_boolean.visible, input_boolean.hidden"}),
        _turn_on({"entity_id": "input_boolean.visible", "area_id": "garage"}),
        _turn_on({"area_id": "garage"}),
        _turn_on({"entity_id": "input_boolean.visible"}, area_id="garage"),
        _turn_on({"entity_id": "input_boolean.visible"}, entity_id="input_boolean.hidden"),
        _turn_on({"entity_id": "input_boolean.visible"}, label_id="x", device_id="y", floor_id="z"),
        {"type": "call_service", "domain": "input_boolean", "service": "turn_on",
         "service_data": {"entity_id": "input_boolean.hidden"}},
        {"type": "call_service", "domain": "input_boolean", "service": "turn_on"},
        {"type": "call_service", "domain": "light", "service": "turn_on",
         "target": {"entity_id": "input_boolean.hidden"}},
    ],
)
async def test_anything_else_is_not_allowed(hass: HomeAssistant, home, order, payload) -> None:
    payload = {**payload}
    if "area_id" in payload.get("target", {}):
        payload["target"] = {**payload["target"], "area_id": home.area.id}
    if "area_id" in payload.get("service_data", {}):
        payload["service_data"] = {**payload["service_data"], "area_id": home.area.id}
    reply = await order(payload)
    assert reply["success"] is False
    assert reply["error"]["code"] == "not_allowed"
    assert not _on(hass, "input_boolean.hidden")
    assert not _on(hass, "input_boolean.garage")


async def test_alarm_code_is_not_allowed(hass: HomeAssistant, order) -> None:
    alarm = "alarm_control_panel.home"
    await hass.services.async_call(
        "alarm_control_panel", "alarm_arm_away", {"entity_id": alarm, "code": "1234"}, blocking=True
    )
    reply = await order(
        {"type": "call_service", "domain": "alarm_control_panel", "service": "alarm_disarm",
         "target": {"entity_id": alarm}, "service_data": {"code": "1234"}}
    )
    assert reply["error"]["code"] == "not_allowed"
    assert hass.states.get(alarm).state == "armed_away"


async def test_script_variables_are_not_allowed(hass: HomeAssistant, order) -> None:
    reply = await order(
        {"type": "call_service", "domain": "script", "service": "turn_on",
         "target": {"entity_id": "script.with_variable"},
         "service_data": {"variables": {"target": "input_boolean.hidden"}}}
    )
    assert reply["error"]["code"] == "not_allowed"
    await hass.async_block_till_done()
    assert not _on(hass, "input_boolean.hidden")


async def test_unknown_keys_do_not_reach_ha(hass: HomeAssistant, order) -> None:
    """The command is rebuilt: extra top-level keys of the gateway's payload never reach HA."""
    reply = await order(
        {**_turn_on({"entity_id": "input_boolean.visible"}), "return_response": True}
    )
    assert reply["success"] is True
    assert reply.get("result", {}).get("response") is None


async def test_unknown_entities_are_not_stored(hass: HomeAssistant, order) -> None:
    """Asking about ids that do not exist does not grow HA's exposure settings."""
    from homeassistant.components.homeassistant.exposed_entities import DATA_EXPOSED_ENTITIES

    before = len(hass.data[DATA_EXPOSED_ENTITIES].entities)
    for n in range(5):
        reply = await order(_turn_on({"entity_id": f"input_boolean.ghost_{n}"}))
        assert reply["error"]["code"] == "not_allowed"
    assert len(hass.data[DATA_EXPOSED_ENTITIES].entities) == before
