"""Bridge tests against a fake gateway that closes with a given code."""

import asyncio
import logging

import pytest
from aiohttp import web

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.fogar.bridge import FogarBridge
from custom_components.fogar.const import DOMAIN


@pytest.fixture
def gateway(aiohttp_server, socket_enabled):
    """Factory: a gateway that accepts /ws/ha, reads the handshake and closes with `code`."""
    connections: list[int] = []

    async def make(code: int):
        async def handler(request: web.Request) -> web.WebSocketResponse:
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await ws.receive_json()
            connections.append(code)
            await ws.close(code=code)
            return ws

        app = web.Application()
        app.router.add_get("/ws/ha", handler)
        server = await aiohttp_server(app)
        return f"http://{server.host}:{server.port}", connections

    return make


async def _run_until_stops(hass: HomeAssistant, url: str) -> FogarBridge:
    bridge = FogarBridge(hass, "entry1", url, "tok", "0.1.0", lambda: None)
    bridge.start()
    await bridge._task  # closes without reconnection end the task
    return bridge


async def test_4201_opens_a_repair_issue_retries_and_ready_clears_it(
    hass: HomeAssistant,
    aiohttp_server,
    socket_enabled,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr("custom_components.fogar.bridge.REPLACED_RETRY_S", 0.3)
    connections = 0

    async def handler(request: web.Request) -> web.WebSocketResponse:
        nonlocal connections
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.receive_json()
        connections += 1
        if connections == 1:  # another HA is live: reject
            await ws.close(code=4201)
        else:  # the other one is gone
            await ws.send_json({"type": "ready", "gateway": "g", "version": "5", "protocol": 5})
            await ws.receive()
        return ws

    app = web.Application()
    app.router.add_get("/ws/ha", handler)
    server = await aiohttp_server(app)
    registry = ir.async_get(hass)
    bridge = FogarBridge(
        hass, "entry1", f"http://{server.host}:{server.port}", "tok", "0.1.0", lambda: None
    )
    with caplog.at_level(logging.ERROR):
        bridge.start()
        await _until(lambda: connections >= 1)
        await _until(lambda: registry.async_get_issue(DOMAIN, "bridge_taken_entry1") is not None)
        issue = registry.async_get_issue(DOMAIN, "bridge_taken_entry1")
        assert issue.translation_key == "bridge_taken"
        assert issue.is_fixable is False
        assert "Another Home Assistant" in caplog.text
        await _until(lambda: bridge.connected)  # retried on its own
    assert connections == 2
    assert registry.async_get_issue(DOMAIN, "bridge_taken_entry1") is None
    await bridge.stop()


async def _until(cond, timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while not cond():
            await asyncio.sleep(0.01)


async def test_4011_opens_a_repair_issue(hass: HomeAssistant, gateway) -> None:
    url, connections = await gateway(4011)
    await _run_until_stops(hass, url)
    assert connections == [4011]
    issue = ir.async_get(hass).async_get_issue(DOMAIN, "missing_bridge_scope_entry1")
    assert issue is not None
    assert issue.translation_key == "missing_bridge_scope"
    assert issue.is_fixable is False
