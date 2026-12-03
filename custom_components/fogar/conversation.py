"""Fogar como agente de conversación de Assist (I4, issue #7)."""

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
from .const import CONF_GATEWAY_NAME, CONF_TOKEN, CONF_URL, DOMAIN

_LOGGER = logging.getLogger(__name__)

CHAT_PATH = "/v1/chat/completions"
# El gateway corta un turno sin progreso a los 120 s (TURN_TIMEOUT_S) y /v1 puede esperar
# otros 120 s a que la conversación quede libre: `sock_read` (300 s sin recibir un solo byte,
# se reinicia con cada fragmento) va por encima y no corta un flujo vivo. `total` es solo el
# techo de un gateway que gotea sin parar: no debe cortar una respuesta larga normal.
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=900, sock_read=300)

# Mensajes cortos (es, en) para los códigos estables del gateway (§13/§17 de client-protocol.md).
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


class _StreamError(Exception):
    """El flujo SSE no acabó bien: lleva el mensaje (es, en) que verá el usuario."""

    def __init__(self, message: tuple[str, str]) -> None:
        super().__init__()
        self.message = message


def _known(code: object) -> str | None:
    """Solo códigos conocidos: un proxy podría devolver texto libre (o un objeto) en `error`."""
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
    """Cada frase de Assist va a `/v1/chat/completions`, a la conversación diaria del aparato."""

    _attr_has_entity_name = True
    _attr_name = None  # toma el nombre del dispositivo
    _attr_supports_streaming = True  # Assist empieza a hablar con el primer fragmento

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
        error = await self._ask(user_input.text, chat_log)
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
        """Lee el SSE de /v1 (formato OpenAI) y lo pasa a HA como deltas del chat_log.

        Un error del gateway a mitad de flujo llega como `data: {"error": {"message": <código>}}`
        (client-protocol.md §9). Aquí se lanza `_StreamError` antes de que el chat_log cierre el
        mensaje: lo ya dicho no queda en el historial como respuesta buena.
        """
        yield {"role": "assistant"}
        spoke = False
        async for raw in resp.content:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue  # comentarios y líneas en blanco del SSE
            payload = line[5:].strip()
            if payload == "[DONE]":
                if not spoke:
                    _LOGGER.warning("Fogar: respuesta de /v1 sin texto")
                    raise _StreamError(_INTERNAL)
                return
            try:
                chunk = json.loads(payload)
                if "error" in chunk:
                    err = chunk["error"]
                    code = _known(err.get("message") if isinstance(err, dict) else None)
                    _LOGGER.warning("Fogar: /v1 cortó el flujo con un error (%s)", code or "-")
                    raise _StreamError(_MESSAGES.get(code, _INTERNAL))
                choice = chunk["choices"][0]
                content = choice["delta"].get("content")
                finish = choice.get("finish_reason")
            except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                _LOGGER.warning("Fogar: fragmento de /v1 con formato inesperado")
                raise _StreamError(_INTERNAL) from None
            if finish == "error":
                raise _StreamError(_INTERNAL)
            if isinstance(content, str) and content:
                spoke = True
                yield {"content": content}
        # EOF sin `[DONE]`: la respuesta está truncada, como un corte de red.
        _LOGGER.warning("Fogar: flujo de /v1 cerrado sin terminar")
        raise _StreamError(_UNREACHABLE)

    async def _ask(
        self, text: str, chat_log: conversation.ChatLog
    ) -> tuple[str, str] | None:
        """Manda la frase al gateway. Devuelve el mensaje de error, o None si respondió.

        Sin `X-Fogar-Conversation` el gateway usa la conversación diaria del aparato, y /v1
        no devuelve el id de conversación: no hay nada que recordar entre frases. Ni la
        frase ni la respuesta van al log: solo códigos.

        Pide `stream: true`. Los errores previos al flujo (401, 403, 400, 404, 409) y un gateway
        antiguo que ignore `stream` llegan como JSON normal, y se tratan como siempre.
        """
        data = self._entry.data  # se lee cada vez: un reauth cambia el token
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
                    body = await resp.json(content_type=None)
                except (aiohttp.ContentTypeError, ValueError):
                    body = None
        except _StreamError as err:
            return err.message
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.warning("Fogar: gateway no alcanzable (%s)", type(err).__name__)
            return _UNREACHABLE
        body = body if isinstance(body, dict) else {}

        if status == 200:
            try:
                content = body["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError):
                content = None
            if not isinstance(content, str):
                _LOGGER.warning("Fogar: respuesta de /v1 con formato inesperado")
                return _INTERNAL
            chat_log.async_add_assistant_content_without_tools(
                conversation.AssistantContent(
                    agent_id=self.entity_id, content=content
                )
            )
            return None

        code = _known(body.get("error"))
        _LOGGER.warning("Fogar: /v1 respondió %s (%s)", status, code or "-")
        # 401, o 403 `missing_scope` (sin clave `error`): la credencial no vale. Un 403
        # `forbidden` (agente no permitido) sí trae `error` y cae en el mensaje genérico.
        if status == 401 or (status == 403 and "error" not in body):
            return _PAIR_AGAIN
        return _MESSAGES.get(code, _INTERNAL)
