"""Constants for the Fogar integration."""

from __future__ import annotations

DOMAIN = "fogar"

DEFAULT_PORT = 8004

CONF_URL = "url"
CONF_CLIENT_ID = "client_id"
# 5.0: the device credential is called `token` (formerly `client_key`).
CONF_TOKEN = "token"
CONF_SCOPES = "scopes"
# Key used by entries created before 5.0; only the migration uses it.
LEGACY_CONF_CLIENT_KEY = "client_key"
CONF_GATEWAY_NAME = "gateway_name"
# Entry option: the switch that cuts the tunnel (issue #5). Open by default.
CONF_TUNNEL_ENABLED = "tunnel_enabled"
# Id of the "Fogar" HA system user. Only the id: HA auth stores the tokens.
CONF_HA_USER_ID = "ha_user_id"

# Client type the integration pairs with on the gateway.
CLIENT_TYPE = "ha"

# Scopes requested when pairing (5.0). A household device gets at most these; the gateway
# grants what was requested ∩ what the administrator approved when opening the code.
# `conversations:*` and `home:read` are used by the Fogar → HA channel (I4).
# `homeassistant:bridge` is the `/ws/ha` permission: without it the gateway closes with 4011.
# `home:control` is not requested: the integration only carries traffic; the gateway decides on control.
SCOPE_BRIDGE = "homeassistant:bridge"
# `home:announce` (gateway 5.2, §18): speak through a household device with `POST /home/devices/{id}/say`.
# Optional: without it everything works except the `fogar.announce` action.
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
# Bridge endpoint on the gateway (§17 of client-protocol.md).
BRIDGE_PATH = "/ws/ha"

# Gateway 5.0 protocol version (required in the handshake; 4003 if it does not match).
PROTOCOL_VERSION = 5

# Reconnection with increasing backoff (seconds).
BACKOFF_INITIAL = 1.0
BACKOFF_MAX = 60.0

# Gateway close codes (see the gateway's docs/client-protocol.md, §13).
CLOSE_INVALID_CREDENTIAL = 4010
CLOSE_CREDENTIAL_REVOKED = 4200
CLOSE_PROTOCOL_UNSUPPORTED = 4003
CLOSE_MISSING_SCOPE = 4011
# Another connection holds the bridge (only one is allowed): it replaced or rejected us.
CLOSE_REPLACED = 4201
# After a 4201, retry slowly without fighting the other one (seconds).
REPLACED_RETRY_S = 300.0
# 4000–4899: no automatic reconnect. 4900–4999: reconnect with backoff.
CLOSE_NO_RETRY_MIN = 4000
CLOSE_NO_RETRY_MAX = 4899

SIGNAL_CONNECTION_CHANGED = f"{DOMAIN}_connection_changed"
