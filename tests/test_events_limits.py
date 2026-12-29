"""`/events`: an event too big is skipped without keeping it in memory, and a bad `id:` is ignored."""

import tracemalloc

from homeassistant.core import HomeAssistant, callback

from .test_home import _until, fast_backoff, gateway, setup, sse  # noqa: F401

MIB = 1024 * 1024
PIECE = "x" * (256 * 1024)


async def _turn_end(hass: HomeAssistant, gateway, event_id: int) -> list:  # noqa: F811
    fired: list = []
    hass.bus.async_listen("fogar_turn_end", callback(lambda e: fired.append(e)))
    await gateway.events.put(
        sse({"type": "turn_end", "turn_id": "t1", "conversation": "c1", "reason": "done"}, event_id)
    )
    await _until(lambda: fired)
    return fired


async def test_endless_line_is_not_kept_in_memory(hass: HomeAssistant, gateway, setup) -> None:  # noqa: F811
    tracemalloc.start()
    try:
        await gateway.events.put("id: 1\ndata: ")
        for _ in range(32):  # 8 MiB without a line end
            await gateway.events.put(PIECE)
        await gateway.events.put("\n\n")
        await _turn_end(hass, gateway, 2)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 4 * MIB
    assert len(gateway.events_requests) == 1  # skipped, not reconnected: no replay loop
    assert setup.runtime_data.home._last_event_id == "2"


async def test_event_of_many_lines_is_skipped(hass: HomeAssistant, gateway, setup) -> None:  # noqa: F811
    await gateway.events.put("id: 5\n" + f"data: {PIECE}\n" * 8 + "\n")
    await _turn_end(hass, gateway, 6)
    assert len(gateway.events_requests) == 1


async def test_id_with_carriage_return_does_not_kill_the_stream(hass: HomeAssistant, gateway, setup) -> None:  # noqa: F811
    await gateway.events.put("id: 7\rX-Injected: 1\ndata: {}\n\n")
    await gateway.events.put(None)  # the gateway closes the stream: HA reconnects
    await _until(lambda: len(gateway.events_requests) >= 2)
    assert "\r" not in gateway.events_requests[1].get("Last-Event-ID", "")
    await gateway.events.put(None)
    await _until(lambda: len(gateway.events_requests) >= 3)
