# Protocolo del puente Home Assistant ↔ gateway (borrador, v1)

> Borrador. La parte del gateway (`/ws/ha`) es la fase I0 del plan y aún no existe.

## Principios

- **La conexión la abre siempre la integración**, hacia la URL del gateway, esté en casa o en una VPS.
- Una sola conexión a Home Assistant por gateway.
- El usuario de sistema "Fogar" en Home Assistant es **administrador por defecto**. El gateway filtra lo que puede hacer cada uno de sus usuarios según su rol.
- El control total va por un **túnel de la API WebSocket nativa de Home Assistant**: no se reimplementa la API.

## Alta (HTTP, ya existe en el gateway)

1. `GET <url>/.well-known/fogar-gateway` → `{"service": "fogar-gateway", "name", "version", "instance_id"}`.
2. `POST <url>/pair` con `{"code", "name", "client_type": "ha", "output_mode": ["status"]}` → `201 {"client_id", "name", "client_key", "gateway"}`.
3. La integración guarda la URL y la `client_key` en su entrada de configuración.

## Sesión del puente (WebSocket, por implementar en el gateway)

`ws(s)://<host>/ws/ha`

Primer mensaje de la integración (handshake):

```json
{"client_key": "…", "protocol": 1, "ha_version": "2026.11.2", "integration_version": "0.1.0"}
```

Respuesta del gateway:

```json
{"type": "ready", "gateway": "green-house", "version": "4.1.0", "protocol": 1}
```

- Keepalive: el ping/pong de WebSocket. Además, el gateway puede mandar `{"type": "ping", "id"}` y la integración contesta `{"type": "pong", "id"}`.
- Cierres: los mismos códigos que el protocolo de cliente (§13). 4010 o 4200 → la integración pide volver a emparejar (reauth). 4000–4899 → no reconecta sola. Cualquier otro → reconecta con backoff de 1 s a 60 s.

## Túnel de la API de Home Assistant (fase I2)

Propuesta: mensajes envoltorio con un canal.

```json
{"type": "ha_ws", "payload": { …mensaje de la API WebSocket de HA, tal cual… }}
```

- La integración abre dentro de Home Assistant una conexión a su propia API WebSocket con el token del usuario de sistema "Fogar" y reenvía en los dos sentidos.
- El gateway habla el protocolo de Home Assistant (ids, `subscribe_events`, `call_service`, `config/*_registry/list`…) como si estuviera conectado directamente.
- Pendiente: si se autentica la integración por el gateway (no viaja ningún token de HA, recomendado) o si se permite más de un túnel lógico por conexión.

## Canal Fogar → Home Assistant (fase I4)

Mensajes `{"type": "fogar", …}` para entidades de los clientes de Fogar, `notify` y eventos. Por diseñar.
