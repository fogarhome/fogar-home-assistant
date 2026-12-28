"""Tests for the HA API tunnel over `/ws/ha`.

A fake gateway acts as an HA client through the tunnel and a fake HA serves the WebSocket
API (`/api/websocket`) on 127.0.0.1.
"""

import asyncio
import json
import logging
from types import SimpleNamespace

import pytest
from aiohttp import web

from homeassistant.core import HomeAssistant

from custom_components.fogar import bridge as bridge_module
from custom_components.fogar import tunnel as tunnel_module
from custom_components.fogar.binary_sensor import FogarConnectionSensor
from custom_components.fogar.bridge import FogarBridge

HA_TOKEN = "ha-token-del-usuario-fogar"
MIB = 1024 * 1024


@pytest.fixture(autouse=True)
def fast_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    for module in (bridge_module, tunnel_module):
        monkeypatch.setattr(module, "BACKOFF_INITIAL", 0.01)
        monkeypatch.setattr(module, "BACKOFF_MAX", 0.01)


@pytest.fixture
async def ha(hass: HomeAssistant, aiohttp_server, socket_enabled):
    """Fake HA: `auth_required`, `auth`, `auth_ok`/`auth_invalid` and one `result` per command."""
    state = SimpleNamespace(
        received=[], connections=0, closed=0, drop_after_open=False, big=None
    )

    async def handler(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        state.connections += 1
        await ws.send_json({"type": "auth_required", "ha_version": "2026.12.0"})
        auth = await ws.receive_json()
        state.received.append(auth)
        if auth != {"type": "auth", "access_token": HA_TOKEN}:
            await ws.send_json(
                {"type": "auth_invalid", "message": "Invalid access token"}
            )
            await ws.close()
            return ws
        await ws.send_json({"type": "auth_ok", "ha_version": "2026.12.0"})
        if state.drop_after_open:
            state.drop_after_open = False
            await ws.close()
            return ws
        async for msg in ws:
            data = json.loads(msg.data)
            state.received.append(data)
            result = state.big if state.big and data["type"] == "get_states" else []
            await ws.send_json(
                {"id": data["id"], "type": "result", "success": True, "result": result}
            )
        state.closed += 1
        return ws

    app = web.Application()
    app.router.add_get("/api/websocket", handler)
    server = await aiohttp_server(app)
    hass.config.api = SimpleNamespace(port=server.port, use_ssl=False)
    return state


@pytest.fixture
async def gateway(aiohttp_server, socket_enabled):
    """Fake gateway: 1 MiB per-frame limit (like uvicorn), `ready`, and everything received goes to `inbox`."""
    gw = SimpleNamespace(inbox=asyncio.Queue(), ws=None, connections=0, ready=True)

    async def handler(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(max_msg_size=MIB)
        await ws.prepare(request)
        gw.connections += 1
        await ws.receive_json()  # handshake
        gw.ws = ws
        if gw.ready:
            await ws.send_json(
                {"type": "ready", "gateway": "t", "version": "5.2.0", "protocol": 5}
            )
        async for msg in ws:
            await gw.inbox.put(json.loads(msg.data))
        return ws

    app = web.Application()
    app.router.add_get("/ws/ha", handler)
    server = await aiohttp_server(app)
    gw.url = f"http://{server.host}:{server.port}"
    return gw


async def _next(gw) -> dict:
    return await asyncio.wait_for(gw.inbox.get(), 5)


async def _until(predicate) -> None:
    async with asyncio.timeout(5):
        while not predicate():
            await asyncio.sleep(0.01)


@pytest.fixture
async def make_bridge(hass: HomeAssistant):
    """Factory of bridges with a tunnel; stops them at the end even if the test fails."""
    bridges: list[FogarBridge] = []

    def make(gw, token: str = HA_TOKEN) -> FogarBridge:
        async def token_provider() -> str:
            return token

        bridge = FogarBridge(
            hass,
            "entry1",
            gw.url,
            "fgr_x",
            "0.1.0",
            lambda: None,
            token_provider=token_provider,
        )
        bridge.start()
        bridges.append(bridge)
        return bridge

    yield make
    for bridge in bridges:
        await bridge.stop()


async def test_opens_after_auth_ok_without_forwarding_auth(
    hass: HomeAssistant, gateway, ha, make_bridge
) -> None:
    bridge = make_bridge(gateway)
    assert await _next(gateway) == {"type": "ha_ws_opened", "ha_version": "2026.12.0"}
    assert bridge.tunnel_state == "open"
    # HA only received `auth`: nothing of our own (no ping, no supported_features).
    assert ha.received == [{"type": "auth", "access_token": HA_TOKEN}]
    await bridge.stop()


async def test_order_and_result_keep_the_gateway_id(
    hass: HomeAssistant, gateway, ha, make_bridge, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="custom_components.fogar")
    bridge = make_bridge(gateway)
    await _next(gateway)  # ha_ws_opened
    await gateway.ws.send_json(
        {"type": "ha_ws", "payload": {"id": 7, "type": "get_states"}}
    )
    assert await _next(gateway) == {
        "type": "ha_ws",
        "payload": {"id": 7, "type": "result", "success": True, "result": []},
    }
    assert ha.received[-1] == {"id": 7, "type": "get_states"}
    assert bridge.tunnel_messages == 2
    assert HA_TOKEN not in caplog.text and "fgr_x" not in caplog.text
    await bridge.stop()


ALLOWED = [
    {"type": "get_states"},
    {"type": "unsubscribe_events", "subscription": 3},
    {"type": "config/entity_registry/list"},
    {"type": "config/entity_registry/get_entries", "entity_ids": ["light.sala"]},
    {"type": "homeassistant/expose_entity/list"},
    {"type": "subscribe_events", "event_type": "state_changed"},
    {"type": "subscribe_events", "event_type": "label_registry_updated"},
    {
        "type": "call_service",
        "domain": "light",
        "service": "turn_on",
        "service_data": {"brightness_pct": 50},
        "target": {"entity_id": "light.sala"},
    },
    {"type": "call_service", "domain": "vacuum", "service": "return_to_base"},
]
DENIED = [
    {"type": "config/entity_registry/update", "entity_id": "light.sala"},
    {"type": "call_service", "domain": "vacuum", "service": "send_command"},
    {"type": "config/auth/create", "name": "x"},
    {"type": "auth/long_lived_access_token", "client_name": "x", "lifespan": 365},
    {"type": "config/auth_provider/homeassistant/create"},
    {"type": "ping"},
    {"type": ["get_states"]},
    {},
    {"type": "subscribe_events"},  # no event_type: it would listen to everything
    {"type": "subscribe_events", "event_type": "user_added"},
    {"type": "subscribe_events", "event_type": ["state_changed"]},
    {"type": "call_service", "domain": "homeassistant", "service": "restart"},
    {"type": "call_service", "domain": "light", "service": "reload"},
    {"type": "call_service", "domain": "shell_command", "service": "x"},
    {"type": "call_service", "domain": {"a": 1}, "service": [1]},
]


async def test_allowed_orders_reach_ha(
    hass: HomeAssistant, gateway, ha, make_bridge
) -> None:
    bridge = make_bridge(gateway)
    await _next(gateway)  # ha_ws_opened
    for n, order in enumerate(ALLOWED, 1):
        await gateway.ws.send_json({"type": "ha_ws", "payload": {**order, "id": n}})
        reply = await _next(gateway)
        assert reply["payload"] == {
            "id": n, "type": "result", "success": True, "result": []
        }
    assert ha.received[1:] == [{**o, "id": n} for n, o in enumerate(ALLOWED, 1)]
    await bridge.stop()


async def test_orders_outside_the_whitelist_never_reach_ha(
    hass: HomeAssistant,
    gateway,
    ha,
    make_bridge,
    caplog: pytest.LogCaptureFixture,
) -> None:
    bridge = make_bridge(gateway)
    await _next(gateway)  # ha_ws_opened
    for n, order in enumerate(DENIED, 1):
        await gateway.ws.send_json(
            {"type": "ha_ws", "payload": {**order, "id": n, "secret": "s3cr3t"}}
        )
        reply = await _next(gateway)
        assert reply["type"] == "ha_ws"
        assert reply["payload"]["id"] == n
        assert reply["payload"]["type"] == "result"
        assert reply["payload"]["success"] is False
        assert reply["payload"]["error"]["code"] == "not_allowed"
    # HA only received `auth`.
    assert ha.received == [{"type": "auth", "access_token": HA_TOKEN}]
    assert bridge.tunnel_messages == 0
    assert "command not allowed" in caplog.text
    assert "s3cr3t" not in caplog.text and "light" not in caplog.text
    await bridge.stop()


async def test_big_message_arrives_split_by_characters(
    hass: HomeAssistant, gateway, ha, make_bridge
) -> None:
    # Accents and emojis everywhere: any cut falls between two of them.
    ha.big = "ñ😀á" * 200_000
    bridge = make_bridge(gateway)
    await _next(gateway)  # ha_ws_opened
    await gateway.ws.send_json({"type": "ha_ws", "payload": {"id": 1, "type": "get_states"}})
    parts = []
    while True:
        msg = await _next(gateway)
        assert msg["type"] == "ha_ws_part"
        assert len(msg["data"]) <= 200_000
        parts.append(msg)
        if msg["last"]:
            break
    assert all(not p["last"] for p in parts[:-1])
    assert len(parts) > 1
    joined = json.loads("".join(p["data"] for p in parts))
    assert joined == {
        "type": "ha_ws",
        "payload": {"id": 1, "type": "result", "success": True, "result": ha.big},
    }
    await bridge.stop()


async def test_auth_invalid_closes_with_that_reason(
    hass: HomeAssistant, gateway, ha, make_bridge
) -> None:
    bridge = make_bridge(gateway, token="otro")
    assert await _next(gateway) == {"type": "ha_ws_closed", "reason": "auth_invalid"}
    assert bridge.tunnel_state == "auth_invalid"
    sensor = FogarConnectionSensor(
        SimpleNamespace(runtime_data=bridge, entry_id="entry1", data={})
    )
    assert sensor.extra_state_attributes == {"tunnel": "auth_invalid"}
    await bridge.stop()


async def test_no_api_is_unavailable(hass: HomeAssistant, gateway, make_bridge) -> None:
    hass.config.api = None
    bridge = make_bridge(gateway)
    assert await _next(gateway) == {"type": "ha_ws_closed", "reason": "unavailable"}
    assert bridge.tunnel_state == "closed"
    await bridge.stop()


async def test_internal_drop_closes_and_retries(
    hass: HomeAssistant, gateway, ha, make_bridge
) -> None:
    ha.drop_after_open = True
    bridge = make_bridge(gateway)
    assert await _next(gateway) == {"type": "ha_ws_opened", "ha_version": "2026.12.0"}
    assert await _next(gateway) == {"type": "ha_ws_closed", "reason": "unavailable"}
    assert await _next(gateway) == {"type": "ha_ws_opened", "ha_version": "2026.12.0"}
    assert ha.connections == 2
    assert gateway.connections == 1  # the bridge was not touched
    await bridge.stop()


async def test_bridge_drop_closes_internal_and_reopens(
    hass: HomeAssistant, gateway, ha, make_bridge
) -> None:
    bridge = make_bridge(gateway)
    await _next(gateway)  # ha_ws_opened
    await gateway.ws.close(code=1012)  # the gateway restarts
    await _until(lambda: ha.closed == 1)
    assert await _next(gateway) == {"type": "ha_ws_opened", "ha_version": "2026.12.0"}
    assert gateway.connections == 2
    assert ha.connections == 2
    await bridge.stop()
    await _until(lambda: ha.closed == 2)
    assert bridge.tunnel_state == "closed"


async def test_no_tunnel_after_4201(
    hass: HomeAssistant, gateway, ha, make_bridge
) -> None:
    bridge = make_bridge(gateway)
    await _next(gateway)  # ha_ws_opened
    await gateway.ws.close(code=4201)  # retries after 5 min: no reconnection in sight
    await _until(lambda: ha.closed == 1)
    assert ha.connections == 1
    assert bridge.tunnel_state == "closed"
    await bridge.stop()


async def test_without_token_provider_there_is_no_tunnel(
    hass: HomeAssistant, gateway, ha
) -> None:
    bridge = FogarBridge(hass, "entry1", gateway.url, "fgr_x", "0.1.0", lambda: None)
    bridge.start()
    await _until(lambda: bridge.connected)
    assert ha.connections == 0
    assert bridge.tunnel_state == "closed"
    await bridge.stop()


async def test_disable_closes_with_disabled_and_does_not_retry(
    hass: HomeAssistant, ha, gateway, make_bridge
) -> None:
    bridge = make_bridge(gateway)
    assert (await _next(gateway))["type"] == "ha_ws_opened"

    await bridge.async_set_tunnel_enabled(False)

    assert await _next(gateway) == {"type": "ha_ws_closed", "reason": "disabled"}
    await _until(lambda: ha.closed == 1)
    assert bridge.tunnel_state == "disabled"
    await asyncio.sleep(0.1)  # several retry waits (0.01 s): it does not reopen
    assert ha.connections == 1
    assert bridge.connected  # the bridge to the gateway stays up


async def test_enable_reopens(hass: HomeAssistant, ha, gateway, make_bridge) -> None:
    bridge = make_bridge(gateway)
    assert (await _next(gateway))["type"] == "ha_ws_opened"
    await bridge.async_set_tunnel_enabled(False)
    assert (await _next(gateway))["reason"] == "disabled"

    await bridge.async_set_tunnel_enabled(True)

    assert (await _next(gateway))["type"] == "ha_ws_opened"
    assert bridge.tunnel_state == "open"


async def test_ready_while_disabled_says_disabled_again(
    hass: HomeAssistant, ha, gateway, make_bridge
) -> None:
    """Without the notice, the gateway would treat the home as `disconnected` instead of cut off."""
    bridge = make_bridge(gateway)
    bridge.tunnel_enabled = False  # before the bridge gets to connect
    assert await _next(gateway) == {"type": "ha_ws_closed", "reason": "disabled"}
    await gateway.ws.close(code=1012)
    assert await _next(gateway) == {"type": "ha_ws_closed", "reason": "disabled"}
    assert ha.connections == 0


async def test_ha_text_is_wrapped_verbatim(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """HA's text reaches the gateway as is inside `payload`; an array is dropped; DEBUG logs no content."""
    caplog.set_level(logging.DEBUG, logger=tunnel_module.__name__)
    sent: list[str] = []

    async def send(text: str) -> None:
        sent.append(text)

    async def no_token() -> str:
        return ""

    tunnel = tunnel_module.HaTunnel(hass, no_token, lambda: None)
    tunnel._send = send
    data = '{"id":7,"type":"result","success":true,"result":{"name":"Salón 🛋"}}'
    await tunnel._forward(data)
    await tunnel._forward('[{"id":8,"type":"result"}]')
    assert sent == ['{"type":"ha_ws","payload":' + data + "}"]
    assert json.loads(sent[0])["payload"]["result"] == {"name": "Salón 🛋"}
    assert tunnel.messages == 1
    assert "type=result id=7" in caplog.text
    assert "Salón" not in caplog.text
