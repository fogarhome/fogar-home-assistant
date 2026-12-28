"""Fogar as an Assist conversation agent (I4, issue #7)."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncGenerator
from typing import Literal

import aiohttp
from homeassistant.components import conversation
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import intent
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import FogarConfigEntry
from .api import read_json
from .const import CONF_GATEWAY_NAME, CONF_TOKEN, CONF_URL, DOMAIN
from .ha_user import async_may_control

_LOGGER = logging.getLogger(__name__)

CHAT_PATH = "/v1/chat/completions"
# The gateway cuts a turn with no progress after 120 s (TURN_TIMEOUT_S) and /v1 may wait
# another 120 s for the conversation to become free: `sock_read` (300 s without a single byte,
# reset by every chunk) sits above that and never cuts a live stream. `total` is only the
# ceiling for a gateway that trickles forever: it must not cut a normal long answer.
# `sock_connect`: this timeout replaces the session's, so without it an unreachable gateway
# (packets dropped) would leave Assist waiting for the kernel's SYN retries (~2 min).
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=900, sock_connect=10, sock_read=300)
# Characters of one answer: far above anything Assist says; past it, the answer is an error.
MAX_ANSWER_CHARS = 100_000

# Short messages (es, en) for the gateway's stable error codes (§13/§17 of client-protocol.md).
_TIMEOUT = ("Fogar tardó demasiado en responder.", "Fogar took too long to answer.")
_UNAVAILABLE = ("El agente de Fogar no está disponible ahora.", "The Fogar agent is not available right now.")
_INTERNAL = ("Fogar tuvo un error interno.", "Fogar had an internal error.")
_MESSAGES = {
    "turn_timeout": _TIMEOUT,
    "turn_overflow": _TIMEOUT,
    "orchestrator_timeout": _TIMEOUT,
    "turn_cancelled": ("Otro dispositivo cortó la respuesta de Fogar.", "Another device cut Fogar's answer short."),
    "turn_absorbed": ("Fogar no pudo responder a esa frase. Inténtalo otra vez.", "Fogar could not answer that. Try again."),
    "orchestrator_unavailable": _UNAVAILABLE,
    "orchestrator_disconnected": _UNAVAILABLE,
    "orchestrator_send_failed": _UNAVAILABLE,
    "orchestrator_agent_unavailable": _UNAVAILABLE,
    "orchestrator_rate_limited": ("El modelo de Fogar ha llegado a su límite. Inténtalo más tarde.", "Fogar's model hit its limit. Try again later."),
    "orchestrator_auth_failed": ("El modelo de Fogar no está bien configurado: avisa al administrador.", "Fogar's model is misconfigured: tell the administrator."),
    "orchestrator_model_unavailable": ("El modelo de Fogar no está bien configurado: avisa al administrador.", "Fogar's model is misconfigured: tell the administrator."),
    "empty_message": ("La frase estaba vacía.", "The sentence was empty."),
}
_PAIR_AGAIN = (
    "Fogar no reconoce a Home Assistant: hay que volver a emparejarlo.",
    "Fogar does not recognise Home Assistant: it has to be paired again.",
)
_UNREACHABLE = ("No se pudo alcanzar el gateway de Fogar.", "Could not reach the Fogar gateway.")
_NOT_ALLOWED = ("No tienes permiso para pedirle cosas a Fogar.", "You are not allowed to ask Fogar for things.")


class _StreamError(Exception):
    """The SSE stream did not end well: carries the (es, en) message the user will see."""

    def __init__(self, message: tuple[str, str]) -> None:
        super().__init__()
        self.message = message


def _known(code: object) -> str | None:
    """Known codes only: a proxy could return free text (or an object) in `error`."""
    return code if isinstance(code, str) and code in _MESSAGES else None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FogarConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([FogarConversationEntity(entry)])


class FogarConversationEntity(
    conversation.ConversationEntity, conversation.AbstractConversationAgent
):
    """Each Assist sentence goes to `/v1/chat/completions`, into the device's daily conversation."""

    _attr_has_entity_name = True
    _attr_name = None  # takes the device name
    _attr_supports_streaming = True  # Assist starts speaking with the first chunk

    def __init__(self, entry: FogarConfigEntry) -> None:
        self._entry = entry
        self._attr_unique_id = entry.entry_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.data.get(CONF_GATEWAY_NAME, "Fogar"),
            manufacturer="Fogar",
            model="Gateway",
        )

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        return MATCH_ALL

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        conversation.async_set_agent(self.hass, self._entry, self)

    async def async_will_remove_from_hass(self) -> None:
        conversation.async_unset_agent(self.hass, self._entry)
        await super().async_will_remove_from_hass()

    async def _async_handle_message(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> conversation.ConversationResult:
        if await async_may_control(self.hass, user_input.context.user_id):
            error = await self._ask(user_input.text, chat_log)
        else:
            _LOGGER.warning("Fogar: sentence from a user without control permission, not sent")
            error = _NOT_ALLOWED
        if error is not None:
            es, en = error
            response = intent.IntentResponse(language=user_input.language)
            response.async_set_error(
                intent.IntentResponseErrorCode.FAILED_TO_HANDLE,
                es if user_input.language.split("-")[0] == "es" else en,
            )
            return conversation.ConversationResult(
                response=response, conversation_id=chat_log.conversation_id
            )
        return conversation.async_get_result_from_chat_log(user_input, chat_log)

    async def _deltas(
        self, resp: aiohttp.ClientResponse
    ) -> AsyncGenerator[conversation.AssistantContentDeltaDict]:
        """Read the /v1 SSE (OpenAI format) and pass it to HA as chat_log deltas.

        A gateway error mid-stream arrives as `data: {"error": {"message": <code>}}`
        (client-protocol.md §9). `_StreamError` is raised here before the chat_log closes the
        message, so what was already said does not stay in the history as a good answer.
        """
        yield {"role": "assistant"}
        spoke = False
        said = 0
        async for raw in resp.content:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue  # SSE comments and blank lines
            payload = line[5:].strip()
            if payload == "[DONE]":
                if not spoke:
                    _LOGGER.warning("Fogar: /v1 answer without text")
                    raise _StreamError(_INTERNAL)
                return
            try:
                chunk = json.loads(payload)
                if "error" in chunk:
                    err = chunk["error"]
                    code = _known(err.get("message") if isinstance(err, dict) else None)
                    _LOGGER.warning("Fogar: /v1 cut the stream with an error (%s)", code or "-")
                    raise _StreamError(_MESSAGES.get(code, _INTERNAL))
                choice = chunk["choices"][0]
                content = choice["delta"].get("content")
                finish = choice.get("finish_reason")
            except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                _LOGGER.warning("Fogar: /v1 chunk with unexpected format")
                raise _StreamError(_INTERNAL) from None
            if finish == "error":
                raise _StreamError(_INTERNAL)
            if isinstance(content, str) and content:
                spoke = True
                said += len(content)
                if said > MAX_ANSWER_CHARS:
                    _LOGGER.warning("Fogar: /v1 answer too long, cut")
                    raise _StreamError(_INTERNAL)
                yield {"content": content}
        # EOF without `[DONE]`: the answer is truncated, like a network cut.
        _LOGGER.warning("Fogar: /v1 stream closed before finishing")
        raise _StreamError(_UNREACHABLE)

    async def _ask(
        self, text: str, chat_log: conversation.ChatLog
    ) -> tuple[str, str] | None:
        """Send the sentence to the gateway. Return the error message, or None if it answered.

        Without `X-Fogar-Conversation` the gateway uses the device's daily conversation, and /v1
        does not return the conversation id: there is nothing to remember between sentences.
        Neither the sentence nor the answer goes to the log: only codes.

        Requests `stream: true`. Errors before the stream (401, 403, 400, 404, 409) and an old
        gateway that ignores `stream` arrive as plain JSON and are handled as before.
        """
        data = self._entry.data  # read every time: a reauth changes the token
        try:
            async with async_get_clientsession(self.hass).post(
                f"{data[CONF_URL]}{CHAT_PATH}",
                json={"messages": [{"role": "user", "content": text}], "stream": True},
                headers={"Authorization": f"Bearer {data[CONF_TOKEN]}"},
                timeout=REQUEST_TIMEOUT,
            ) as resp:
                status = resp.status
                if status == 200 and resp.content_type == "text/event-stream":
                    async for _ in chat_log.async_add_delta_content_stream(
                        self.entity_id, self._deltas(resp)
                    ):
                        pass
                    return None
                try:
                    body = await read_json(resp)
                except (ValueError, RecursionError):
                    body = None
        except _StreamError as err:
            return err.message
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.warning("Fogar: gateway unreachable (%s)", type(err).__name__)
            return _UNREACHABLE
        body = body if isinstance(body, dict) else {}

        if status == 200:
            try:
                content = body["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError):
                content = None
            if not isinstance(content, str) or len(content) > MAX_ANSWER_CHARS:
                _LOGGER.warning("Fogar: /v1 answer with unexpected format")
                return _INTERNAL
            chat_log.async_add_assistant_content_without_tools(
                conversation.AssistantContent(
                    agent_id=self.entity_id, content=content
                )
            )
            return None

        code = _known(body.get("error"))
        _LOGGER.warning("Fogar: /v1 answered %s (%s)", status, code or "-")
        # 401, or 403 `missing_scope` (no `error` key): the credential is not valid. A 403
        # `forbidden` (agent not allowed) does carry `error` and falls back to the generic message.
        if status == 401 or (status == 403 and "error" not in body):
            return _PAIR_AGAIN
        return _MESSAGES.get(code, _INTERNAL)
