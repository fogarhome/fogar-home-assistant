"""Turning the tunnel switch off and on at the same time never leaves a tunnel the switch cannot cut."""

import asyncio

from homeassistant.core import HomeAssistant

from tests.test_tunnel import _next, fast_backoff, gateway, ha, make_bridge  # noqa: F401


async def test_off_and_on_together_leave_no_orphan(hass: HomeAssistant, gateway, ha, make_bridge) -> None:  # noqa: F811
    bridge = make_bridge(gateway)
    assert (await _next(gateway))["type"] == "ha_ws_opened"
    tunnel = bridge._tunnel
    old = tunnel._task
    started = []

    async def turn_on() -> None:
        try:
            await old
        except asyncio.CancelledError:
            pass
        await bridge.async_set_tunnel_enabled(True)
        started.append(tunnel._task)

    on = hass.async_create_task(turn_on())
    await asyncio.sleep(0)
    await bridge.async_set_tunnel_enabled(False)
    await on
    await bridge.async_set_tunnel_enabled(False)
    await asyncio.sleep(0.1)
    assert started and all(task is None or task.done() for task in started)
    assert tunnel._task is None
    seen = len(ha.received)
    await gateway.ws.send_json({"type": "ha_ws", "payload": {"type": "get_states", "id": 1}})
    await asyncio.sleep(0.3)
    assert ha.received[seen:] == []
