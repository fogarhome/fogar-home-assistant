"""A command that cannot reach HA (tunnel cut) is answered `unavailable` at once, not left unanswered."""

from homeassistant.core import HomeAssistant

from tests.test_tunnel import _next, fast_backoff, gateway, ha, make_bridge  # noqa: F401


async def test_command_while_cut_gets_unavailable(hass: HomeAssistant, gateway, ha, make_bridge) -> None:  # noqa: F811
    bridge = make_bridge(gateway)
    assert (await _next(gateway))["type"] == "ha_ws_opened"
    await bridge.async_set_tunnel_enabled(False)
    assert (await _next(gateway))["reason"] == "disabled"
    seen = len(ha.received)
    await gateway.ws.send_json({"type": "ha_ws", "payload": {"id": 5, "type": "get_states"}})
    reply = await _next(gateway)
    assert reply["payload"]["id"] == 5
    assert reply["payload"]["success"] is False
    assert reply["payload"]["error"]["code"] == "unavailable"
    assert ha.received[seen:] == []


async def test_command_without_internal_connection_gets_unavailable(hass: HomeAssistant) -> None:
    """The tunnel is on but its connection to HA is not open (between sessions)."""
    import json

    from custom_components.fogar.tunnel import HaTunnel

    sent: list[dict] = []

    async def send(text: str) -> None:
        sent.append(json.loads(text))

    tunnel = HaTunnel(hass, lambda: None, lambda: None)
    tunnel._send = send
    for payload in ({"id": 3, "type": "get_states"}, {"type": "get_states"}, {"id": "x", "type": "get_states"}):
        await tunnel.to_ha(payload)
    assert sent == [
        {"type": "ha_ws", "payload": {"id": 3, "type": "result", "success": False,
                                      "error": {"code": "unavailable", "message": "The Home Assistant tunnel is not open"}}}
    ]
    assert tunnel._pending == {}  # nothing left waiting for an answer that will never come
