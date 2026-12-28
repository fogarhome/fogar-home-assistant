"""What leaves HA through the tunnel: only answers and events of what the gateway asked for.

HA's text is read once at most and only written again when something is removed from it.
"""

import json

import pytest

from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.json import json_dumps

from custom_components.fogar import tunnel as tunnel_module
from custom_components.fogar.tunnel import (
    ALLOWED_EVENTS,
    ALLOWED_TYPES,
    EVENT_RULES,
    RESULT_RULES,
    HaTunnel,
)
from tests.test_tunnel import _next, fast_backoff, gateway, ha, make_bridge  # noqa: F401
from tests.test_tunnel_limits import home, no_blueprints, order  # noqa: F401

STATE = {
    "entity_id": "light.sala",
    "state": "on",
    "attributes": {"friendly_name": "Sala del ñandú 🛋", "brightness": 200},
}
PLAYER = {  # the token only in the picture, as a media player has it
    "entity_id": "media_player.salon",
    "state": "playing",
    "attributes": {
        "entity_picture": "/api/media_player_proxy/media_player.salon?token=tok-player&cache=1",
        "friendly_name": "Salón",
    },
}
CAMERA = {
    "entity_id": "camera.portal",
    "state": "idle",
    "attributes": {
        "access_token": "tok-camara",
        "entity_picture": "/api/camera_proxy/camera.portal?token=tok-camara",
        "friendly_name": "Portal",
    },
}


def _wrapped(data: str) -> str:
    return '{"type":"ha_ws","payload":' + data + "}"


def _result(msg_id: int, result: object) -> str:
    """A `result` as HA writes it (`construct_result_message`)."""
    return f'{{"id":{msg_id},"type":"result","success":true,"result":{json_dumps(result)}}}'


def _event(msg_id: int, event: dict) -> str:
    """An `event` as HA writes it (`cached_event_message`: the `id` goes last)."""
    return f'{{"type":"event","event":{json_dumps(event)},"id":{msg_id}}}'


def _state_changed(state: dict) -> dict:
    return {
        "event_type": "state_changed",
        "data": {"entity_id": state["entity_id"], "old_state": state, "new_state": state},
    }


@pytest.fixture
def tunnel(hass: HomeAssistant):
    for entity_id in ("light.sala", "camera.portal", "media_player.salon"):  # exposed to Assist
        hass.states.async_set(entity_id, "on")
        async_expose_entity(hass, "conversation", entity_id, True)
    sent: list[str] = []

    async def send(text: str) -> None:
        sent.append(text)

    tunnel = HaTunnel(hass, lambda: None, lambda: None)
    tunnel._send = send
    tunnel.sent = sent
    return tunnel


@pytest.fixture
def no_parsing(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Counts the texts the tunnel parses."""
    parsed: list[str] = []
    real = tunnel_module.json_loads

    def counting(data: str):
        parsed.append(data)
        return real(data)

    monkeypatch.setattr(tunnel_module, "json_loads", counting)
    return parsed


def test_every_allowed_command_and_event_has_a_rule() -> None:
    assert ALLOWED_TYPES | {"call_service", "subscribe_events"} == set(RESULT_RULES)
    assert set(ALLOWED_EVENTS) == set(EVENT_RULES)


async def test_unchanged_text_leaves_as_ha_wrote_it_without_parsing(
    hass: HomeAssistant, tunnel, no_parsing
) -> None:
    tunnel._expect({"id": 1, "type": "get_states"})
    tunnel._expect({"id": 2, "type": "subscribe_events", "event_type": "state_changed"})
    tunnel._expect({"id": 3, "type": "config/entity_registry/list"})
    states = _result(1, [STATE, STATE])
    event = _event(2, _state_changed(STATE))
    registry = _result(3, [{"entity_id": "light.sala", "name": "token=x"}])
    for data in (states, event, registry):
        await tunnel._forward(data)
    assert tunnel.sent == [_wrapped(states), _wrapped(event), _wrapped(registry)]
    assert no_parsing == []


async def test_picture_token_alone_is_removed(hass: HomeAssistant, tunnel) -> None:
    tunnel._expect({"id": 1, "type": "subscribe_events", "event_type": "state_changed"})
    await tunnel._forward(_event(1, _state_changed(PLAYER)))
    assert "tok-player" not in tunnel.sent[0]
    data = json.loads(tunnel.sent[0])["payload"]["event"]["data"]
    assert data["new_state"]["attributes"] == {"friendly_name": "Salón"}


async def test_split_by_bytes_not_by_characters(hass: HomeAssistant, tunnel) -> None:
    """Fewer than 1 Mi characters but more than 1 MiB of UTF-8: it goes in parts."""
    tunnel._expect({"id": 1, "type": "get_states"})
    data = _result(1, [{**STATE, "attributes": {"friendly_name": "😀" * 300_000}}])
    assert len(data) < tunnel_module.MAX_FRAME_BYTES < len(data.encode())
    await tunnel._forward(data)
    parts = [json.loads(text) for text in tunnel.sent]
    assert len(parts) > 1 and all(p["type"] == "ha_ws_part" for p in parts)
    assert "".join(p["data"] for p in parts) == _wrapped(data)


async def test_tokens_are_removed_even_escaped(hass: HomeAssistant, tunnel) -> None:
    tunnel._expect({"id": 1, "type": "get_states"})
    tunnel._expect({"id": 2, "type": "subscribe_events", "event_type": "state_changed"})
    states = _result(1, [STATE, CAMERA])
    # Not how HA writes it, but valid JSON: the escaped key is still the token.
    escaped = _event(2, _state_changed(CAMERA)).replace("access_token", "access\\u005ftoken")
    escaped = escaped.replace("?token=", "?tok\\u0065n=")
    await tunnel._forward(states)
    await tunnel._forward(escaped)
    out = [json.loads(text)["payload"] for text in tunnel.sent]
    assert "tok-camara" not in "".join(tunnel.sent)
    assert out[0]["result"] == [STATE, {**CAMERA, "attributes": {"friendly_name": "Portal"}}]
    assert out[1]["event"]["data"]["new_state"]["attributes"] == {"friendly_name": "Portal"}
    assert out[1]["id"] == 2


@pytest.mark.parametrize(
    "data",
    [
        _result(9, [CAMERA]),  # an answer to nothing the gateway asked
        _event(9, _state_changed(CAMERA)),  # an event of no subscription
        '{"id":1,"type":"pong"}',
        '{"type":"something_new","id":1,"secret":"tok-camara"}',
        json.dumps({"id": 1, "type": "event", "event": _state_changed(CAMERA)}),  # id 1 is a get_states
        json.dumps({"id": True, "type": "result", "result": [CAMERA]}),
        json.dumps({"id": [1], "type": "result", "result": [CAMERA]}),
        json.dumps([{"id": 1, "type": "result", "result": [CAMERA]}]),
        '{"id":1,"type":"result","result":[' + "[" * 1000,
        "tok-camara",
    ],
)
async def test_what_nobody_asked_for_does_not_leave(hass: HomeAssistant, tunnel, data: str) -> None:
    tunnel._expect({"id": 1, "type": "get_states"})
    await tunnel._forward(data)
    assert tunnel.sent == []
    assert tunnel.messages == 0


async def test_one_answer_per_command(hass: HomeAssistant, tunnel) -> None:
    tunnel._expect({"id": 1, "type": "call_service"})
    await tunnel._forward(_result(1, {"context": {"id": "c"}, "response": None}))
    await tunnel._forward(_result(1, [CAMERA]))  # a second answer: nothing is waiting for it
    assert len(tunnel.sent) == 1


async def test_no_events_after_unsubscribing(hass: HomeAssistant, tunnel) -> None:
    tunnel._expect({"id": 1, "type": "subscribe_events", "event_type": "state_changed"})
    await tunnel._forward(_event(1, _state_changed(STATE)))
    tunnel._expect({"id": 2, "type": "unsubscribe_events", "subscription": 1})
    await tunnel._forward(_event(1, _state_changed(STATE)))
    assert len(tunnel.sent) == 1


async def test_without_a_rule_nothing_leaves(
    hass: HomeAssistant, tunnel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A command or event allowlisted tomorrow without deciding its rule fails closed."""
    monkeypatch.delitem(RESULT_RULES, "get_states")
    monkeypatch.delitem(EVENT_RULES, "area_registry_updated")
    tunnel._expect({"id": 1, "type": "get_states"})
    tunnel._expect({"id": 2, "type": "subscribe_events", "event_type": "area_registry_updated"})
    await tunnel._forward(_result(1, [STATE]))
    await tunnel._forward(_event(2, {"event_type": "area_registry_updated", "data": {}}))
    await tunnel._forward(json.dumps({"id": 2, "type": "event", "event": {}}))
    assert tunnel.sent == []


async def test_ids_only_go_up(hass: HomeAssistant, gateway, ha, make_bridge) -> None:  # noqa: F811
    """Like HA: a repeated or lower `id` is refused, so an answer is never taken for another's."""
    bridge = make_bridge(gateway)
    await _next(gateway)  # ha_ws_opened
    for msg_id, code in ((5, None), (5, "not_allowed"), (4, "not_allowed"), (6, None)):
        await gateway.ws.send_json({"type": "ha_ws", "payload": {"id": msg_id, "type": "get_states"}})
        reply = (await _next(gateway))["payload"]
        assert reply["id"] == msg_id
        assert reply.get("error", {}).get("code") == code
    assert [m["id"] for m in ha.received[1:]] == [5, 6]
    await bridge.stop()


async def test_ids_start_again_with_each_session(
    hass: HomeAssistant, gateway, ha, make_bridge  # noqa: F811
) -> None:
    """After HA closes the tunnel's connection, the gateway's ids start again from 1."""
    bridge = make_bridge(gateway)
    await _next(gateway)  # ha_ws_opened
    await gateway.ws.send_json({"type": "ha_ws", "payload": {"id": 5, "type": "get_states"}})
    assert (await _next(gateway))["payload"]["id"] == 5
    await bridge._tunnel._ha_ws.close()
    while (await _next(gateway)).get("type") != "ha_ws_opened":
        pass
    await gateway.ws.send_json({"type": "ha_ws", "payload": {"id": 1, "type": "get_states"}})
    reply = (await _next(gateway))["payload"]
    assert reply["id"] == 1
    assert "error" not in reply
    assert ha.received[-1] == {"id": 1, "type": "get_states"}
    await bridge.stop()


async def test_id_last_only_in_an_event(hass: HomeAssistant, tunnel) -> None:
    """An `id` at the end only names a subscription when the text starts as an event."""
    tunnel._expect({"id": 1, "type": "subscribe_events", "event_type": "area_registry_updated"})
    await tunnel._forward(_result(1, None))
    await tunnel._forward('{"type":"result","success":true,"result":null,"id":1}')
    assert len(tunnel.sent) == 1


async def test_real_ha_answers_take_the_fast_way(
    hass: HomeAssistant, order, gateway, no_parsing  # noqa: F811
) -> None:
    """Against HA's real WebSocket API: its `result`s and events are recognised without parsing."""
    reply = await order({"type": "subscribe_events", "event_type": "state_changed"})
    assert reply["success"]
    reply = await order({"type": "get_states"})
    assert {s["entity_id"] for s in reply["result"]} >= {"input_boolean.visible"}
    hass.states.async_set("input_boolean.visible", "on")
    await hass.async_block_till_done()
    while True:
        msg = await _next(gateway)
        if msg.get("type") == "ha_ws" and msg["payload"].get("type") == "event":
            break
    assert msg["payload"]["event"]["data"]["entity_id"] == "input_boolean.visible"
    assert no_parsing == []


async def test_real_ha_camera_token_does_not_leave(
    hass: HomeAssistant, order, gateway  # noqa: F811
) -> None:
    hass.states.async_set("camera.portal", "idle", CAMERA["attributes"])
    from homeassistant.components.homeassistant.exposed_entities import async_expose_entity

    async_expose_entity(hass, "conversation", "camera.portal", True)
    await order({"type": "subscribe_events", "event_type": "state_changed"})
    reply = await order({"type": "get_states"})
    portal = next(s for s in reply["result"] if s["entity_id"] == "camera.portal")
    assert portal["attributes"] == {"friendly_name": "Portal"}
    hass.states.async_set("camera.portal", "streaming", CAMERA["attributes"])
    await hass.async_block_till_done()
    while True:
        msg = await _next(gateway)
        if msg.get("type") == "ha_ws" and msg["payload"].get("type") == "event":
            break
    assert "tok-camara" not in json.dumps(msg)
