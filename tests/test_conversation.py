"""Fogar como agente de conversación de Assist (issue #7), contra un `/v1` falso."""

import asyncio
import json
import logging
from unittest.mock import patch

import aiohttp
import pytest
from aiohttp import web
from homeassistant.components import conversation
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.fogar.const import CONF_TOKEN, DOMAIN

TOKEN = "fgr_secreto"
FRASE = "enciende la luz del salón"
RESPUESTA = "Hecho, ya está encendida"
PIEZAS = ["Hecho, ", "ya está ", "encendida"]
assert "".join(PIEZAS) == RESPUESTA
# Respuesta JSON de un gateway que ignora `stream` (versión antigua).
JSON_OK = {
    "id": "chatcmpl-abc",
    "object": "chat.completion",
    "choices": [
        {
            "message": {"role": "assistant", "content": RESPUESTA},
            "index": 0,
            "finish_reason": "stop",
        }
    ],
    "usage": {"prompt_tokens": 0, "completion_tokens": 1, "total_tokens": 1},
}


def _sse(payload: dict | str) -> str:
    return f"data: {payload if isinstance(payload, str) else json.dumps(payload)}\n\n"


def _chunk(text: str) -> str:
    return _sse({"id": "c", "object": "chat.completion.chunk", "choices": [{"delta": {"content": text}, "index": 0, "finish_reason": None}]})


def _finish(reason: str) -> str:
    return _sse({"id": "c", "object": "chat.completion.chunk", "choices": [{"delta": {}, "index": 0, "finish_reason": reason}]})


def _error(code: str) -> list[str]:
    """Un fallo a mitad de turno, como lo cierra openai_routes.py."""
    return [_sse({"error": {"message": code, "type": "server_error"}}), _finish("error"), _sse("[DONE]")]


OK_STREAM = [*map(_chunk, PIEZAS), _finish("stop"), _sse("[DONE]")]


class FakeV1:
    """`/v1/chat/completions` con los formatos reales del gateway (openai_routes.py).

    Por omisión responde un SSE (`events`). Con `body` responde JSON con `status`: los errores
    previos al flujo (401, 400, 404…) y un gateway antiguo que ignora `stream`.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[dict, dict]] = []
        self.status = 200
        self.body: dict | None = None
        self.events: list[str] = OK_STREAM
        self.cut = False  # cierra la conexión tras los eventos, sin terminar el flujo
        self.delay = 0.0  # antes de responder
        self.gap = 0.0  # entre eventos

    async def handler(self, request: web.Request) -> web.StreamResponse:
        self.calls.append((dict(request.headers), await request.json()))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.body is not None:
            return web.json_response(self.body, status=self.status)
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        for event in self.events:
            await resp.write(event.encode())
            if self.gap:
                await asyncio.sleep(self.gap)
        if self.cut:
            request.transport.close()
        return resp


@pytest.fixture
async def v1(aiohttp_server, socket_enabled) -> tuple[FakeV1, str]:
    fake = FakeV1()
    app = web.Application()
    app.router.add_post("/v1/chat/completions", fake.handler)
    server = await aiohttp_server(app)
    return fake, f"http://{server.host}:{server.port}"


async def _setup(hass: HomeAssistant, url: str) -> str:
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, data={"url": url, CONF_TOKEN: TOKEN}
    )
    entry.add_to_hass(hass)
    with patch("custom_components.fogar.FogarBridge.start"):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    entity_id = er.async_get(hass).async_get_entity_id(
        "conversation", DOMAIN, entry.entry_id
    )
    assert entity_id
    return entity_id


async def _say(hass, entity_id, text=FRASE, language="es", conversation_id=None):
    result = await conversation.async_converse(
        hass, text, conversation_id, Context(), language=language, agent_id=entity_id
    )
    return result.as_dict()["response"], result


@pytest.fixture
def chat_log_spy():
    """Anota los deltas que entran al chat_log y el contenido que este da por bueno."""
    deltas: list[dict] = []
    added: list[object] = []
    original = conversation.ChatLog.async_add_delta_content_stream

    async def spy(self, agent_id, stream):
        async def tap():
            async for delta in stream:
                deltas.append(delta)
                yield delta

        async for content in original(self, agent_id, tap()):
            added.append(content)
            yield content

    with patch.object(conversation.ChatLog, "async_add_delta_content_stream", spy):
        yield deltas, added


async def test_sentence_goes_to_fogar_and_answer_comes_back(hass, v1) -> None:
    fake, url = v1
    entity_id = await _setup(hass, url)
    response, _ = await _say(hass, entity_id)
    assert response["response_type"] == "action_done"
    assert response["speech"]["plain"]["speech"] == RESPUESTA

    headers, body = fake.calls[0]
    assert headers["Authorization"] == f"Bearer {TOKEN}"
    # Sin X-Fogar-Conversation: el gateway cae en la conversación diaria del aparato.
    assert "X-Fogar-Conversation" not in headers
    assert body == {"messages": [{"role": "user", "content": FRASE}], "stream": True}


async def test_fragments_reach_the_chat_log_in_order(hass, v1, chat_log_spy) -> None:
    fake, url = v1
    deltas, added = chat_log_spy
    response, _ = await _say(hass, await _setup(hass, url))
    assert deltas == [{"role": "assistant"}, *({"content": p} for p in PIEZAS)]
    assert [c.content for c in added] == [RESPUESTA]  # un solo mensaje, completo
    assert response["speech"]["plain"]["speech"] == RESPUESTA


async def test_old_gateway_without_streaming_answers_json(hass, v1) -> None:
    fake, url = v1
    fake.body = JSON_OK
    response, _ = await _say(hass, await _setup(hass, url))
    assert response["response_type"] == "action_done"
    assert response["speech"]["plain"]["speech"] == RESPUESTA


@pytest.mark.parametrize(
    ("codigo", "texto"),
    [
        ("turn_timeout", "tardó demasiado"),
        ("orchestrator_rate_limited", "límite"),
        ("internal_error", "error interno"),
        ("orchestrator_loquesea", "error interno"),
    ],
)
@pytest.mark.parametrize("antes", [[], PIEZAS[:2]])
async def test_error_inside_the_stream_is_an_assist_error(
    hass, v1, chat_log_spy, codigo, texto, antes
) -> None:
    """Con o sin texto ya enviado, el usuario ve el error, no media respuesta como buena."""
    fake, url = v1
    _, added = chat_log_spy
    fake.events = [*map(_chunk, antes), *_error(codigo)]
    response, _ = await _say(hass, await _setup(hass, url))
    assert response["response_type"] == "error"
    habla = response["speech"]["plain"]["speech"]
    assert texto in habla
    assert codigo not in habla and not any(p in habla for p in antes)
    assert added == []  # lo ya dicho no queda en el historial como respuesta


async def test_error_finish_without_error_object_is_an_error(hass, v1) -> None:
    fake, url = v1
    fake.events = [_chunk(PIEZAS[0]), _finish("error"), _sse("[DONE]")]
    response, _ = await _say(hass, await _setup(hass, url))
    assert response["response_type"] == "error"
    assert "error interno" in response["speech"]["plain"]["speech"]


@pytest.mark.parametrize("cut", [True, False])
async def test_stream_cut_midway_is_not_a_good_answer(hass, v1, chat_log_spy, cut) -> None:
    """Corte de red (o EOF sin `[DONE]`) a mitad: error de alcance, nada en el historial."""
    fake, url = v1
    _, added = chat_log_spy
    fake.events, fake.cut = [_chunk(PIEZAS[0]), _chunk(PIEZAS[1])], cut
    response, _ = await _say(hass, await _setup(hass, url))
    assert response["response_type"] == "error"
    assert "alcanzar" in response["speech"]["plain"]["speech"]
    assert added == []


@pytest.mark.parametrize("events", [[_finish("stop"), _sse("[DONE]")], ["data: no es json\n\n"], [_sse([1])]])
async def test_empty_or_malformed_stream_is_an_internal_error(hass, v1, events) -> None:
    fake, url = v1
    fake.events = events
    response, _ = await _say(hass, await _setup(hass, url))
    assert response["response_type"] == "error"
    assert "error interno" in response["speech"]["plain"]["speech"]


async def test_sse_comments_and_blank_lines_are_ignored(hass, v1) -> None:
    fake, url = v1
    fake.events = [": keep-alive\n\n", *OK_STREAM[:1], "\n", *OK_STREAM[1:]]
    response, _ = await _say(hass, await _setup(hass, url))
    assert response["speech"]["plain"]["speech"] == RESPUESTA


async def test_follow_up_in_same_assist_conversation(hass, v1) -> None:
    fake, url = v1
    entity_id = await _setup(hass, url)
    _, first = await _say(hass, entity_id)
    await _say(hass, entity_id, "y la del baño", conversation_id=first.conversation_id)
    # El gateway guarda el historial; HA solo manda la última frase.
    assert fake.calls[1][1]["messages"] == [{"role": "user", "content": "y la del baño"}]
    assert all("X-Fogar-Conversation" not in h for h, _ in fake.calls)


@pytest.mark.parametrize(
    ("codigo", "status", "texto"),
    [
        ("turn_timeout", 502, "tardó demasiado"),
        ("turn_cancelled", 502, "cortó"),
        ("turn_absorbed", 502, "otra vez"),
        ("orchestrator_unavailable", 502, "no está disponible"),
        ("orchestrator_rate_limited", 502, "límite"),
        ("orchestrator_auth_failed", 502, "administrador"),
        ("internal_error", 502, "error interno"),
        ("empty_message", 400, "vacía"),
        ("conversation_not_found", 404, "error interno"),
    ],
)
async def test_stable_errors_become_assist_errors(hass, v1, codigo, status, texto) -> None:
    fake, url = v1
    fake.status, fake.body = status, {"error": codigo}
    entity_id = await _setup(hass, url)
    response, _ = await _say(hass, entity_id)
    assert response["response_type"] == "error"
    assert texto in response["speech"]["plain"]["speech"]


async def test_unknown_orchestrator_code_has_generic_message(hass, v1) -> None:
    fake, url = v1
    fake.status, fake.body = 502, {"error": "orchestrator_loquesea"}
    entity_id = await _setup(hass, url)
    response, _ = await _say(hass, entity_id)
    assert response["response_type"] == "error"
    assert "orchestrator_loquesea" not in response["speech"]["plain"]["speech"]


@pytest.mark.parametrize("status", [401, 403])
async def test_auth_errors_ask_to_pair_again(hass, v1, status) -> None:
    fake, url = v1
    fake.status, fake.body = status, {"detail": "authentication required"}
    entity_id = await _setup(hass, url)
    response, _ = await _say(hass, entity_id)
    assert response["response_type"] == "error"
    assert "emparej" in response["speech"]["plain"]["speech"]


async def test_english_user_gets_english(hass, v1) -> None:
    fake, url = v1
    fake.status, fake.body = 502, {"error": "turn_timeout"}
    entity_id = await _setup(hass, url)
    response, _ = await _say(hass, entity_id, language="en")
    assert "too long" in response["speech"]["plain"]["speech"]


async def test_unreachable_gateway(hass, socket_enabled) -> None:
    entity_id = await _setup(hass, "http://127.0.0.1:1")
    response, _ = await _say(hass, entity_id)
    assert response["response_type"] == "error"
    assert "alcanzar" in response["speech"]["plain"]["speech"]


@pytest.mark.parametrize(
    ("timeout", "delay", "gap"),
    [
        (aiohttp.ClientTimeout(sock_read=0.1), 1, 0),  # gateway mudo: sin recibir nada
        (aiohttp.ClientTimeout(sock_read=0.1), 0, 1),  # se queda callado a mitad del flujo
        (aiohttp.ClientTimeout(total=0.1), 0, 0.05),  # techo total, aunque el flujo esté vivo
    ],
)
async def test_network_timeout(hass, v1, chat_log_spy, timeout, delay, gap) -> None:
    fake, url = v1
    _, added = chat_log_spy
    fake.delay, fake.gap = delay, gap
    entity_id = await _setup(hass, url)
    with patch("custom_components.fogar.conversation.REQUEST_TIMEOUT", timeout):
        response, _ = await _say(hass, entity_id)
    assert response["response_type"] == "error"
    assert "alcanzar" in response["speech"]["plain"]["speech"]
    assert added == []


async def test_live_stream_is_not_cut_by_the_idle_timeout(hass, v1) -> None:
    """El tiempo sin recibir nada se reinicia con cada fragmento: dura más que `sock_read`."""
    fake, url = v1
    fake.gap = 0.06
    entity_id = await _setup(hass, url)
    with patch(
        "custom_components.fogar.conversation.REQUEST_TIMEOUT",
        aiohttp.ClientTimeout(sock_read=0.15),
    ):
        response, _ = await _say(hass, entity_id)
    assert response["speech"]["plain"]["speech"] == RESPUESTA


async def test_nothing_private_in_logs(hass, v1, caplog) -> None:
    fake, url = v1
    caplog.set_level(logging.DEBUG)
    entity_id = await _setup(hass, url)
    await _say(hass, entity_id)
    fake.status, fake.body = 502, {"error": "turn_timeout"}
    await _say(hass, entity_id)
    fake.body, fake.events = None, [_chunk(RESPUESTA), *_error("texto libre con datos")]
    await _say(hass, entity_id)
    # El core de HA sí registra la frase en DEBUG; aquí solo se vigila lo de la integración.
    nuestro = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("custom_components.fogar"))
    for secreto in (FRASE, RESPUESTA, TOKEN, "texto libre"):
        assert secreto not in nuestro


async def test_non_string_content_is_an_internal_error(hass, v1) -> None:
    """Un cuerpo raro (un proxy, por ejemplo) no revienta dentro de Assist."""
    fake, url = v1
    fake.body = {"choices": [{"message": {"role": "assistant", "content": 123}}]}  # JSON 200, sin stream
    response, _ = await _say(hass, await _setup(hass, url))
    assert response["response_type"] == "error"
    assert "error interno" in response["speech"]["plain"]["speech"]


async def test_free_text_error_code_stays_out_of_the_log(hass, v1, caplog) -> None:
    fake, url = v1
    fake.status, fake.body = 502, {"error": "texto libre de un proxy con datos"}
    await _say(hass, await _setup(hass, url))
    assert "texto libre" not in caplog.text
