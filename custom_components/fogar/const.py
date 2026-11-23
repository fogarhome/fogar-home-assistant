"""Constantes de la integración Fogar."""

from __future__ import annotations

DOMAIN = "fogar"

DEFAULT_PORT = 8004

CONF_URL = "url"
CONF_CLIENT_ID = "client_id"
CONF_CLIENT_KEY = "client_key"
CONF_GATEWAY_NAME = "gateway_name"

# Tipo de cliente con el que la integración se empareja en el gateway.
CLIENT_TYPE = "ha"

WELL_KNOWN_PATH = "/.well-known/fogar-gateway"
PAIR_PATH = "/pair"
# Endpoint del puente en el gateway (fase I0 del plan, aún por implementar allí).
BRIDGE_PATH = "/ws/ha"

# Versión de protocolo del gateway 5.0 (obligatoria en el handshake; 4003 si no coincide).
PROTOCOL_VERSION = 5

# Reconexión con backoff creciente (segundos).
BACKOFF_INITIAL = 1.0
BACKOFF_MAX = 60.0

# Códigos de cierre del gateway (ver docs/client-protocol.md del gateway, §13).
CLOSE_INVALID_CREDENTIAL = 4010
CLOSE_CREDENTIAL_REVOKED = 4200
# 4000–4899: no se reconecta solo. 4900–4999: se reconecta con espera.
CLOSE_NO_RETRY_MIN = 4000
CLOSE_NO_RETRY_MAX = 4899

SIGNAL_CONNECTION_CHANGED = f"{DOMAIN}_connection_changed"
