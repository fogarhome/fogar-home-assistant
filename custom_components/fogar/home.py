"""Fogar dentro de Home Assistant (I4, issue #6).

Usa las puertas HTTP de la 5.0 del gateway con el `token` del aparato, no `/ws/ha`:

- `GET /home/devices` (`home:read`): los aparatos de Fogar, que el `binary_sensor` convierte en
  dispositivos de HA. Se leen al arrancar, con `resync`, cuando un evento nombra un aparato que
  no se conoce y, de respaldo, cada `DEVICES_REFRESH`.
- `GET /events` (SSE, `conversations:read`): lo que pasa en las conversaciones. Los tipos de
  `EVENT_FIELDS` se disparan en el bus de HA como `fogar_<tipo>`, solo con identificadores:
  nunca texto del usuario ni del asistente.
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

from .api import REQUEST_TIMEOUT
from .const import BACKOFF_INITIAL, BACKOFF_MAX, CONF_CLIENT_ID, CONF_TOKEN, CONF_URL, DOMAIN

_LOGGER = logging.getLogger(__name__)

DEVICES_PATH = "/home/devices"
MAX_ANNOUNCE_LENGTH = 1000  # §18: el gateway rechaza más (422 `invalid_params`)
EVENTS_PATH = "/events"
# Respaldo lento: los aparatos nuevos llegan antes por los eventos.
DEVICES_REFRESH = timedelta(minutes=15)
# El gateway manda `: ping` cada ~15 s: sin nada en 60 s, la conexión está muerta.
EVENTS_TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=60)

# Lista blanca: tipo de Fogar → campos que pasan al evento de HA. Ningún campo de texto.
# Un aviso (push) es un `turn_start` con `origin: "push"`.
EVENT_FIELDS: dict[str, tuple[str, ...]] = {
    "turn_start": ("conversation", "turn_id", "origin"),
    "turn_end": ("conversation", "turn_id", "reason", "message_id"),
}


class AnnounceError(Exception):
    """El gateway no aceptó el aviso. `code` es el del gateway (§18) o `unreachable`/`http_<n>`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class FogarHome:
    """Aparatos de Fogar (coordinador) y el flujo `/events`."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self._hass = hass
        self._base_url = entry.data[CONF_URL]
        self._headers = {"Authorization": f"Bearer {entry.data[CONF_TOKEN]}"}
        # La propia integración también es un aparato del gateway: no se enseña.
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
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise UpdateFailed(f"GET {DEVICES_PATH}: {type(err).__name__}") from err
        if not isinstance(data, list):
            raise UpdateFailed(f"GET {DEVICES_PATH}: respuesta inesperada")
        return {
            str(d["id"]): d
            for d in data
            if isinstance(d, dict) and d.get("id") and d["id"] != self._own_id
        }

    async def async_say(self, device_id: str, text: str) -> None:
        """Dice `text` por un aparato del hogar sin pasar por el agente (`home:announce`, §18).

        El texto nunca va al log. Un 202 dice que el aviso quedó en cola, no que ya sonó.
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
                    body = await resp.json(content_type=None)
                except ValueError:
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
                        # El reauth lo dispara el puente (4010/4200): aquí, sin bucle rápido.
                        if not auth_logged:
                            _LOGGER.warning(
                                "El gateway rechaza el aparato en %s (%s); se reintenta cada %s s",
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
                        backoff = wait = BACKOFF_INITIAL  # el gateway corta cada ~25 s
                        self.events_connected = True
                        if not self.coordinator.last_update_success:
                            # Falló la última lectura: se relee ya, no al refresco lento.
                            # Directo, sin el antirrebote: solo pasa al (re)conectar.
                            self._hass.async_create_task(self.coordinator.async_refresh())
                        await self._read(resp)
            except asyncio.CancelledError:
                raise
            except (aiohttp.ClientError, TimeoutError, OSError) as err:
                _LOGGER.debug("Flujo %s caído: %s", EVENTS_PATH, type(err).__name__)
            except Exception as err:  # noqa: BLE001 - nada mata el flujo: se reintenta con espera
                _LOGGER.warning("Flujo %s: error inesperado (%s)", EVENTS_PATH, type(err).__name__)
            finally:
                self.events_connected = False
            await asyncio.sleep(wait)
            if wait == backoff:
                backoff = min(backoff * 2, BACKOFF_MAX)

    async def _read(self, resp: aiohttp.ClientResponse) -> None:
        """Lee el SSE: cada bloque `id:`/`data:` acaba en una línea en blanco."""
        event_id: str | None = None
        data: list[str] = []
        buffer = b""
        # Sin `readline`: aiohttp falla con líneas de más de 128 KiB (un mensaje largo).
        async for chunk in resp.content.iter_any():
            *lines, buffer = (buffer + chunk).split(b"\n")
            for raw in lines:
                event_id, data = self._line(raw, event_id, data)

    def _line(
        self, raw: bytes, event_id: str | None, data: list[str]
    ) -> tuple[str | None, list[str]]:
        """Una línea del SSE; devuelve el `id` y los `data` acumulados del bloque."""
        line = raw.decode(errors="replace").rstrip("\r")
        if line.startswith("id:"):
            return line[3:].strip(), data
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
        """Eventos `device_*` (gateway 5.2, §18): la lista de aparatos al día sin releerla."""
        device_id = event.get("device_id")
        if not isinstance(device_id, str) or not device_id or device_id == self._own_id:
            return
        if self.coordinator.data is None:
            return  # todavía no hay lista: la primera lectura ya lo trae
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
                # Un aparato que no se conoce: se relee la lista (con antirrebote).
                self._hass.async_create_task(self.coordinator.async_request_refresh())
            else:
                devices[device_id] = {
                    **current,
                    "connected": connected,
                    "connected_since": event.get("connected_since") if connected else None,
                }
            # Solo el id: para automatizaciones («cuando se conecte el altavoz…»).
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
            _LOGGER.debug("Evento no JSON de %s, ignorado", EVENTS_PATH)
            return
        if not isinstance(event, dict):
            return
        kind = event.get("type")
        # Solo tipo e id: el contenido nunca va al log.
        _LOGGER.debug("Evento de Fogar: %s (id %s)", kind, event_id)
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
