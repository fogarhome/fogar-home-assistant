"""Fogar inside HA (issue #6): devices as HA devices and `/events` as `fogar_*` events.

A fake gateway serves `GET /home/devices` and an SSE `GET /events` with the real formats
(`ClientResponse` from fogar-gateway's `admin_schemas.py` and `events_routes.py`).
"""

import asyncio
import json
import logging
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from aiohttp import web

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.fogar import home as home_module
from custom_components.fogar.const import CONF_CLIENT_ID, CONF_TOKEN, CONF_URL, DOMAIN
from custom_components.fogar.diagnostics import async_get_config_entry_diagnostics

TOKEN = "fgr_secreto"


def device(id_: str, name: str, **extra) -> dict:
    """A device as returned by `GET /home/devices` (`ClientResponse`)."""
    return {
        "id": id_,
        "name": name,
        "key_fp": "1a2b3c4d",
        "is_active": True,
        "client_type": "mac",
        "default_agent": "main",
        "allowed_agents": None,
        "created_at": "2026-11-20T10:00:00",
        "user_id": None,
        "capabilities": None,
        "last_seen_at": None,
        "scopes": ["conversations:read", "conversations:write"],
        "stt_language": "es",
        "stt_vad_thold": 0.6,
        "tts_voice": "es_ES-sharvard-medium",
        "tts_speed": 1.0,
        "output_mode": ["audio"],
        "silence_timeout_s": 1.5,
        "push_enabled": True,
        "tool_calls_enabled": False,
        **extra,
    }


@pytest.fixture(autouse=True)
def fast_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(home_module, "BACKOFF_INITIAL", 0.01)
    monkeypatch.setattr(home_module, "BACKOFF_MAX", 0.01)


@pytest.fixture
async def gateway(aiohttp_server, socket_enabled):
    """Fake gateway. `gw.events` is the queue of what the open `/events` sends."""
    gw = SimpleNamespace(
        devices=[
            device("c-ha", "Home Assistant", client_type="ha"),  # the integration itself
            device("c-mac", "Mac", last_seen_at="2026-12-01T09:30:00"),
            device("c-cocina", "Cocina", client_type="esp32", is_active=False),
        ],
        device_gets=0,
        events_requests=[],
        events=asyncio.Queue(),
        events_status=200,
    )

    async def devices(request: web.Request) -> web.Response:
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        gw.device_gets += 1
        return web.json_response(gw.devices)

    async def events(request: web.Request) -> web.StreamResponse:
        gw.events_requests.append(dict(request.headers))
        if gw.events_status != 200:
            return web.json_response({"detail": "not_authenticated"}, status=gw.events_status)
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        await resp.write(b"retry: 1000\n\n")
        while True:
            item = await gw.events.get()
            if item is None:  # end of stream (like the gateway's ~25 s)
                return resp
            await resp.write(item.encode())

    app = web.Application()
    app.router.add_get("/home/devices", devices)
    app.router.add_get("/events", events)
    server = await aiohttp_server(app)
    gw.url = f"http://{server.host}:{server.port}"
    return gw


def sse(data: dict, event_id: int | None = None) -> str:
    """Same as the gateway's `services/events.py::sse`."""
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}data: {json.dumps(data, ensure_ascii=False)}\n\n"


async def _until(predicate) -> None:
    async with asyncio.timeout(5):
        while not predicate():
            await asyncio.sleep(0.01)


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
    await _until(lambda: gateway.device_gets >= 1 and gateway.events_requests)
    await hass.async_block_till_done()
    yield entry
    await hass.config_entries.async_unload(entry.entry_id)


def _sensor(hass: HomeAssistant, device_id: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(
        "binary_sensor", DOMAIN, f"device_{device_id}_active"
    )


async def test_devices_become_ha_devices(hass: HomeAssistant, gateway, setup) -> None:
    registry = dr.async_get(hass)
    gw_device = registry.async_get_devices(identifiers={(DOMAIN, setup.entry_id)})[0]
    mac = registry.async_get_devices(identifiers={(DOMAIN, "c-mac")})[0]
    assert mac.name == "Mac"
    assert mac.via_device_id == gw_device.id
    # The integration itself does not show up as a device.
    assert not registry.async_get_devices(identifiers={(DOMAIN, "c-ha")})

    state = hass.states.get(_sensor(hass, "c-mac"))
    assert state.state == "on"
    assert "device_class" not in state.attributes  # not a connectivity sensor
    assert state.attributes["last_seen"] == "2026-12-01T09:30:00"
    assert hass.states.get(_sensor(hass, "c-cocina")).state == "off"


async def test_new_device_after_event(hass: HomeAssistant, gateway, setup) -> None:
    gateway.devices.append(device("c-movil", "Móvil"))
    await gateway.events.put(
        sse({"type": "turn_start", "turn_id": "t9", "conversation": "c1", "origin": "user",
             "by": {"device_id": "c-movil", "name": "Móvil", "self": False}}, 5)
    )
    await _until(lambda: _sensor(hass, "c-movil"))
    await hass.async_block_till_done()
    assert hass.states.get(_sensor(hass, "c-movil")).state == "on"


async def test_resync_reads_devices_again(hass: HomeAssistant, gateway, setup) -> None:
    before = gateway.device_gets
    await gateway.events.put(sse({"type": "resync"}, 7))
    await _until(lambda: gateway.device_gets > before)


async def test_whitelisted_events_without_text(
    hass: HomeAssistant, gateway, setup, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="custom_components.fogar")
    fired: list = []
    for kind in ("fogar_turn_start", "fogar_turn_end", "fogar_message", "fogar_token"):
        hass.bus.async_listen(kind, callback(lambda e: fired.append(e)))

    await gateway.events.put(sse({"type": "ready", "protocol": 5, "device_id": "c-ha"}, 1))
    await gateway.events.put(
        sse({"type": "message", "id": "run-1", "conversation": "c1", "text": "secreto-usuario",
             "from": {"source": "device", "device_id": "c-mac", "name": "Mac", "self": False},
             "state": "pending"}, 2)
    )
    await gateway.events.put(
        sse({"type": "turn_start", "turn_id": "t1", "conversation": "c1", "origin": "push",
             "by": None, "text": "secreto-aviso"}, 3)
    )
    await gateway.events.put(
        sse({"type": "token", "turn_id": "t1", "conversation": "c1", "text": "secreto-token"}, 4)
    )
    await gateway.events.put(
        sse({"type": "turn_end", "turn_id": "t1", "conversation": "c1", "reason": "done",
             "message_id": "m-42"}, 5)
    )
    await _until(lambda: len(fired) == 2)
    await asyncio.sleep(0.05)  # make sure nothing else arrives

    assert [(e.event_type, e.data) for e in fired] == [
        ("fogar_turn_start",
         {"conversation": "c1", "turn_id": "t1", "origin": "push", "device_id": None}),
        ("fogar_turn_end",
         {"conversation": "c1", "turn_id": "t1", "reason": "done", "message_id": "m-42"}),
    ]
    assert "secreto" not in caplog.text
    assert TOKEN not in caplog.text


async def test_reconnects_with_last_event_id(hass: HomeAssistant, gateway, setup) -> None:
    assert "Last-Event-ID" not in gateway.events_requests[0]
    assert gateway.events_requests[0]["Authorization"] == f"Bearer {TOKEN}"
    await gateway.events.put(sse({"type": "ready", "protocol": 5, "device_id": "c-ha"}, 10))
    await gateway.events.put(sse({"type": "turn_end", "turn_id": "t1", "conversation": "c1",
                                  "reason": "done"}, 11))
    await gateway.events.put(": ping\n\n")
    await gateway.events.put(None)  # the gateway cuts the stream
    await _until(lambda: len(gateway.events_requests) == 2)
    assert gateway.events_requests[1]["Last-Event-ID"] == "11"


async def test_401_does_not_loop(
    hass: HomeAssistant, gateway, monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(home_module, "BACKOFF_MAX", 0.3)
    gateway.events_status = 401
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, data={CONF_URL: gateway.url, CONF_TOKEN: TOKEN}
    )
    entry.add_to_hass(hass)
    with patch("custom_components.fogar.FogarBridge.start"):
        assert await hass.config_entries.async_setup(entry.entry_id)
    await _until(lambda: gateway.events_requests)
    await asyncio.sleep(0.2)  # many short waits (0.01 s), but the long one applies
    assert len(gateway.events_requests) == 1
    await _until(lambda: len(gateway.events_requests) == 3)
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING and r.name.startswith("custom_components")]
    assert len(warnings) == 1 and "401" in warnings[0].getMessage()  # warned only once
    await hass.config_entries.async_unload(entry.entry_id)


async def test_unload_stops_the_stream(hass: HomeAssistant, gateway, setup) -> None:
    home = setup.runtime_data.home
    assert home.events_connected
    assert await hass.config_entries.async_unload(setup.entry_id)
    assert home._task is None
    assert not home.events_connected
    requests = len(gateway.events_requests)
    await asyncio.sleep(0.05)
    assert len(gateway.events_requests) == requests


async def test_diagnostics_events_and_devices(hass: HomeAssistant, gateway, setup) -> None:
    diag = await async_get_config_entry_diagnostics(hass, setup)
    assert diag["events"] == {"connected": True, "devices": 2}
    assert TOKEN not in str(diag)


async def test_huge_event_line_does_not_kill_the_stream(
    hass: HomeAssistant, gateway, setup
) -> None:
    """A `message` with a huge text (a single `data:` line) is ignored and the stream continues."""
    fired: list = []
    hass.bus.async_listen("fogar_turn_end", callback(lambda e: fired.append(e)))
    await gateway.events.put(
        sse({"type": "message", "id": "m", "conversation": "c1", "text": "ñ" * 140_000}, 1)
    )
    await gateway.events.put(
        sse({"type": "turn_end", "turn_id": "t1", "conversation": "c1", "reason": "done"}, 2)
    )
    await _until(lambda: fired)
    assert not setup.runtime_data.home._task.done()


async def test_event_split_across_chunks(hass: HomeAssistant, gateway, setup) -> None:
    """An event split in the middle of a multibyte character arrives whole."""
    fired: list = []
    hass.bus.async_listen("fogar_turn_end", callback(lambda e: fired.append(e)))
    raw = sse(
        {"type": "turn_end", "turn_id": "t1", "conversation": "salón", "reason": "done"}, 5
    ).encode()
    cut = raw.index("ó".encode()) + 1  # between the two bytes of "ó"

    class Bytes(bytes):  # the fake gateway calls `.encode()` on what it gets
        def encode(self) -> bytes:
            return bytes(self)

    await gateway.events.put(Bytes(raw[:cut]))
    await asyncio.sleep(0.05)
    await gateway.events.put(Bytes(raw[cut:]))
    await _until(lambda: fired)
    assert fired[0].data["conversation"] == "salón"


async def test_devices_recover_after_failing_at_startup(
    hass: HomeAssistant, gateway
) -> None:
    """If `/home/devices` fails at startup, it is re-read when the stream connects, not after 15 min."""
    good, gateway.devices = gateway.devices, "roto"  # not a list: the refresh fails
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        data={CONF_URL: gateway.url, CONF_CLIENT_ID: "c-ha", CONF_TOKEN: TOKEN},
    )
    entry.add_to_hass(hass)
    with patch("custom_components.fogar.FogarBridge.start"):
        assert await hass.config_entries.async_setup(entry.entry_id)
    await _until(lambda: gateway.events_requests)
    assert _sensor(hass, "c-mac") is None
    gateway.devices = good
    await gateway.events.put(None)  # the gateway cuts the stream; on reconnect, it re-reads
    await _until(lambda: _sensor(hass, "c-mac") is not None)
    await hass.config_entries.async_unload(entry.entry_id)


# --- Gateway 5.2 (§18): `connected` and `device_*` events ------------------------------


def _connected_sensor(hass: HomeAssistant, device_id: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(
        "binary_sensor", DOMAIN, f"device_{device_id}_connected"
    )


async def test_no_connected_sensor_without_the_field(hass: HomeAssistant, gateway, setup) -> None:
    """A 5.1 gateway does not provide `connected`: no connectivity sensor is invented."""
    assert _connected_sensor(hass, "c-mac") is None


@pytest.fixture
async def setup52(hass: HomeAssistant, gateway):
    gateway.devices = [
        device("c-ha", "Home Assistant", client_type="ha", connected=True,
               connected_since="2026-12-03T09:00:00Z"),
        device("c-mac", "Mac", connected=True, connected_since="2026-12-03T09:15:02Z"),
        device("c-cocina", "Cocina", client_type="esp32", connected=False, connected_since=None),
    ]
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        data={CONF_URL: gateway.url, CONF_CLIENT_ID: "c-ha", CONF_TOKEN: TOKEN},
    )
    entry.add_to_hass(hass)
    with patch("custom_components.fogar.FogarBridge.start"):
        assert await hass.config_entries.async_setup(entry.entry_id)
    await _until(lambda: gateway.device_gets >= 1 and gateway.events_requests)
    await hass.async_block_till_done()
    yield entry
    await hass.config_entries.async_unload(entry.entry_id)


async def test_connected_sensor_from_devices(hass: HomeAssistant, gateway, setup52) -> None:
    mac = hass.states.get(_connected_sensor(hass, "c-mac"))
    assert mac.state == "on"
    assert mac.attributes["device_class"] == "connectivity"
    assert mac.attributes["connected_since"] == "2026-12-03T09:15:02Z"
    assert hass.states.get(_connected_sensor(hass, "c-cocina")).state == "off"
    assert _connected_sensor(hass, "c-ha") is None  # not the integration itself


async def test_device_connected_events_update_without_reading(
    hass: HomeAssistant, gateway, setup52
) -> None:
    fired: list = []
    hass.bus.async_listen("fogar_device_connected", callback(lambda e: fired.append(e)))
    gets = gateway.device_gets
    await gateway.events.put(sse({"type": "device_connected", "device_id": "c-cocina",
                                  "connected_since": "2026-12-03T10:00:00Z"}, 1))
    entity = _connected_sensor(hass, "c-cocina")
    await _until(lambda: hass.states.get(entity).state == "on")
    assert hass.states.get(entity).attributes["connected_since"] == "2026-12-03T10:00:00Z"
    assert fired[0].data == {"device_id": "c-cocina"}

    await gateway.events.put(sse({"type": "device_disconnected", "device_id": "c-cocina"}, 2))
    await _until(lambda: hass.states.get(entity).state == "off")
    assert hass.states.get(entity).attributes["connected_since"] is None
    assert gateway.device_gets == gets  # without re-reading the list


async def test_device_added_updated_removed(hass: HomeAssistant, gateway, setup52) -> None:
    gets = gateway.device_gets
    new = device("c-tele", "Tele", client_type="tv", connected=False, connected_since=None)
    await gateway.events.put(sse({"type": "device_added", "device_id": "c-tele", "device": new}, 1))
    await _until(lambda: _connected_sensor(hass, "c-tele") and _sensor(hass, "c-tele"))
    await hass.async_block_till_done()
    assert dr.async_get(hass).async_get_devices(identifiers={(DOMAIN, "c-tele")})[0].name == "Tele"

    await gateway.events.put(sse({"type": "device_updated", "device_id": "c-tele",
                                  "device": {**new, "is_active": False}}, 2))
    await _until(lambda: hass.states.get(_sensor(hass, "c-tele")).state == "off")

    await gateway.events.put(sse({"type": "device_removed", "device_id": "c-tele"}, 3))
    await _until(lambda: hass.states.get(_sensor(hass, "c-tele")).state == "unavailable")
    assert gateway.device_gets == gets


async def test_own_and_unknown_device_events(hass: HomeAssistant, gateway, setup52) -> None:
    gets = gateway.device_gets
    # The integration's own `device_connected` is ignored.
    await gateway.events.put(sse({"type": "device_connected", "device_id": "c-ha",
                                  "connected_since": "x"}, 1))
    # An unknown one makes the list be re-read.
    gateway.devices.append(device("c-movil", "Móvil", connected=True, connected_since="y"))
    await gateway.events.put(sse({"type": "device_connected", "device_id": "c-movil",
                                  "connected_since": "y"}, 2))
    await _until(lambda: _connected_sensor(hass, "c-movil"))
    assert gateway.device_gets == gets + 1
    assert _connected_sensor(hass, "c-ha") is None
