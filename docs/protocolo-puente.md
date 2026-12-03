# Protocolo del puente Home Assistant ↔ gateway

> **La fuente de verdad es el gateway:** [`docs/client-protocol.md` §17](https://github.com/fogarhome/fogar-gateway/blob/feature/home-assistant/docs/client-protocol.md#17-puente-de-home-assistant-wsha) de fogar-gateway, en la rama `feature/home-assistant`. Este documento solo dice **qué tiene que hacer la integración**. Si no coinciden, manda §17. Si en vivo algo no cuadra con §17, se arregla allí o se abre una issue en fogar-gateway.

## Dónde está cada cosa en el gateway (2026-12-02)

| Fase del gateway | Qué da | Dónde está |
|---|---|---|
| I0 ([#457](https://github.com/fogarhome/fogar-gateway/issues/457)) | `/ws/ha`, scope `homeassistant:bridge`, una conexión por gateway (4201) | `feature/home-assistant` |
| I2 ([#462](https://github.com/fogarhome/fogar-gateway/issues/462)) | Túnel `ha_ws`, copia viva de la casa, `/home/ha`, vista «Casa» | `feature/home-assistant` |
| I3 ([#464](https://github.com/fogarhome/fogar-gateway/issues/464)) | Control (`call_service` por el túnel), `ha_ws_closed` con `reason: "disabled"` | `feature/home-assistant` |

**Nada de esto está publicado todavía.** El gateway de producción (`main`, 5.1.x) no tiene `/ws/ha`. Para desarrollar, hay que usar un gateway de `feature/home-assistant` (ver `CLAUDE.md`, «Entorno de desarrollo»).

## Principios

- **La conexión la abre siempre la integración**, hacia la URL del gateway, esté en casa o en un servidor.
- **Una sola conexión por gateway.** Si conecta otra del mismo aparato, la anterior recibe 4201; si ya hay un puente vivo de otro aparato `ha`, la que llega recibe 4201 (el gateway nunca echa al vivo).
- **El túnel no reimplementa la API de HA:** el gateway habla el protocolo WebSocket nativo de HA a través de la integración, como si estuviera conectado directamente.
- **Ningún token de HA sale de HA:** ni al gateway, ni a los logs, ni a los diagnósticos.
- **La integración no decide nada sobre el control.** Qué acciones existen, quién puede hacerlas y qué hay que confirmar lo decide el gateway (catálogo cerrado y política, I3). La integración reenvía y, como mucho, corta.

## 1. Alta (HTTP)

1. `GET <url>/.well-known/fogar-gateway` → `{"service": "fogar-gateway", "version", "instance_id"}`.
2. `POST <url>/pair` con `{"code", "name", "client_type": "ha", "output_mode": ["status"], "scopes": [...]}` → `201 {"client_id", "name", "token", "scopes", "gateway": {"name", "version"}}`.
   - Hay que pedir `conversations:read`, `conversations:write`, `home:read` y **`homeassistant:bridge`** (issue #2). El gateway concede lo pedido ∩ lo que aprobó el administrador al abrir el código; `fogar-gw pair --type ha` propone esos cuatro.
   - Si `scopes` no trae `homeassistant:bridge`, no hay que crear la entrada: el puente cerraría con 4011. Hay que avisar de que el código se abra con `fogar-gw pair --type ha`.
   - **No hay que pedir `home:control`.** Es para quien actúa sobre la casa a través del gateway; la integración solo transporta.
3. Se guardan en la entrada (versión 2) la URL, el `token` y los `scopes` concedidos. Si la respuesta trae `client_key` y no `token`, el gateway es anterior a la 5.0 (`gateway_too_old`).

## 2. Conexión `/ws/ha`

Primer mensaje, JSON de texto:

```json
{"protocol": 5, "token": "fgr_…", "ha_version": "2026.11.2", "integration_version": "0.3.0"}
```

Respuesta: `{"type": "ready", "gateway": "…", "version": "…", "protocol": 5}`.

- El keepalive es el ping/pong de la librería WebSocket. **No hay `ping` de aplicación ni cierre por inactividad.**
- El gateway ignora lo que no entiende sin cerrar.

### Cierres: qué hace la integración

| Código | Qué significa | Qué hace la integración |
|---|---|---|
| 4000–4003 | Handshake mal formado o con otro `protocol` | No reconecta. Error en el log (4003: el gateway no habla el protocolo 5) |
| 4010 | Credencial inválida o aparato inactivo | Reauth (volver a emparejar) |
| 4011 | Falta `homeassistant:bridge` | No reconecta. *Repair issue* con cómo arreglarlo: `fogar-gw clients edit <ref> --set 'scopes:=["conversations:write","home:read","homeassistant:bridge"]'` o volver a emparejar con `--type ha` |
| 4200 | Credencial revocada (retirada, desactivada o clave rotada) | Reauth |
| 4201 | Sustituida por otra conexión del mismo aparato, o rechazada porque ya hay un puente vivo de otro aparato `ha` | *Repair issue* `bridge_taken` (quítalo o vuelve a emparejar con `--type ha`) y **reintenta cada 5 min** (`REPLACED_RETRY_S`) para entrar sola cuando el otro desaparezca. El `ready` borra el aviso |
| 4900 | No llegó el handshake a tiempo | Reconecta con espera |
| 1011, 1012 y cualquier otro | Error interno o reinicio del gateway | Reconecta con espera de 1 s a 60 s |

Tras 4011 o 4200 no se reconecta ni se abre túnel; tras 4201 tampoco hay túnel hasta el siguiente `ready`.

## 3. Túnel de la API de HA (I2, issues #3 y #4)

Tras el `ready`, la integración abre una conexión con la API WebSocket de **su** HA, dedicada al túnel, con el usuario de sistema «Fogar» (administrador: `homeassistant/expose_entity/list` lo exige). Se autentica dentro de HA y, con `auth_ok`, avisa al gateway.

| Sentido | Mensaje | Qué hace la integración |
|---|---|---|
| integración → gateway | `{"type": "ha_ws_opened", "ha_version": "…"}` | Lo manda tras `auth_ok`. Cada uno reinicia el túnel en el gateway (vuelve a sincronizar) |
| integración → gateway | `{"type": "ha_ws_closed", "reason": "auth_invalid" \| "disabled" \| "unavailable"}` | Lo manda cuando la conexión interna se cae (`unavailable`), HA rechaza al usuario (`auth_invalid`) o el interruptor la corta (`disabled`, issue #5) |
| gateway → integración | `{"type": "ha_ws", "payload": {…}}` | Manda `payload` a HA tal cual, sin tocar el `id`, **solo si su `type` está en la lista blanca** (ver abajo). Nunca viene partido |
| integración → gateway | `{"type": "ha_ws", "payload": {"id": n, "type": "result", "success": false, "error": {"code": "not_allowed", "message": "…"}}}` | Respuesta a una orden no permitida: no llega a HA; si trae `id` entero, se contesta con él |
| integración → gateway | `{"type": "ha_ws", "payload": {…}}` | Cada mensaje de HA, tal cual |
| integración → gateway | `{"type": "ha_ws_part", "data": "…", "last": false}` | Si el `ha_ws` serializado pasa de 1 MiB: se parte por **caracteres Unicode** (nunca por bytes), en trozos de como mucho **200 000** caracteres, el último con `last: true`, sin intercalar otro mensaje entre los trozos |

**Cómo conecta con HA.** Por red, a `ws(s)://127.0.0.1:<puerto>/api/websocket`, con el puerto y el SSL de `hass.config.api`; con SSL no se verifica el certificado (es loopback). Así se reenvían los mismos mensajes que ve el gateway y no se tocan internals de HA. Límite conocido: si `http.server_host` no escucha en loopback, o hay certificado de cliente obligatorio, el túnel se queda en `unavailable`.

**Usuario «Fogar».** Solo se guarda su id en la entrada, nunca un token. Si se borró, se desactivó o dejó de ser administrador, la integración lo recrea o lo repara sola. Se borra al quitar la integración.

**Reglas**

- **Nunca reenviar** `auth_required`, `auth` ni `auth_ok`.
- **Por la conexión del túnel no va nada propio:** ni `ping`, ni suscripciones, ni `supported_features`. Sin `coalesce_messages`: el gateway espera un mensaje de HA por `payload`. Si la integración necesita la API para otra cosa, abre otra conexión.
- **Lista blanca (gateway → HA):** `unsubscribe_events`, `get_states`, `config/{floor,area,device,entity,label}_registry/list`, `homeassistant/expose_entity/list`; `subscribe_events` solo con `event_type` `state_changed` o `{floor,area,device,entity,label}_registry_updated`; `call_service` solo con los dominio/servicio del catálogo de acciones del gateway (`ALLOWED_SERVICES` en `tunnel.py`). Se registra a WARNING solo el `type`. El contenido de `service_data` y `target` no se valida aquí: eso es del gateway.
- **Los `id` son del gateway** y empiezan en 1 tras cada `ha_ws_opened`.
- **Caídas:** tras `ha_ws_closed`, se reintenta con espera de 1 s a 60 s y, al volver, otro `ha_ws_opened`. Si cae el puente con el gateway, se cierra la conexión interna y se reabre cuando vuelva el puente.
- **Higiene:** el contenido del túnel nunca va al log por encima de DEBUG, y en DEBUG solo el tipo, el `id` y la longitud. Los diagnósticos dicen si el túnel está abierto y cuántos mensajes pasaron, nunca qué.

**Qué manda el gateway por el túnel.** Al abrirse: `subscribe_events` (`state_changed` y los cinco `*_registry_updated`), `config/{floor,area,device,entity,label}_registry/list`, `get_states` y `homeassistant/expose_entity/list`. Después, cada 30 s, otra vez `homeassistant/expose_entity/list`. Desde la I3, `call_service` sobre una entidad cada vez, solo con acciones de su catálogo y nunca con un `code`. Cada orden espera su `result` 10 s.

## 4. Interruptor «cortar desde HA» (I3, issue #5)

- Apagado: se cierra la conexión interna del túnel, se manda `{"type": "ha_ws_closed", "reason": "disabled"}` y no se reabre hasta encenderlo. El puente `/ws/ha` sigue conectado.
- En el gateway, la copia queda `disabled` y las lecturas y órdenes responden `503 ha_unavailable`. El panel dice «Cortado desde Home Assistant».
- Si el puente se reconecta con el interruptor apagado, hay que volver a mandar `ha_ws_closed` `disabled` (sin él, el gateway pasa a `disconnected`).
- El gateway nunca reabre el túnel por su cuenta: vuelve con el siguiente `ha_ws_opened`.
- El corte es de todo el túnel (lectura y control). No existe un corte solo del control.

## 5. Fogar dentro de HA (I4, issues #6 a #8)

Se usan las puertas de la 5.0 del gateway, no `/ws/ha`:

- **Aparatos de Fogar** → `GET /home/devices` (`home:read`). Un dispositivo de HA por aparato, con un sensor «Activo» (`is_active`, diagnóstico) y, con un gateway 5.2, un sensor «Conectado» (`connected`, `connected_since`) que se mantiene con los eventos `device_*` de `/events` (§18). La lista se relee al arrancar, con `resync`, cuando un turno nombra un aparato desconocido y cada 15 minutos; los aparatos que desaparecen quedan «no disponibles», no se borran.
- **Eventos y avisos** → `GET /events` (SSE, `conversations:read`), reconectando con `Last-Event-ID` y espera de 1 s a 60 s. Solo se pasan al bus de HA `fogar_turn_start` (`conversation`, `turn_id`, `origin`, `device_id`) y `fogar_turn_end` (`conversation`, `turn_id`, `reason`, `message_id`). Un aviso es un `turn_start` con `origin: "push"`. **Ningún evento lleva texto** del usuario ni del asistente.
- **Agente de conversación de Assist** → `POST /v1/chat/completions` (`conversations:write`) con `stream: true` y **sin `X-Fogar-Conversation`**: así el gateway usa la conversación diaria del aparato `ha`. Se manda solo la última frase; la continuidad la pone el gateway. Los fragmentos del SSE (`choices[0].delta.content`, hasta `data: [DONE]`) pasan a Assist al llegar (`_attr_supports_streaming`). Los códigos de error estables se traducen a mensajes cortos de Assist, vengan como JSON antes del flujo (401, 403, 400, 404…) o como `error.message` dentro del flujo; un error o un corte a mitad no deja media respuesta en el historial: Assist ve el error. Un gateway que responda JSON normal (sin `stream`) se acepta como respuesta entera. Tope de red: 300 s sin recibir nada (se reinicia con cada fragmento) y 900 s en total. Ni la frase ni la respuesta van al log.
- **`notify` por los aparatos de Fogar** → aún no existe en el gateway (issue #8).
