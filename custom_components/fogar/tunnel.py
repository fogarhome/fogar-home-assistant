"""Home Assistant WebSocket API tunnel over `/ws/ha` (I2, issue #4).

After the bridge's `ready`, opens a connection to this HA's WebSocket API dedicated to the
tunnel, authenticates as the "Fogar" user and forwards messages in both directions (§17 of
the gateway's client-protocol.md). Nothing of our own goes over that connection, and
`auth_required`, `auth` and `auth_ok` never reach the gateway.

From the gateway to HA only the command types the gateway uses get through (`ALLOWED_*`):
"Fogar" is an administrator in HA, so a compromised gateway or a stolen `ha` token must not be
able to send anything else. A `call_service` acts on one entity exposed to Assist, with only
its service's parameters (`SERVICE_PARAMS`), and is rebuilt before it goes to HA. Anything
else is answered as a failed command (`not_allowed`) without reaching HA. Command `id`s are
whole numbers that only go up, as HA itself requires.

From HA to the gateway, each message leaves by the rule of the command it answers or of the
subscription it belongs to (`RESULT_RULES`, `EVENT_RULES`). Anything else (another message type,
an `id` nobody asked for, a command or event type without a rule) does not leave HA. A message
the rule does not change goes out with HA's own text; only the ones it changes are written again.

Everything the tunnel sends to the gateway goes out holding `_send_lock` (the `_run` task, or
the `not_allowed` reply): the `ha_ws_part` pieces of one message never interleave with another.

Of the content, only the type, the `id` and the length go to the log, at DEBUG. Never the token.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import json
import logging
import re
from typing import Any

import aiohttp

from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.core import HomeAssistant, callback, valid_entity_id
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.json import json_dumps
from homeassistant.util.json import json_loads

from .const import BACKOFF_INITIAL, BACKOFF_MAX

_LOGGER = logging.getLogger(__name__)

TUNNEL_OPEN = "open"
TUNNEL_CLOSED = "closed"
TUNNEL_AUTH_INVALID = "auth_invalid"

# Gateway frame limit (UTF-8 bytes of the serialised message): anything larger is split.
MAX_FRAME_BYTES = 1024 * 1024
# Characters per part: even at 4 bytes per character, each frame stays under the limit.
PART_CHARS = 200_000
AUTH_TIMEOUT_S = 10

# Allowlist of gateway → HA commands. Taken from the gateway (feature/home-assistant,
# services/ha/): client.py (`subscribe_events`, `unsubscribe_events`), home.py (`_REGISTRIES`,
# `_EXPOSE`, `get_states`, `call_service`) and actions.py (`CATALOG`). Extending the gateway
# means extending this: anything missing shows up as a `command not allowed` WARNING.
ALLOWED_TYPES = frozenset(
    {
        "unsubscribe_events",
        "get_states",
        "config/floor_registry/list",
        "config/area_registry/list",
        "config/device_registry/list",
        "config/entity_registry/list",
        # Read-only, by `entity_ids`: the only registry command that returns entity aliases.
        "config/entity_registry/get_entries",
        "config/label_registry/list",
        "homeassistant/expose_entity/list",
    }
)
# `subscribe_events` only with these `event_type`s (without one, HA would send every event).
ALLOWED_EVENTS = frozenset(
    {
        "state_changed",
        "floor_registry_updated",
        "area_registry_updated",
        "device_registry_updated",
        "entity_registry_updated",
        "label_registry_updated",
    }
)
_ONOFF = {"turn_on": (), "turn_off": (), "toggle": ()}
# `call_service`: domain → service → the `service_data` keys it may carry. A copy of the
# `CATALOG` in the gateway's actions.py (its `params`). Nothing else gets through: no `code`
# (alarm, lock), no `variables` (scripts) and no targeting keys (`entity_id`, `area_id`...).
SERVICE_PARAMS: dict[str, dict[str, frozenset[str]]] = {
    domain: {service: frozenset(params) for service, params in services.items()}
    for domain, services in {
        "light": {
            "turn_on": ("brightness_pct", "color_temp_kelvin", "rgb_color"),
            "turn_off": (),
            "toggle": (),
        },
        "switch": _ONOFF,
        "input_boolean": _ONOFF,
        "fan": {**_ONOFF, "set_percentage": ("percentage",)},
        "cover": {
            "open_cover": (),
            "close_cover": (),
            "stop_cover": (),
            "set_cover_position": ("position",),
        },
        "climate": {
            "set_temperature": ("temperature",),
            "set_hvac_mode": ("hvac_mode",),
            "turn_on": (),
            "turn_off": (),
        },
        "media_player": {
            "media_play": (),
            "media_pause": (),
            "media_stop": (),
            "media_next_track": (),
            "media_previous_track": (),
            "volume_set": ("volume_level",),
            "volume_mute": ("is_volume_muted",),
            "turn_on": (),
            "turn_off": (),
        },
        "scene": {"turn_on": ()},
        "script": {"turn_on": ()},
        "button": {"press": ()},
        "input_button": {"press": ()},
        "lock": {"lock": (), "unlock": (), "open": ()},
        "alarm_control_panel": {
            "alarm_arm_home": (),
            "alarm_arm_away": (),
            "alarm_arm_night": (),
            "alarm_disarm": (),
        },
        "valve": {"close_valve": (), "open_valve": (), "set_valve_position": ("position",)},
        "siren": {"turn_on": (), "turn_off": ()},
        "vacuum": {"start": (), "pause": (), "stop": (), "return_to_base": ()},
    }.items()
}
ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    domain: frozenset(services) for domain, services in SERVICE_PARAMS.items()
}
# The assistant whose exposure list the gateway reads (`homeassistant/expose_entity/list`).
EXPOSE_ASSISTANT = "conversation"


def _type(message: Any) -> Any:
    return message.get("type") if isinstance(message, dict) else None


def _str(value: Any) -> str:
    """`value` if it is a string; otherwise "" (it is in no list and the lookup does not fail)."""
    return value if isinstance(value, str) else ""


def _allowed(payload: dict[str, Any]) -> bool:
    kind = payload.get("type")
    if kind == "subscribe_events":
        return _str(payload.get("event_type")) in ALLOWED_EVENTS
    if kind == "call_service":
        services = ALLOWED_SERVICES.get(_str(payload.get("domain")), frozenset())
        return _str(payload.get("service")) in services
    return _str(kind) in ALLOWED_TYPES


def _exposed(hass: HomeAssistant, entity_id: str) -> bool:
    """Exposed to Assist. Without HA's exposure data (it cannot be known) it is not.

    Only for an entity that exists: asking HA about any other id would store it.
    """
    if hass.states.get(entity_id) is None:
        return False
    try:
        return async_should_expose(hass, EXPOSE_ASSISTANT, entity_id) is True
    except Exception:  # noqa: BLE001 — unknown exposure fails closed
        return False


def _service_call(hass: HomeAssistant, payload: dict[str, Any]) -> dict[str, Any] | None:
    """The `call_service` rebuilt with only what is allowed, or None if it is not allowed.

    One entity, of the service's domain, exposed to Assist, in `target.entity_id`; and in
    `service_data` only the parameters of that service. The command HA gets is built here,
    so no other key of the gateway's payload reaches HA.
    """
    domain = _str(payload.get("domain"))
    service = _str(payload.get("service"))
    params = SERVICE_PARAMS.get(domain, {}).get(service)
    if params is None:
        return None
    target = payload.get("target")
    if not isinstance(target, dict) or set(target) != {"entity_id"}:
        return None
    entity_id = target["entity_id"]
    if (
        not isinstance(entity_id, str)
        or not valid_entity_id(entity_id)
        or entity_id.split(".", 1)[0] != domain
        or not _exposed(hass, entity_id)
    ):
        return None
    data = payload.get("service_data", {})
    if data is None:
        data = {}
    if not isinstance(data, dict) or not set(data) <= params:
        return None
    command: dict[str, Any] = {
        "id": payload.get("id"),
        "type": "call_service",
        "domain": domain,
        "service": service,
        "target": {"entity_id": entity_id},
    }
    if data:
        command["service_data"] = dict(data)
    return command


def _drop_tokens(state: Any) -> bool:
    """Remove the access tokens HA puts in a state's attributes (cameras, media players).

    They open the camera or the picture without logging in; the gateway does not use them.
    True if something was removed.
    """
    attributes = state.get("attributes") if isinstance(state, dict) else None
    if not isinstance(attributes, dict):
        return False
    removed = attributes.pop("access_token", None) is not None
    for key in ("entity_picture", "entity_picture_local"):
        picture = attributes.get(key)
        if isinstance(picture, str) and "token=" in picture:
            del attributes[key]
            removed = True
    return removed


# What HA's text must contain for `_drop_tokens` to have something to remove: the key, the
# query parameter, or a `\u` escape (which could spell either). HA's JSON (orjson) only escapes
# control characters, so a text without any of them has no token.
_TOKEN_HINTS = ("access_token", "token=", "\\u")


def _maybe_tokens(text: str) -> bool:
    return any(hint in text for hint in _TOKEN_HINTS)


# A rule takes HA's parsed message and changes it in place: None if it must not leave HA,
# True if it changed, False if it leaves as HA wrote it.
Rule = Callable[[HomeAssistant, dict[str, Any]], "bool | None"]


def _as_is(hass: HomeAssistant, payload: dict[str, Any]) -> bool | None:
    """Leaves as HA wrote it: no state and no secret in it."""
    return False


def _states(hass: HomeAssistant, payload: dict[str, Any]) -> bool | None:
    """`get_states` results and `state_changed` events, without tokens."""
    changed = False
    if payload.get("type") == "result" and isinstance(payload.get("result"), list):
        for state in payload["result"]:
            changed = _drop_tokens(state) or changed
    elif payload.get("type") == "event":
        event = payload.get("event")
        data = event.get("data") if isinstance(event, dict) else None
        if isinstance(data, dict):
            changed = _drop_tokens(data.get("new_state")) or changed
            changed = _drop_tokens(data.get("old_state")) or changed
    return changed


# Rules that never need HA's text parsed (`_as_is`), or only when it may hold a token (`_states`).
_UNREAD = frozenset({_as_is})
_READ_IF_TOKENS = frozenset({_states})

# The answer of each command type that may reach HA. One missing here is not forwarded: a new
# entry in `ALLOWED_TYPES` needs its rule (a test checks it).
RESULT_RULES: dict[str, Rule] = {
    "call_service": _as_is,  # the context; `return_response` never reaches HA
    "subscribe_events": _as_is,
    "unsubscribe_events": _as_is,
    "get_states": _states,
    "config/floor_registry/list": _as_is,
    "config/area_registry/list": _as_is,
    "config/device_registry/list": _as_is,
    "config/entity_registry/list": _as_is,
    "config/entity_registry/get_entries": _as_is,
    "config/label_registry/list": _as_is,
    "homeassistant/expose_entity/list": _as_is,
}
# The events of each subscribed `event_type`. The same: one missing here is not forwarded.
EVENT_RULES: dict[str, Rule] = {
    "state_changed": _states,
    "floor_registry_updated": _as_is,
    "area_registry_updated": _as_is,
    "device_registry_updated": _as_is,
    "entity_registry_updated": _as_is,
    "label_registry_updated": _as_is,
}
# How HA writes a `result` (`id` first) and an `event` (`id` last, after its cached text; first
# would do too): its `id` and type without parsing the rest. Any other text is parsed.
_ID_HEAD = re.compile(r'\{"id":([1-9][0-9]{0,15}),"type":"(result|event)",')
_EVENT_HEAD = '{"type":"event",'
_EVENT_TAIL = re.compile(r',"id":([1-9][0-9]{0,15})\}\Z')


def _head(data: str) -> tuple[str, int] | None:
    """The type and `id` of HA's message, from its first or last characters; None if unsure."""
    if not data.endswith("}"):
        return None
    if head := _ID_HEAD.match(data):
        return head[2], int(head[1])
    if data.startswith(_EVENT_HEAD) and (tail := _EVENT_TAIL.search(data, max(0, len(data) - 24))):
        return "event", int(tail[1])
    return None


def _is_id(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _parse(data: str) -> dict[str, Any] | None:
    """HA's message, read once; None if it is not a JSON object (it does not leave HA)."""
    try:
        payload = json_loads(data)
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        _LOGGER.debug("Tunnel: message from HA is not an object, ignored")
        return None
    return payload


class HaTunnel:
    """Internal connection to the HA API, forwarded over the bridge."""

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
        # A message to the gateway (sometimes in parts) never interleaves with another.
        self._send_lock = asyncio.Lock()
        # Forwarded messages, in both directions.
        self.messages = 0
        # This session's commands sent to HA: `id` → type, until their `result` arrives;
        # subscriptions: `id` → `event_type`. And the last `id` sent (they only go up).
        self._pending: dict[int, str] = {}
        self._events: dict[int, str] = {}
        self._last_id = 0

    @callback
    def _set_state(self, value: str) -> None:
        if self.state != value:
            self.state = value
            self._on_change()

    @callback
    def start(self, send: Callable[[str], Awaitable[None]]) -> None:
        """Open the tunnel; `send` writes to the bridge with the gateway."""
        if self._task and not self._task.done():
            return  # a repeated `ready` does not open a second tunnel
        self._send = send
        self._task = self._hass.async_create_background_task(
            self._run(), "fogar_tunnel"
        )

    async def stop(self) -> None:
        """Close the internal connection without telling the gateway.

        Used by the bridge when it goes down and by the switch, which then sends `ha_ws_closed` `disabled`.
        """
        task = self._task
        if task:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as err:  # noqa: BLE001 - a tunnel failure does not bring down the bridge
                _LOGGER.error("The tunnel ended with an error: %s", type(err).__name__)
            if self._task is task:  # a tunnel started meanwhile is not forgotten: it can still be cut
                self._task = None
        self._set_state(TUNNEL_CLOSED)

    async def to_ha(self, payload: dict[str, Any]) -> None:
        """A command from the gateway, passed to HA as is (`id` untouched) if it is allowlisted."""
        if not _allowed(payload):
            await self._reject(payload)
            return
        if payload.get("type") == "call_service":
            command = _service_call(self._hass, payload)
            if command is None:
                await self._reject(payload)
                return
            payload = command
        msg_id = payload.get("id")
        if not _is_id(msg_id) or msg_id <= self._last_id:
            await self._reject(payload)  # HA would refuse it too; its answer could not be matched
            return
        ws = self._ha_ws
        text = json.dumps(payload)
        _LOGGER.debug(
            "Tunnel gateway → HA: type=%s id=%s len=%d",
            _type(payload),
            payload.get("id"),
            len(text),
        )
        if ws is None or ws.closed:
            _LOGGER.debug("Tunnel closed: command not sent")
            await self.unavailable(payload)
            return
        self._expect(payload)
        try:
            await ws.send_str(text)
        except (aiohttp.ClientError, ConnectionError) as err:
            _LOGGER.debug("Could not send the command to HA: %s", type(err).__name__)
            self._pending.pop(msg_id, None)
            self._events.pop(msg_id, None)
            await self.unavailable(payload)
            return
        self.messages += 1

    @callback
    def _expect(self, payload: dict[str, Any]) -> None:
        """Note a command about to go to HA, so that what HA answers can be let out."""
        msg_id: int = payload["id"]
        kind: str = payload["type"]
        self._last_id = msg_id
        self._pending[msg_id] = kind
        if kind == "subscribe_events":
            self._events[msg_id] = payload["event_type"]
        elif kind == "unsubscribe_events" and _is_id(sub := payload.get("subscription")):
            self._events.pop(sub, None)

    @callback
    def _rule(self, kind: Any, msg_id: Any) -> Rule | None:
        """The rule for a message from HA, or None if it must not leave HA."""
        if not _is_id(msg_id):
            return None
        if kind == "result":
            command = self._pending.pop(msg_id, None)
            return RESULT_RULES.get(command) if command else None
        if kind == "event":
            event_type = self._events.get(msg_id)
            return EVENT_RULES.get(event_type) if event_type else None
        return None

    async def _reject(self, payload: dict[str, Any]) -> None:
        """A disallowed command never reaches HA; the gateway gets a failed `result`, as if from HA.

        Only the (truncated) `type` goes to the log, never the content.
        """
        _LOGGER.warning(
            "Tunnel: command not allowed from the gateway (type=%.64r)", _type(payload)
        )
        await self._fail(payload, "not_allowed", "Command not allowed by the Fogar integration")

    async def unavailable(
        self, payload: dict[str, Any], send: Callable[[str], Awaitable[None]] | None = None
    ) -> None:
        """A command that did not reach HA (tunnel cut or closed): the gateway knows at once.

        It was never sent, so the gateway may tell the person it was not done. `send`: the
        bridge's, when the tunnel never started (switch off since startup).
        """
        await self._fail(payload, "unavailable", "The Home Assistant tunnel is not open", send)

    async def _fail(
        self,
        payload: dict[str, Any],
        code: str,
        message: str,
        send: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        send = send or self._send
        msg_id = payload.get("id")
        if send is None or not isinstance(msg_id, int) or isinstance(msg_id, bool):
            return
        reply = {
            "id": msg_id,
            "type": "result",
            "success": False,
            "error": {"code": code, "message": message},
        }
        try:
            async with self._send_lock:
                await send(json.dumps({"type": "ha_ws", "payload": reply}, ensure_ascii=False))
        except (aiohttp.ClientError, ConnectionError) as err:
            _LOGGER.debug("Could not reply to the gateway: %s", type(err).__name__)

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
                # The bridge went down: `FogarBridge` stops the tunnel and reopens it when it is back.
                _LOGGER.debug("Tunnel without bridge: %s", type(err).__name__)
                return
            if self.state == TUNNEL_OPEN:
                backoff = BACKOFF_INITIAL  # there was a good tunnel: start over
            if reason == TUNNEL_AUTH_INVALID and self.state != TUNNEL_AUTH_INVALID:
                _LOGGER.warning(
                    'Home Assistant rejected the "Fogar" user in the tunnel; retrying'
                )
            self._set_state(
                TUNNEL_AUTH_INVALID if reason == TUNNEL_AUTH_INVALID else TUNNEL_CLOSED
            )
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, BACKOFF_MAX)

    async def _session(self) -> str:
        """One internal connection, start to finish; return the `reason` it closed with."""
        api = self._hass.config.api
        if api is None:
            _LOGGER.debug("HA HTTP API not ready: tunnel not opened")
            return "unavailable"
        try:
            token = await self._token_provider()
        except Exception as err:  # noqa: BLE001 — boundary with another module: no token, no tunnel
            _LOGGER.warning("No token for the tunnel: %s", type(err).__name__)
            return "unavailable"
        scheme = "wss" if api.use_ssl else "ws"
        # Loopback: with SSL the certificate is for the public name, not 127.0.0.1.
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
                # The gateway's ids start again with each session.
                self._pending.clear()
                self._events.clear()
                self._last_id = 0
                await self._send_json(
                    {"type": "ha_ws_opened", "ha_version": reply.get("ha_version")}
                )
                _LOGGER.debug("Tunnel open")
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
            _LOGGER.debug("Tunnel: internal connection down: %s", type(err).__name__)
        finally:
            self._ha_ws = None
        return "unavailable"

    async def _forward(self, data: str) -> None:
        """A message from HA to the gateway, whole or split by characters, if its rule lets it out.

        HA's text is read at most once (orjson) and only written again if the rule changed it.
        If the rule needs nothing from it (`_UNREAD`, or `_READ_IF_TOKENS` with no token hint in
        the text), it is not even read: a `get_states` of thousands of entities, or each
        `state_changed` of a burst, goes out as HA wrote it.
        """
        payload: dict[str, Any] | None = None  # None: leaves with HA's own text
        if head := _head(data):
            kind, msg_id = head
            rule = self._rule(kind, msg_id)
            if rule is None:
                _LOGGER.debug("Tunnel: message from HA not let out (type=%s)", kind)
                return
            if rule not in _UNREAD and (rule not in _READ_IF_TOKENS or _maybe_tokens(data)):
                if (payload := _parse(data)) is None:
                    return
        else:
            if (payload := _parse(data)) is None:
                return
            kind, msg_id = payload.get("type"), payload.get("id")
            rule = self._rule(kind, msg_id)
            if rule is None:
                _LOGGER.debug("Tunnel: message from HA not let out (type=%.32r)", kind)
                return
        if payload is not None:
            changed = rule(self._hass, payload)
            if changed is None:
                return
            if not changed:
                payload = None
        if payload is None:
            text = '{"type":"ha_ws","payload":' + data + "}"
        else:
            text = json_dumps({"type": "ha_ws", "payload": payload})
        _LOGGER.debug(
            "Tunnel HA → gateway: type=%s id=%s len=%d", kind, msg_id, len(text)
        )
        assert self._send is not None
        async with self._send_lock:
            # Up to 4 bytes per character: short texts need no encoding to know they fit.
            if len(text) <= MAX_FRAME_BYTES // 4 or len(text.encode()) <= MAX_FRAME_BYTES:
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
