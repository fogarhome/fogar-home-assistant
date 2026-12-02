# Protocolo del puente Home Assistant ↔ gateway (borrador, v1)

> Borrador. La parte del gateway (`/ws/ha`) es la fase I0 del plan y aún no existe (comprobado en fogar-gateway 5.1.0). El alta por `/pair` sí funciona contra la 5.x.
> **Base: protocolo del gateway 5.0** (spec «Fogar Gateway 5.0» en el vault): `token` en el handshake, `protocol: 5`, scopes por aparato, API por competencias, todo en inglés y regla de extensión (se ignoran campos y tipos desconocidos; lo nuevo se añade sin romper).

## Principios

- **La conexión la abre siempre la integración**, hacia la URL del gateway, esté en casa o en una VPS.
- Una sola conexión a Home Assistant por gateway.
- El usuario de sistema "Fogar" en Home Assistant es **administrador por defecto**. El gateway filtra lo que puede hacer cada uno de sus usuarios según su rol.
- El control total va por un **túnel de la API WebSocket nativa de Home Assistant**: no se reimplementa la API.

## Alta (HTTP, ya existe en el gateway)

1. `GET <url>/.well-known/fogar-gateway` → `{"service": "fogar-gateway", "version", "instance_id"}` (desde la 5.0 sin `name`).
2. `POST <url>/pair` con `{"code", "name", "client_type": "ha", "output_mode": ["status"], "scopes": ["conversations:read", "conversations:write", "home:read"]}` (5.0: el aparato pide sus scopes; lo efectivo es lo pedido ∩ lo que aprueba el administrador al abrir el código; un aparato del hogar llega como mucho a esos tres) → `201 {"client_id", "name", "token", "scopes", "gateway": {"name", "version"}}`.
3. La integración guarda la URL, el `token` y los `scopes` concedidos en su entrada de configuración (versión 2 de la entrada; las de la versión 1 guardaban `client_key` y se migran solas).
4. Si la respuesta trae `client_key` y no `token`, el gateway es anterior a la 5.0: el alta se para con el error «gateway_too_old».

## Sesión del puente (WebSocket, por implementar en el gateway)

`ws(s)://<host>/ws/ha`

Primer mensaje de la integración (handshake):

```json
{"token": "…", "protocol": 5, "ha_version": "2026.11.2", "integration_version": "0.1.0"}
```

Respuesta del gateway:

```json
{"type": "ready", "gateway": "green-house", "version": "5.1.0", "protocol": 5}
```

- Keepalive: el ping/pong de WebSocket. Además, el gateway puede mandar `{"type": "ping", "id"}` y la integración contesta `{"type": "pong", "id"}`.
- Cierres: los mismos códigos que el protocolo de cliente (§13), incluidos 4003 (versión no soportada) y 4011 (falta un permiso; la clave sigue valiendo). 4010 o 4200 → la integración pide volver a emparejar (reauth). 4000–4899 → no reconecta sola. Cualquier otro → reconecta con backoff de 1 s a 60 s.

## Túnel de la API de Home Assistant (fase I2)

Propuesta: mensajes envoltorio con un canal.

```json
{"type": "ha_ws", "payload": { …mensaje de la API WebSocket de HA, tal cual… }}
```

- La integración abre dentro de Home Assistant una conexión a su propia API WebSocket con el token del usuario de sistema "Fogar" y reenvía en los dos sentidos.
- El gateway habla el protocolo de Home Assistant (ids, `subscribe_events`, `call_service`, `config/*_registry/list`…) como si estuviera conectado directamente.
- Pendiente: si se autentica la integración por el gateway (no viaja ningún token de HA, recomendado) o si se permite más de un túnel lógico por conexión.

## Permisos (5.0)

La integración es un **aparato del hogar** (se empareja con código, sin persona detrás). En la 5.0 un aparato del hogar llega como mucho a `conversations:*` y `home:read`; `home:admin` exige una persona. Por eso el puente necesita **un scope nuevo y propio**, que la regla de extensión permite añadir sin romper. Propuesta: `homeassistant:bridge`, solo concedible a aparatos `client_type: "ha"` y aprobado por un administrador al abrir el código. Pendiente de decidir.

## Canal Fogar → Home Assistant (fase I4): reutilizar la 5.0

En vez de inventar un canal propio dentro del puente, la integración usa las puertas que ya trae la 5.0:

- **Agente de conversación de Assist** → `POST /v1/chat/completions` con `X-Fogar-Conversation` (necesita `conversations:write`). Lo que se diga desde HA lo ven los demás aparatos de esa conversación.
- **Avisos y eventos de Fogar en HA** → `GET /events` (SSE, `conversations:read`): la integración los convierte en eventos y entidades de HA.
- **Entidades de los aparatos de Fogar** → `GET /home/devices` (`home:read`).

El WebSocket `/ws/ha` queda solo para el túnel de la API de Home Assistant.
