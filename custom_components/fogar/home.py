"""Fogar inside Home Assistant (I4, issue #6).

Uses the gateway 5.0 HTTP endpoints with the device `token`, not `/ws/ha`:

- `GET /home/devices` (`home:read`): the Fogar devices, which `binary_sensor` turns into HA
  devices. Read at startup, on `resync`, when an event names an unknown device and, as a
  fallback, every `DEVICES_REFRESH`.
- `GET /events` (SSE, `conversations:read`): what happens in conversations. The types in
  `EVENT_FIELDS` are fired on the HA bus as `fogar_<type>`, with identifiers only:
  never user or assistant text.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
import json
import logging
from typing import Any
from urllib.parse import quote

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import MAX_BODY_BYTES, REQUEST_TIMEOUT, read_json
from .const import BACKOFF_INITIAL, BACKOFF_MAX, CONF_CLIENT_ID, CONF_TOKEN, CONF_URL, DOMAIN

_LOGGER = logging.getLogger(__name__)

DEVICES_PATH = "/home/devices"
MAX_ANNOUNCE_LENGTH = 1000  # §18: the gateway rejects longer ones (422 `invalid_params`)
EVENTS_PATH = "/events"
# Slow fallback: new devices arrive sooner through the events.
DEVICES_REFRESH = timedelta(minutes=15)
# An SSE event (its lines up to the blank one) bigger than this is skipped without keeping it.
MAX_EVENT_BYTES = 1024 * 1024
# `id:` longer than this, or with a control character, is ignored (it goes back in a header).
MAX_EVENT_ID = 256
# The gateway sends `: ping` every ~15 s: nothing for 60 s means the connection is dead.
EVENTS_TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=60)

# Allowlist: Fogar type → fields passed on to the HA event. No text fields.
# A notification (push) is a `turn_start` with `origin: "push"`.
EVENT_FIELDS: dict[str, tuple[str, ...]] = {
    "turn_start": ("conversation", "turn_id", "origin"),
    "turn_end": ("conversation", "turn_id", "reason", "message_id"),
}


class AnnounceError(Exception):
    """The gateway did not accept the announcement. `code` is the gateway's (§18) or `unreachable`/`http_<n>`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class FogarHome:
    """Fogar devices (coordinator) and the `/events` stream."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self._hass = hass
        self._base_url = entry.data[CONF_URL]
        self._headers = {"Authorization": f"Bearer {entry.data[CONF_TOKEN]}"}
        # The integration itself is also a gateway device: it is not shown.
        self._own_id = entry.data.get(CONF_CLIENT_ID)
        self._task: asyncio.Task[None] | None = None
        self._last_event_id: str | None = None
        self.events_connected = False
        self.coordinator: DataUpdateCoordinator[dict[str, dict[str, Any]]] = (
            DataUpdateCoordinator(
                hass,
                _LOGGER,
                config_entry=entry,
                name=f"{DOMAIN}_devices",
                update_method=self._fetch_devices,
                update_interval=DEVICES_REFRESH,
            )
        )

    async def _fetch_devices(self) -> dict[str, dict[str, Any]]:
        session = async_get_clientsession(self._hass)
        try:
            async with session.get(
                f"{self._base_url}{DEVICES_PATH}",
                headers=self._headers,
                timeout=REQUEST_TIMEOUT,
            ) as resp:
                if resp.status != 200:
                    raise UpdateFailed(f"GET {DEVICES_PATH}: {resp.status}")
                data = await read_json(resp)
        except (aiohttp.ClientError, TimeoutError, ValueError, RecursionError) as err:
            raise UpdateFailed(f"GET {DEVICES_PATH}: {type(err).__name__}") from err
        if not isinstance(data, list):
            raise UpdateFailed(f"GET {DEVICES_PATH}: unexpected response")
        return {
            str(d["id"]): d
            for d in data
            if isinstance(d, dict) and d.get("id") and d["id"] != self._own_id
        }

    async def async_say(self, device_id: str, text: str) -> None:
        """Say `text` through a household device without going through the agent (`home:announce`, §18).

        The text never goes to the log. A 202 means the announcement was queued, not that it played.
        """
        session = async_get_clientsession(self._hass)
        url = f"{self._base_url}{DEVICES_PATH}/{quote(device_id, safe='')}/say"
        try:
            async with session.post(
                url, json={"text": text}, headers=self._headers, timeout=REQUEST_TIMEOUT
            ) as resp:
                if resp.status == 202:
                    return
                try:
                    body = await read_json(resp)
                except (ValueError, RecursionError):
                    body = None
                status = resp.status
        except (aiohttp.ClientError, TimeoutError) as err:
            raise AnnounceError("unreachable") from err
        detail = body.get("detail") if isinstance(body, dict) else None
        if isinstance(detail, dict):
            detail = detail.get("code")
        if status == 401:
            detail = "unauthorized"
        raise AnnounceError(detail if isinstance(detail, str) and detail else f"http_{status}")

    @callback
    def start(self) -> None:
        self._task = self._hass.async_create_background_task(self._run(), "fogar_events")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        self.events_connected = False

    async def _run(self) -> None:
        await self.coordinator.async_refresh()
        session = async_get_clientsession(self._hass)
        backoff = BACKOFF_INITIAL
        auth_logged = False
        while True:
            wait = backoff
            try:
                headers = dict(self._headers)
                if self._last_event_id is not None:
                    headers["Last-Event-ID"] = self._last_event_id
                async with session.get(
                    f"{self._base_url}{EVENTS_PATH}", headers=headers, timeout=EVENTS_TIMEOUT
                ) as resp:
                    if resp.status in (401, 403):
                        # The bridge triggers reauth (4010/4200): here, just avoid a fast loop.
                        if not auth_logged:
                            _LOGGER.warning(
                                "The gateway rejects the device on %s (%s); retrying every %s s",
                                EVENTS_PATH,
                                resp.status,
                                BACKOFF_MAX,
                            )
                            auth_logged = True
                        wait = BACKOFF_MAX
                    elif resp.status != 200:
                        _LOGGER.debug("GET %s: %s", EVENTS_PATH, resp.status)
                    else:
                        auth_logged = False
                        backoff = wait = BACKOFF_INITIAL  # the gateway cuts the stream every ~25 s
                        self.events_connected = True
                        if not self.coordinator.last_update_success:
                            # The last read failed: re-read now, not at the slow refresh.
                            # Directly, without the debouncer: this only happens on (re)connect.
                            self._hass.async_create_task(self.coordinator.async_refresh())
                        await self._read(resp)
            except asyncio.CancelledError:
                raise
            except (aiohttp.ClientError, TimeoutError, OSError) as err:
                _LOGGER.debug("%s stream down: %s", EVENTS_PATH, type(err).__name__)
            except Exception as err:  # noqa: BLE001 - nothing kills the stream: retry with backoff
                _LOGGER.warning("%s stream: unexpected error (%s)", EVENTS_PATH, type(err).__name__)
            finally:
                self.events_connected = False
            await asyncio.sleep(wait)
            if wait == backoff:
                backoff = min(backoff * 2, BACKOFF_MAX)

    async def _read(self, resp: aiohttp.ClientResponse) -> None:
        """Read the SSE: each `id:`/`data:` block ends with a blank line.

        An event over `MAX_EVENT_BYTES` is skipped as it arrives (never held whole) and its `id`
        still counts: reconnecting would only replay it.
        """
        event_id: str | None = None
        data: list[str] = []
        line = bytearray()  # the line being read
        too_long = False  # that line passed the limit: the rest of it is dropped
        size = 0  # bytes of the event being read
        skip = False  # the event being read passed the limit
        # No `readline`: aiohttp fails on lines over 128 KiB (a long message).
        async for chunk in resp.content.iter_any():
            for n, piece in enumerate(chunk.split(b"\n")):
                if n:  # a line ended before this piece
                    raw = None if too_long else bytes(line)
                    line, too_long = bytearray(), False
                    event_id, data, size, skip = self._end_line(raw, event_id, data, size, skip)
                if not too_long:
                    line += piece
                    if len(line) > MAX_EVENT_BYTES:
                        line, too_long = bytearray(), True

    def _end_line(
        self, raw: bytes | None, event_id: str | None, data: list[str], size: int, skip: bool
    ) -> tuple[str | None, list[str], int, bool]:
        """One whole SSE line (`None`: too long, dropped); return (`id`, `data`, size, skip)."""
        if raw is None:
            skip = True
        elif not skip:
            size += len(raw)
            skip = size > MAX_EVENT_BYTES
        if raw is not None and not skip:
            event_id, data = self._line(raw, event_id, data)
            return event_id, data, size if data or event_id is not None else 0, False
        # Too big: its data is dropped, its `id` kept, and it ends at its blank line.
        if raw is not None and raw.startswith(b"id:"):
            event_id, _ = self._line(raw, event_id, [])
        elif raw is not None and not raw.rstrip(b"\r"):
            _LOGGER.warning("%s: event too big, skipped", EVENTS_PATH)
            if event_id is not None:
                self._last_event_id = event_id
            return None, [], 0, False
        return event_id, [], size, True

    def _line(
        self, raw: bytes, event_id: str | None, data: list[str]
    ) -> tuple[str | None, list[str]]:
        """One SSE line; return the block's `id` and accumulated `data`."""
        line = raw.decode(errors="replace").rstrip("\r")
        if line.startswith("id:"):
            value = line[3:].strip()
            if len(value) > MAX_EVENT_ID or not value.isprintable():
                return event_id, data  # it could not go back in `Last-Event-ID`
            return value, data
        if line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif not line:
            if data:
                self._handle("\n".join(data), event_id)
            if event_id is not None:
                self._last_event_id = event_id
            return None, []
        return event_id, data

    @callback
    def _device_event(self, kind: str, event: dict[str, Any]) -> None:
        """`device_*` events (gateway 5.2, §18): keep the device list current without re-reading it."""
        device_id = event.get("device_id")
        if not isinstance(device_id, str) or not device_id or device_id == self._own_id:
            return
        if self.coordinator.data is None:
            return  # no list yet: the first read will include it
        devices = dict(self.coordinator.data)
        if kind in ("device_added", "device_updated"):
            device = event.get("device")
            if not isinstance(device, dict):
                return
            devices[device_id] = {**device, "id": device_id}
        elif kind == "device_removed":
            if devices.pop(device_id, None) is None:
                return
        elif kind in ("device_connected", "device_disconnected"):
            current = devices.get(device_id)
            connected = kind == "device_connected"
            if current is None:
                # An unknown device: re-read the list (debounced).
                self._hass.async_create_task(self.coordinator.async_request_refresh())
            else:
                devices[device_id] = {
                    **current,
                    "connected": connected,
                    "connected_since": event.get("connected_since") if connected else None,
                }
            # Only the id: for automations ("when the speaker connects…").
            self._hass.bus.async_fire(f"{DOMAIN}_{kind}", {"device_id": device_id})
            if current is None:
                return
        else:
            return
        self.coordinator.async_set_updated_data(devices)

    @callback
    def _handle(self, raw: str, event_id: str | None) -> None:
        try:
            event = json.loads(raw)
        except ValueError:
            _LOGGER.debug("Non-JSON event from %s, ignored", EVENTS_PATH)
            return
        if not isinstance(event, dict):
            return
        kind = event.get("type")
        # Only type and id: the content never goes to the log.
        _LOGGER.debug("Fogar event: %s (id %s)", kind, event_id)
        if kind == "resync":
            self._hass.async_create_task(self.coordinator.async_request_refresh())
            return
        if isinstance(kind, str) and kind.startswith("device_"):
            self._device_event(kind, event)
            return
        fields = EVENT_FIELDS.get(str(kind))
        if fields is None:
            return
        data = {k: event.get(k) for k in fields}
        if kind == "turn_start":
            by = event.get("by")
            device_id = by.get("device_id") if isinstance(by, dict) else None
            data["device_id"] = device_id
            known = self.coordinator.data or {}
            if device_id and device_id != self._own_id and device_id not in known:
                self._hass.async_create_task(self.coordinator.async_request_refresh())
        self._hass.bus.async_fire(f"{DOMAIN}_{kind}", data)
