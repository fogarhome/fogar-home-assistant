"""Persistent outbound connection to the Fogar gateway.

The integration always opens it, so it works the same whether the gateway is at home
or on a VPS. It connects, sends the handshake, keeps the connection alive and reconnects (I1).
After `ready` it starts the Home Assistant WebSocket API tunnel (I2, `tunnel.py`), hands it
the gateway's `ha_ws` messages and stops it when the bridge goes down.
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
from .tunnel import MAX_FRAME_BYTES, TUNNEL_CLOSED, HaTunnel

if TYPE_CHECKING:
    from .home import FogarHome

_LOGGER = logging.getLogger(__name__)

HEARTBEAT_S = 30


class FogarBridge:
    """Keeps the connection to the gateway."""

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
        # HA switch (issue #5): when off, there is no tunnel even though the bridge stays up.
        self.tunnel_enabled = True
        self._switch_lock = asyncio.Lock()
        # Fogar devices and events (I4, `home.py`): set by `async_setup_entry`.
        self.home: FogarHome | None = None
        # Without an HA token provider there is no tunnel.
        self._tunnel = (
            HaTunnel(hass, token_provider, lambda: async_dispatcher_send(hass, self.signal))
            if token_provider
            else None
        )

    @property
    def tunnel_state(self) -> str:
        """`open`, `closed`, `auth_invalid` (HA rejected "Fogar") or `disabled` (switch)."""
        if not self._tunnel:
            return TUNNEL_CLOSED
        return self._tunnel.state if self.tunnel_enabled else "disabled"

    async def async_set_tunnel_enabled(self, enabled: bool) -> None:
        """The switch: cuts the whole tunnel or reopens it. The bridge stays up.

        One change at a time: an "on" never runs in the middle of an "off".
        """
        async with self._switch_lock:
            self.tunnel_enabled = enabled
            ws = self._ws
            if self._tunnel:
                if not enabled:
                    # Stop first, so the notice cannot slip in between a message's parts.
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
            # The bridge went down: the notice is sent again after the next `ready`.
            _LOGGER.debug("Could not report the cut: %s", type(err).__name__)

    @property
    def tunnel_messages(self) -> int:
        """Messages forwarded through the tunnel, in both directions."""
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
            except Exception as err:  # noqa: BLE001 - a failed bridge must still unload
                _LOGGER.error("The bridge ended with an error: %s", type(err).__name__)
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
                    # The gateway's frames are under 1 MiB (§17): anything far bigger is not read.
                    self._url, heartbeat=HEARTBEAT_S, max_msg_size=2 * MAX_FRAME_BYTES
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
                _LOGGER.debug("Could not connect to the gateway: %s", self.last_error)
            finally:
                self._ws = None
                if self._tunnel:
                    await self._tunnel.stop()
                if self.connected:
                    backoff = BACKOFF_INITIAL  # there was a good session: start over
                self._set_connected(False)

            self.last_close_code = close_code
            if close_code in (CLOSE_INVALID_CREDENTIAL, CLOSE_CREDENTIAL_REVOKED):
                _LOGGER.warning("The gateway revoked the Home Assistant credential (%s)", close_code)
                self._on_auth_failed()
                return
            if close_code == CLOSE_PROTOCOL_UNSUPPORTED:
                _LOGGER.error(
                    "The gateway does not accept this integration's protocol %s (4003): "
                    "update the integration or the gateway",
                    PROTOCOL_VERSION,
                )
                return
            if close_code == CLOSE_MISSING_SCOPE:
                _LOGGER.error(
                    "The Home Assistant device lacks the homeassistant:bridge permission "
                    "on the gateway (4011): pair again with `fogar-gw pair --type ha` "
                    "or add it with `fogar-gw clients edit <ref> --set "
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
                # Two cases: another connection from the same device replaced us, or a live
                # bridge from another `ha` device already exists and the gateway rejects us.
                # It never kicks out the live one, so retrying slowly causes no ping-pong and
                # we get in on our own once the other one is gone.
                _LOGGER.error(
                    "Another Home Assistant is connected to this gateway (4201); "
                    "retrying every %s s",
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
                _LOGGER.error("The gateway closed the bridge with %s; not reconnecting automatically", close_code)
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
                except (ValueError, RecursionError):  # RecursionError: nested too deep
                    _LOGGER.debug("Non-JSON message from the gateway, ignored")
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
                # Without this notice the gateway would treat the home as disconnected, not cut off.
                await self._send_disabled(ws)
        elif kind == "ha_ws" and self._tunnel and isinstance(data.get("payload"), dict):
            if self.tunnel_enabled:  # cut: nothing reaches HA, whatever the tunnel task is doing
                await self._tunnel.to_ha(data["payload"])
            else:
                await self._tunnel.unavailable(data["payload"], ws.send_str)
        else:
            # I4: the Fogar → HA channel comes in here.
            _LOGGER.debug("Unhandled message from the gateway: %s", kind)
