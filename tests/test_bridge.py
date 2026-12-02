"""Tests del puente contra un gateway falso que cierra con un código dado."""

import logging

import pytest
from aiohttp import web

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.fogar.bridge import FogarBridge
from custom_components.fogar.const import DOMAIN


@pytest.fixture
def gateway(aiohttp_server, socket_enabled):
    """Fábrica: gateway que acepta /ws/ha, lee el handshake y cierra con `code`."""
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
    await bridge._task  # los cierres sin reconexión terminan la tarea
    return bridge


async def test_4201_does_not_reconnect_and_says_why(
    hass: HomeAssistant, gateway, caplog: pytest.LogCaptureFixture
) -> None:
    url, connections = await gateway(4201)
    with caplog.at_level(logging.ERROR):
        bridge = await _run_until_stops(hass, url)
    assert bridge.last_close_code == 4201
    assert connections == [4201]  # una sola conexión: no reintenta
    assert "Otra instancia de la integración" in caplog.text


async def test_4011_opens_a_repair_issue(hass: HomeAssistant, gateway) -> None:
    url, connections = await gateway(4011)
    await _run_until_stops(hass, url)
    assert connections == [4011]
    issue = ir.async_get(hass).async_get_issue(DOMAIN, "missing_bridge_scope_entry1")
    assert issue is not None
    assert issue.translation_key == "missing_bridge_scope"
    assert issue.is_fixable is False
