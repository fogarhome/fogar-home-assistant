"""A malformed frame from the gateway is dropped: the bridge stays up and can be stopped."""

from homeassistant.core import HomeAssistant

from tests.test_tunnel import _next, fast_backoff, gateway, ha, make_bridge  # noqa: F401


async def test_deeply_nested_frame_does_not_kill_the_bridge(hass: HomeAssistant, gateway, ha, make_bridge) -> None:  # noqa: F811
    bridge = make_bridge(gateway)
    assert (await _next(gateway))["type"] == "ha_ws_opened"
    await gateway.ws.send_str("[" * 200_000 + "]" * 200_000)
    await gateway.ws.send_json({"type": "ha_ws", "payload": {"id": 9, "type": "get_states"}})
    reply = await _next(gateway)
    assert reply["payload"]["id"] == 9 and reply["payload"]["success"] is True
    assert gateway.connections == 1
    await bridge.stop()
    assert not bridge.connected
