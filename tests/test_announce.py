"""`fogar.announce` action (issue #8): the gateway's `POST /home/devices/{id}/say` (§18)."""

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from aiohttp import web

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.fogar.const import (
    CONF_CLIENT_ID,
    CONF_TOKEN,
    CONF_URL,
    DOMAIN,
    REQUESTED_SCOPES,
    SCOPE_ANNOUNCE,
)

from .test_home import TOKEN, _until, device


@pytest.fixture
async def gateway(aiohttp_server, socket_enabled):
    gw = SimpleNamespace(
        devices=[
            device("c-ha", "Home Assistant", client_type="ha"),
            device("c-cocina", "Cocina", client_type="esp32"),
            device("c-salon", "Salón", client_type="tv"),
        ],
        says=[],
        reply=(202, {"ok": True}),
        replies={},  # per device, overrides `reply`
        device_gets=0,
    )

    async def devices(request: web.Request) -> web.Response:
        gw.device_gets += 1
        return web.json_response(gw.devices)

    async def events(request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        await resp.write(b"retry: 1000\n\n")
        await asyncio.sleep(3600)
        return resp

    async def say(request: web.Request) -> web.Response:
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        did = request.match_info["id"]
        gw.says.append((did, await request.json()))
        status, body = gw.replies.get(did, gw.reply)
        return web.json_response(body, status=status)

    app = web.Application()
    app.router.add_get("/home/devices", devices)
    app.router.add_get("/events", events)
    app.router.add_post("/home/devices/{id}/say", say)
    server = await aiohttp_server(app)
    gw.url = f"http://{server.host}:{server.port}"
    return gw


@pytest.fixture
async def setup(hass: HomeAssistant, gateway):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        data={CONF_URL: gateway.url, CONF_CLIENT_ID: "c-ha", CONF_TOKEN: TOKEN},
    )
    entry.add_to_hass(hass)
    with patch("custom_components.fogar.FogarBridge.start"):
        assert await hass.config_entries.async_setup(entry.entry_id)
    await _until(lambda: gateway.device_gets >= 1)
    await hass.async_block_till_done()
    yield entry
    await hass.config_entries.async_unload(entry.entry_id)


def _ha_id(hass: HomeAssistant, fogar_id: str) -> str:
    return dr.async_get(hass).async_get_devices(identifiers={(DOMAIN, fogar_id)})[0].id


async def _announce(hass: HomeAssistant, devices, message="La lavadora ha terminado"):
    await hass.services.async_call(
        DOMAIN, "announce", {"device_id": devices, "message": message}, blocking=True
    )


def test_announce_scope_is_requested() -> None:
    assert SCOPE_ANNOUNCE == "home:announce"
    assert SCOPE_ANNOUNCE in REQUESTED_SCOPES


async def test_announce_says_it_on_one_device(hass, gateway, setup) -> None:
    await _announce(hass, _ha_id(hass, "c-cocina"))
    assert gateway.says == [("c-cocina", {"text": "La lavadora ha terminado"})]


async def test_announce_several_devices_one_call_each(hass, gateway, setup) -> None:
    await _announce(hass, [_ha_id(hass, "c-cocina"), _ha_id(hass, "c-salon")], "  Hola  ")
    assert gateway.says == [("c-cocina", {"text": "Hola"}), ("c-salon", {"text": "Hola"})]


@pytest.mark.parametrize(
    ("status", "body", "key"),
    [
        (409, {"detail": {"code": "device_offline"}}, "announce_device_offline"),
        (409, {"detail": {"code": "device_no_audio"}}, "announce_device_no_audio"),
        (409, {"detail": {"code": "push_disabled"}}, "announce_push_disabled"),
        (503, {"detail": {"code": "tts_unavailable"}}, "announce_tts_unavailable"),
        (403, {"detail": "missing_scope"}, "announce_missing_scope"),
        (403, {"detail": {"code": "device_not_allowed"}}, "announce_device_not_allowed"),
        (404, {"detail": {"code": "device_not_found"}}, "announce_device_not_found"),
        (401, {"detail": "not_authenticated"}, "announce_unauthorized"),
    ],
)
async def test_announce_errors_are_explained(hass, gateway, setup, status, body, key) -> None:
    gateway.reply = (status, body)
    with pytest.raises(ServiceValidationError) as err:
        await _announce(hass, _ha_id(hass, "c-cocina"))
    assert err.value.translation_key == key
    assert "{" not in str(err.value)  # the translation exists and was filled in


async def test_announce_unknown_error_is_a_ha_error(hass, gateway, setup) -> None:
    gateway.reply = (500, {"oops": True})
    with pytest.raises(HomeAssistantError) as err:
        await _announce(hass, _ha_id(hass, "c-cocina"))
    assert err.value.translation_key == "announce_failed"
    assert err.value.translation_placeholders["code"] == "http_500"


async def test_announce_tries_all_devices_and_reports_the_failure(hass, gateway, setup) -> None:
    gateway.replies["c-cocina"] = (409, {"detail": {"code": "device_offline"}})
    with pytest.raises(ServiceValidationError) as err:
        await _announce(hass, [_ha_id(hass, "c-cocina"), _ha_id(hass, "c-salon")])
    assert err.value.translation_key == "announce_device_offline"
    assert [d for d, _ in gateway.says] == ["c-cocina", "c-salon"]  # the living room did speak


async def test_announce_rejects_the_gateway_device(hass, gateway, setup) -> None:
    gw_device = dr.async_get(hass).async_get_devices(identifiers={(DOMAIN, setup.entry_id)})[0]
    with pytest.raises(ServiceValidationError) as err:
        await _announce(hass, gw_device.id)
    assert err.value.translation_key == "announce_not_a_fogar_device"
    assert gateway.says == []


@pytest.mark.parametrize("message", ["", "   ", "x" * 1001])
async def test_announce_validates_the_text_before_calling(hass, gateway, setup, message) -> None:
    with pytest.raises(Exception):  # noqa: B017 - vol.Invalid
        await _announce(hass, _ha_id(hass, "c-cocina"), message)
    assert gateway.says == []


async def test_announce_unreachable_gateway(hass, gateway, setup, monkeypatch) -> None:
    monkeypatch.setattr(setup.runtime_data.home, "_base_url", "http://127.0.0.1:1")
    with pytest.raises(ServiceValidationError) as err:
        await _announce(hass, _ha_id(hass, "c-cocina"))
    assert err.value.translation_key == "announce_unreachable"


async def test_announce_text_is_not_logged(hass, gateway, setup, caplog) -> None:
    caplog.set_level("DEBUG")
    gateway.reply = (409, {"detail": {"code": "device_offline"}})
    with pytest.raises(ServiceValidationError):
        await _announce(hass, _ha_id(hass, "c-cocina"), "texto-secreto-123")
    assert "texto-secreto-123" not in caplog.text
    assert TOKEN not in caplog.text
