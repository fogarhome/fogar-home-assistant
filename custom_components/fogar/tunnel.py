"""Túnel de la API WebSocket de Home Assistant por `/ws/ha` (I2, issue #4).

Tras el `ready` del puente, abre una conexión con la API WebSocket de este HA dedicada al
túnel, se autentica con el usuario «Fogar» y reenvía los mensajes en los dos sentidos sin
tocarlos (§17 de client-protocol.md del gateway). Por esa conexión no va nada propio, y
`auth_required`, `auth` y `auth_ok` nunca llegan al gateway.

Todo lo que el túnel manda al gateway sale de una sola tarea (`_run`): los `ha_ws_part`
de un mensaje nunca se intercalan con otro.

Del contenido solo va al log, en DEBUG, el tipo, el `id` y la longitud. El token, nunca.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import json
import logging
from typing import Any

import aiohttp

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import BACKOFF_INITIAL, BACKOFF_MAX

_LOGGER = logging.getLogger(__name__)

TUNNEL_OPEN = "open"
TUNNEL_CLOSED = "closed"
TUNNEL_AUTH_INVALID = "auth_invalid"

# Tope de un frame en el gateway (bytes UTF-8 del mensaje serializado): más grande, a trozos.
MAX_FRAME_BYTES = 1024 * 1024
# Caracteres por trozo: aun a 4 bytes por carácter, cada frame queda bajo el tope.
PART_CHARS = 200_000
AUTH_TIMEOUT_S = 10


def _type(message: Any) -> Any:
    return message.get("type") if isinstance(message, dict) else None


class HaTunnel:
    """Conexión interna con la API de HA, reenviada por el puente."""

    def __init__(
        self,
        hass: HomeAssistant,
        token_provider: Callable[[], Awaitable[str]],
        on_change: Callable[[], None],
    ) -> None:
        self._hass = hass
        self._token_provider = token_provider
        self._on_change = on_change
        self._send: Callable[[str], Awaitable[None]] | None = None
        self._task: asyncio.Task[None] | None = None
        self._ha_ws: aiohttp.ClientWebSocketResponse | None = None
        self.state = TUNNEL_CLOSED
        # Mensajes reenviados, en los dos sentidos.
        self.messages = 0

    @callback
    def _set_state(self, value: str) -> None:
        if self.state != value:
            self.state = value
            self._on_change()

    @callback
    def start(self, send: Callable[[str], Awaitable[None]]) -> None:
        """Abre el túnel; `send` escribe en el puente con el gateway."""
        if self._task and not self._task.done():
            return  # un `ready` repetido no abre un segundo túnel
        self._send = send
        self._task = self._hass.async_create_background_task(
            self._run(), "fogar_tunnel"
        )

    async def stop(self) -> None:
        """Cierra la conexión interna sin avisar al gateway (el puente ya no está).

        El interruptor de la issue #5 parará aquí y luego mandará `ha_ws_closed` `disabled`.
        """
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            except Exception as err:  # noqa: BLE001 - un fallo del túnel no tumba el puente
                _LOGGER.error("El túnel terminó con un error: %s", type(err).__name__)
            self._task = None
        self._set_state(TUNNEL_CLOSED)

    async def to_ha(self, payload: dict[str, Any]) -> None:
        """Una orden del gateway, a HA tal cual (sin tocar el `id`)."""
        ws = self._ha_ws
        text = json.dumps(payload)
        _LOGGER.debug(
            "Túnel gateway → HA: type=%s id=%s len=%d",
            _type(payload),
            payload.get("id"),
            len(text),
        )
        if ws is None or ws.closed:
            _LOGGER.debug("Túnel cerrado: orden descartada")
            return
        try:
            await ws.send_str(text)
        except (aiohttp.ClientError, ConnectionError) as err:
            _LOGGER.debug("No se pudo mandar la orden a HA: %s", type(err).__name__)
            return
        self.messages += 1

    async def _send_json(self, message: dict[str, Any]) -> None:
        assert self._send is not None
        await self._send(json.dumps(message, ensure_ascii=False))

    async def _run(self) -> None:
        backoff = BACKOFF_INITIAL
        while True:
            try:
                reason = await self._session()
                await self._send_json({"type": "ha_ws_closed", "reason": reason})
            except (aiohttp.ClientError, ConnectionError) as err:
                # Se cayó el puente: `FogarBridge` para el túnel y lo reabre al volver.
                _LOGGER.debug("Túnel sin puente: %s", type(err).__name__)
                return
            if self.state == TUNNEL_OPEN:
                backoff = BACKOFF_INITIAL  # hubo un túnel bueno: empezar de nuevo
            if reason == TUNNEL_AUTH_INVALID and self.state != TUNNEL_AUTH_INVALID:
                _LOGGER.warning(
                    "Home Assistant rechazó al usuario «Fogar» en el túnel; se reintenta"
                )
            self._set_state(
                TUNNEL_AUTH_INVALID if reason == TUNNEL_AUTH_INVALID else TUNNEL_CLOSED
            )
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, BACKOFF_MAX)

    async def _session(self) -> str:
        """Una conexión interna, de principio a fin; devuelve el `reason` de su cierre."""
        api = self._hass.config.api
        if api is None:
            _LOGGER.debug("La API HTTP de HA no está lista: túnel sin abrir")
            return "unavailable"
        try:
            token = await self._token_provider()
        except Exception as err:  # noqa: BLE001 — frontera con otro módulo: sin token no hay túnel
            _LOGGER.warning("No hay token para el túnel: %s", type(err).__name__)
            return "unavailable"
        scheme = "wss" if api.use_ssl else "ws"
        # Loopback: con SSL el certificado es del nombre público, no de 127.0.0.1.
        session = async_get_clientsession(self._hass, verify_ssl=not api.use_ssl)
        try:
            async with session.ws_connect(
                f"{scheme}://127.0.0.1:{api.port}/api/websocket", max_msg_size=0
            ) as ws:
                async with asyncio.timeout(AUTH_TIMEOUT_S):
                    if _type(await ws.receive_json()) != "auth_required":
                        return "unavailable"
                    await ws.send_json({"type": "auth", "access_token": token})
                    reply = await ws.receive_json()
                if _type(reply) == "auth_invalid":
                    return "auth_invalid"
                if _type(reply) != "auth_ok":
                    return "unavailable"
                self._ha_ws = ws
                await self._send_json(
                    {"type": "ha_ws_opened", "ha_version": reply.get("ha_version")}
                )
                _LOGGER.debug("Túnel abierto")
                self._set_state(TUNNEL_OPEN)
                async for msg in ws:
                    if msg.type is not aiohttp.WSMsgType.TEXT:
                        break
                    await self._forward(msg.data)
        except (
            aiohttp.ClientError,
            TimeoutError,
            OSError,
            ValueError,
            TypeError,
        ) as err:
            _LOGGER.debug("Túnel: conexión interna caída: %s", type(err).__name__)
        finally:
            self._ha_ws = None
        return "unavailable"

    async def _forward(self, data: str) -> None:
        """Un mensaje de HA al gateway, entero o a trozos por caracteres."""
        payload = json.loads(data)
        if not isinstance(payload, dict):
            _LOGGER.debug("Túnel: mensaje de HA que no es un objeto, ignorado")
            return
        text = json.dumps({"type": "ha_ws", "payload": payload}, ensure_ascii=False)
        _LOGGER.debug(
            "Túnel HA → gateway: type=%s id=%s len=%d",
            _type(payload),
            payload.get("id"),
            len(text),
        )
        assert self._send is not None
        if len(text.encode()) <= MAX_FRAME_BYTES:
            await self._send(text)
        else:
            for start in range(0, len(text), PART_CHARS):
                end = start + PART_CHARS
                await self._send_json(
                    {
                        "type": "ha_ws_part",
                        "data": text[start:end],
                        "last": end >= len(text),
                    }
                )
        self.messages += 1
