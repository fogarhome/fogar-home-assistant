"""Constantes de la integración Fogar."""

from __future__ import annotations

DOMAIN = "fogar"

DEFAULT_PORT = 8004

CONF_URL = "url"
CONF_CLIENT_ID = "client_id"
# 5.0: la credencial del aparato se llama `token` (antes `client_key`).
CONF_TOKEN = "token"
CONF_SCOPES = "scopes"
# Clave de las entradas creadas antes de la 5.0; solo la usa la migración.
LEGACY_CONF_CLIENT_KEY = "client_key"
CONF_GATEWAY_NAME = "gateway_name"
# Opción de la entrada: el interruptor que corta el túnel (issue #5). Por defecto, abierto.
CONF_TUNNEL_ENABLED = "tunnel_enabled"
# Id del usuario de sistema «Fogar» de HA. Solo el id: los tokens los guarda el auth de HA.
CONF_HA_USER_ID = "ha_user_id"

# Tipo de cliente con el que la integración se empareja en el gateway.
CLIENT_TYPE = "ha"

# Scopes que pide al emparejarse (5.0). Un aparato del hogar llega como mucho a estos;
# el gateway concede lo pedido ∩ lo que aprobó el administrador al abrir el código.
# `conversations:*` y `home:read` los usa el canal Fogar → HA (I4). `homeassistant:bridge`
# es el permiso de `/ws/ha`: sin él el gateway cierra con 4011. No se pide `home:control`:
# la integración solo transporta, quien decide el control es el gateway.
SCOPE_BRIDGE = "homeassistant:bridge"
# `home:announce` (gateway 5.2, §18): hablar por un aparato del hogar con `POST /home/devices/{id}/say`.
# Es opcional: sin él todo funciona menos la acción `fogar.announce`.
SCOPE_ANNOUNCE = "home:announce"
REQUESTED_SCOPES = (
    "conversations:read",
    "conversations:write",
    "home:read",
    SCOPE_BRIDGE,
    SCOPE_ANNOUNCE,
)

WELL_KNOWN_PATH = "/.well-known/fogar-gateway"
PAIR_PATH = "/pair"
# Endpoint del puente en el gateway (§17 de client-protocol.md).
BRIDGE_PATH = "/ws/ha"

# Versión de protocolo del gateway 5.0 (obligatoria en el handshake; 4003 si no coincide).
PROTOCOL_VERSION = 5

# Reconexión con backoff creciente (segundos).
BACKOFF_INITIAL = 1.0
BACKOFF_MAX = 60.0

# Códigos de cierre del gateway (ver docs/client-protocol.md del gateway, §13).
CLOSE_INVALID_CREDENTIAL = 4010
CLOSE_CREDENTIAL_REVOKED = 4200
CLOSE_PROTOCOL_UNSUPPORTED = 4003
CLOSE_MISSING_SCOPE = 4011
# Otra conexión ocupa el puente (solo admite una): nos sustituyó o nos rechazó.
CLOSE_REPLACED = 4201
# Tras un 4201 se reintenta despacio, sin pelearse con la otra (segundos).
REPLACED_RETRY_S = 300.0
# 4000–4899: no se reconecta solo. 4900–4999: se reconecta con espera.
CLOSE_NO_RETRY_MIN = 4000
CLOSE_NO_RETRY_MAX = 4899

SIGNAL_CONNECTION_CHANGED = f"{DOMAIN}_connection_changed"
