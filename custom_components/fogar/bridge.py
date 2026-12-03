"""Conexión saliente y persistente con el gateway de Fogar.

La abre siempre la integración, para que funcione igual con el gateway en casa
o en una VPS. Conecta, saluda, mantiene viva la conexión y reconecta (I1). Tras el
`ready` arranca el túnel de la API WebSocket de Home Assistant (I2, `tunnel.py`), le pasa
los `ha_ws` del gateway y lo para cuando cae el puente.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import json
import logging
from typing import TYPE_CHECKING, Any

import aiohttp

from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .api import ws_url
from .const import (
    BACKOFF_INITIAL,
    BACKOFF_MAX,
    BRIDGE_PATH,
    CLOSE_CREDENTIAL_REVOKED,
    CLOSE_INVALID_CREDENTIAL,
    CLOSE_MISSING_SCOPE,
    CLOSE_NO_RETRY_MAX,
    CLOSE_NO_RETRY_MIN,
    CLOSE_PROTOCOL_UNSUPPORTED,
    CLOSE_REPLACED,
    DOMAIN,
    PROTOCOL_VERSION,
    REPLACED_RETRY_S,
    SIGNAL_CONNECTION_CHANGED,
)
from .tunnel import TUNNEL_CLOSED, HaTunnel

if TYPE_CHECKING:
    from .home import FogarHome

_LOGGER = logging.getLogger(__name__)

HEARTBEAT_S = 30


class FogarBridge:
    """Mantiene la conexión con el gateway."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        base_url: str,
        token: str,
        integration_version: str,
        on_auth_failed: Callable[[], None],
        token_provider: Callable[[], Awaitable[str]] | None = None,
    ) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._url = ws_url(base_url, BRIDGE_PATH)
        self._token = token
        self._integration_version = integration_version
        self._on_auth_failed = on_auth_failed
        self._task: asyncio.Task[None] | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self.connected = False
        self.last_error: str | None = None
        self.last_close_code: int | None = None
        self.gateway_info: dict[str, Any] = {}
        # Interruptor de HA (issue #5): apagado, no hay túnel aunque el puente siga.
        self.tunnel_enabled = True
        # Aparatos y eventos de Fogar (I4, `home.py`): los pone `async_setup_entry`.
        self.home: FogarHome | None = None
        # Sin proveedor del token de HA no hay túnel.
        self._tunnel = (
            HaTunnel(hass, token_provider, lambda: async_dispatcher_send(hass, self.signal))
            if token_provider
            else None
        )

    @property
    def tunnel_state(self) -> str:
        """`open`, `closed`, `auth_invalid` (HA rechazó a «Fogar») o `disabled` (interruptor)."""
        if not self._tunnel:
            return TUNNEL_CLOSED
        return self._tunnel.state if self.tunnel_enabled else "disabled"

    async def async_set_tunnel_enabled(self, enabled: bool) -> None:
        """El interruptor: corta el túnel entero o lo vuelve a abrir. El puente sigue."""
        self.tunnel_enabled = enabled
        ws = self._ws
        if self._tunnel:
            if not enabled:
                # Primero parar: así el aviso no se cuela entre los trozos de un mensaje.
                await self._tunnel.stop()
            if self.connected and ws is not None and not ws.closed:
                if enabled:
                    self._tunnel.start(ws.send_str)
                else:
                    await self._send_disabled(ws)
        async_dispatcher_send(self._hass, self.signal)

    async def _send_disabled(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        try:
            await ws.send_str(json.dumps({"type": "ha_ws_closed", "reason": "disabled"}))
        except (aiohttp.ClientError, ConnectionError) as err:
            # Se cayó el puente: se vuelve a avisar tras el siguiente `ready`.
            _LOGGER.debug("No se pudo avisar del corte: %s", type(err).__name__)

    @property
    def tunnel_messages(self) -> int:
        """Mensajes reenviados por el túnel, en los dos sentidos."""
        return self._tunnel.messages if self._tunnel else 0

    @property
    def _scope_issue_id(self) -> str:
        return f"missing_bridge_scope_{self._entry_id}"

    @property
    def _taken_issue_id(self) -> str:
        return f"bridge_taken_{self._entry_id}"

    @property
    def signal(self) -> str:
        return f"{SIGNAL_CONNECTION_CHANGED}_{self._entry_id}"

    @callback
    def start(self) -> None:
        self._task = self._hass.async_create_background_task(
            self._run(), "fogar_bridge"
        )

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self._ws and not self._ws.closed:
            await self._ws.close()
        self._set_connected(False)

    @callback
    def _set_connected(self, value: bool) -> None:
        if self.connected != value:
            self.connected = value
            async_dispatcher_send(self._hass, self.signal)

    async def _run(self) -> None:
        backoff = BACKOFF_INITIAL
        session = async_get_clientsession(self._hass)
        while True:
            close_code: int | None = None
            try:
                async with session.ws_connect(
                    self._url, heartbeat=HEARTBEAT_S, max_msg_size=0
                ) as ws:
                    self._ws = ws
                    await ws.send_str(json.dumps(self._handshake()))
                    close_code = await self._receive_loop(ws)
                    if close_code is None:
                        close_code = ws.close_code
            except asyncio.CancelledError:
                raise
            except (aiohttp.ClientError, TimeoutError, OSError) as err:
                self.last_error = str(err) or type(err).__name__
                _LOGGER.debug("No se pudo conectar con el gateway: %s", self.last_error)
            finally:
                self._ws = None
                if self._tunnel:
                    await self._tunnel.stop()
                if self.connected:
                    backoff = BACKOFF_INITIAL  # hubo una sesión buena: empezar de nuevo
                self._set_connected(False)

            self.last_close_code = close_code
            if close_code in (CLOSE_INVALID_CREDENTIAL, CLOSE_CREDENTIAL_REVOKED):
                _LOGGER.warning("El gateway retiró la clave de Home Assistant (%s)", close_code)
                self._on_auth_failed()
                return
            if close_code == CLOSE_PROTOCOL_UNSUPPORTED:
                _LOGGER.error(
                    "El gateway no acepta el protocolo %s de esta integración (4003): "
                    "actualiza la integración o el gateway",
                    PROTOCOL_VERSION,
                )
                return
            if close_code == CLOSE_MISSING_SCOPE:
                _LOGGER.error(
                    "Al aparato de Home Assistant le falta el permiso homeassistant:bridge "
                    "en el gateway (4011): vuelve a emparejar con `fogar-gw pair --type ha` "
                    "o añádelo con `fogar-gw clients edit <ref> --set "
                    "'scopes:=[..., \"homeassistant:bridge\"]'`"
                )
                ir.async_create_issue(
                    self._hass,
                    DOMAIN,
                    self._scope_issue_id,
                    is_fixable=False,
                    severity=ir.IssueSeverity.ERROR,
                    translation_key="missing_bridge_scope",
                )
                return
            if close_code == CLOSE_REPLACED:
                # Dos casos: nos sustituyó otra conexión del mismo aparato, o ya hay un
                # puente vivo de otro aparato `ha` y el gateway nos rechaza. Nunca echa al
                # vivo, así que reintentar despacio no provoca ping-pong y entramos solos
                # cuando el otro desaparezca.
                _LOGGER.error(
                    "Otro Home Assistant está conectado a este gateway (4201); "
                    "se reintenta cada %s s",
                    REPLACED_RETRY_S,
                )
                ir.async_create_issue(
                    self._hass,
                    DOMAIN,
                    self._taken_issue_id,
                    is_fixable=False,
                    severity=ir.IssueSeverity.ERROR,
                    translation_key="bridge_taken",
                )
                await asyncio.sleep(REPLACED_RETRY_S)
                continue
            if close_code is not None and CLOSE_NO_RETRY_MIN <= close_code <= CLOSE_NO_RETRY_MAX:
                _LOGGER.error("El gateway cerró el puente con %s; no se reconecta solo", close_code)
                return

            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, BACKOFF_MAX)

    def _handshake(self) -> dict[str, Any]:
        return {
            "token": self._token,
            "protocol": PROTOCOL_VERSION,
            "ha_version": HA_VERSION,
            "integration_version": self._integration_version,
        }

    async def _receive_loop(self, ws: aiohttp.ClientWebSocketResponse) -> int | None:
        async for msg in ws:
            if msg.type is aiohttp.WSMsgType.TEXT:
                try:
                    data = json.loads(msg.data)
                except ValueError:
                    _LOGGER.debug("Mensaje no JSON del gateway, ignorado")
                    continue
                await self._handle(ws, data)
            elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING):
                return ws.close_code
            elif msg.type is aiohttp.WSMsgType.ERROR:
                self.last_error = str(ws.exception())
                return None
        return ws.close_code

    async def _handle(self, ws: aiohttp.ClientWebSocketResponse, data: Any) -> None:
        if not isinstance(data, dict):
            return
        kind = data.get("type")
        if kind == "ready":
            self.gateway_info = {
                k: data.get(k) for k in ("gateway", "version", "protocol") if k in data
            }
            self.last_error = None
            ir.async_delete_issue(self._hass, DOMAIN, self._scope_issue_id)
            ir.async_delete_issue(self._hass, DOMAIN, self._taken_issue_id)
            self._set_connected(True)
            if self._tunnel and self.tunnel_enabled:
                self._tunnel.start(ws.send_str)
            elif self._tunnel:
                # Sin este aviso el gateway daría la casa por desconectada, no por cortada.
                await self._send_disabled(ws)
        elif kind == "ha_ws" and self._tunnel and isinstance(data.get("payload"), dict):
            await self._tunnel.to_ha(data["payload"])
        else:
            # I4: aquí entra el canal Fogar → HA.
            _LOGGER.debug("Mensaje del gateway sin manejar: %s", kind)
