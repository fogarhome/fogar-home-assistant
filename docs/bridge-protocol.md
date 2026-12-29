# Home Assistant ↔ gateway bridge protocol

> **The gateway is the source of truth:** [`docs/client-protocol.md` §17](https://github.com/fogarhome/fogar-gateway/blob/feature/home-assistant/docs/client-protocol.md#17-puente-de-home-assistant-wsha) in fogar-gateway, on the `feature/home-assistant` branch. This document only says **what the integration has to do**. If they disagree, §17 wins. If something live does not match §17, fix it there or open an issue in fogar-gateway.

## Where everything lives in the gateway (2026-12-02)

| Gateway phase | What it provides | Where |
|---|---|---|
| I0 ([#457](https://github.com/fogarhome/fogar-gateway/issues/457)) | `/ws/ha`, `homeassistant:bridge` scope, one connection per gateway (4201) | `feature/home-assistant` |
| I2 ([#462](https://github.com/fogarhome/fogar-gateway/issues/462)) | `ha_ws` tunnel, live copy of the home, `/home/ha`, "Home" view | `feature/home-assistant` |
| I3 ([#464](https://github.com/fogarhome/fogar-gateway/issues/464)) | Control (`call_service` through the tunnel), `ha_ws_closed` with `reason: "disabled"` | `feature/home-assistant` |

**None of this is released yet.** The production gateway (`main`, 5.1.x) has no `/ws/ha`. For development, use a gateway built from `feature/home-assistant` (see `CLAUDE.md`, "Development environment").

## Principles

- **The integration always opens the connection**, to the gateway URL, whether the gateway is at home or on a server.
- **One connection per gateway.** If another connection from the same device connects, the previous one gets 4201; if a live bridge from another `ha` device already exists, the newcomer gets 4201 (the gateway never kicks out the live one).
- **The tunnel does not reimplement the HA API:** the gateway speaks HA's native WebSocket protocol through the integration, as if it were connected directly.
- **No HA token leaves HA:** not to the gateway, not to the logs, not to diagnostics.
- **The integration decides little about control.** Which actions exist, who may run them and what needs confirmation is decided by the gateway (closed catalogue and policy, I3). The integration forwards, cuts, and sets a floor of its own: a command acts on one entity exposed to Assist, with only its action's parameters (Sito's decision, 2026-12-28).

## 1. Setup (HTTP)

1. `GET <url>/.well-known/fogar-gateway` → `{"service": "fogar-gateway", "version", "instance_id"}`.
2. `POST <url>/pair` with `{"code", "name", "client_type": "ha", "output_mode": ["status"], "scopes": [...]}` → `201 {"client_id", "name", "token", "scopes", "gateway": {"name", "version"}}`.
   - Request `conversations:read`, `conversations:write`, `home:read` and **`homeassistant:bridge`** (issue #2). The gateway grants what was requested ∩ what the administrator approved when opening the code; `fogar-gw pair --type ha` proposes those four.
   - If `scopes` does not include `homeassistant:bridge`, do not create the entry: the bridge would close with 4011. Tell the user to open the code with `fogar-gw pair --type ha`.
   - **Do not request `home:control`.** It is for whoever acts on the home through the gateway; the integration only carries traffic.
3. The entry (version 2) stores the URL, the `token` and the granted `scopes`. If the response has `client_key` and no `token`, the gateway is older than 5.0 (`gateway_too_old`).

## 2. `/ws/ha` connection

First message, JSON text:

```json
{"protocol": 5, "token": "fgr_…", "ha_version": "2026.11.2", "integration_version": "0.3.0"}
```

Reply: `{"type": "ready", "gateway": "…", "version": "…", "protocol": 5}`.

- Keepalive is the WebSocket library's ping/pong. **There is no application-level `ping` and no idle timeout.**
- The gateway ignores what it does not understand, without closing.

### Close codes: what the integration does

| Code | Meaning | What the integration does |
|---|---|---|
| 4000–4003 | Malformed handshake or a different `protocol` | Does not reconnect. Logs an error (4003: the gateway does not speak protocol 5) |
| 4010 | Invalid credential or inactive device | Reauth (pair again) |
| 4011 | Missing `homeassistant:bridge` | Does not reconnect. *Repair issue* explaining the fix: `fogar-gw clients edit <ref> --set 'scopes:=["conversations:write","home:read","homeassistant:bridge"]'` or pair again with `--type ha` |
| 4200 | Credential revoked (removed, disabled or key rotated) | Reauth |
| 4201 | Replaced by another connection from the same device, or rejected because a live bridge from another `ha` device already exists | *Repair issue* `bridge_taken` (remove the other one or pair again with `--type ha`) and **retries every 5 min** (`REPLACED_RETRY_S`) so it gets in on its own once the other one is gone. `ready` clears the issue |
| 4900 | The handshake did not arrive in time | Reconnects with backoff |
| 1011, 1012 and anything else | Internal error or gateway restart | Reconnects with backoff from 1 s to 60 s |

After 4011 or 4200 there is no reconnection and no tunnel; after 4201 there is no tunnel until the next `ready`.

## 3. HA API tunnel (I2, issues #3 and #4)

After `ready`, the integration opens a connection to **its own** HA's WebSocket API, dedicated to the tunnel, as the "Fogar" system user (an administrator: `homeassistant/expose_entity/list` requires it). It authenticates inside HA and, on `auth_ok`, tells the gateway.

| Direction | Message | What the integration does |
|---|---|---|
| integration → gateway | `{"type": "ha_ws_opened", "ha_version": "…"}` | Sent after `auth_ok`. Each one resets the tunnel on the gateway (it resyncs) |
| integration → gateway | `{"type": "ha_ws_closed", "reason": "auth_invalid" \| "disabled" \| "unavailable"}` | Sent when the internal connection drops (`unavailable`), HA rejects the user (`auth_invalid`) or the switch cuts it (`disabled`, issue #5) |
| gateway → integration | `{"type": "ha_ws", "payload": {…}}` | Sends `payload` to HA as is, `id` untouched, **only if its `type` is allowlisted** (see below). Never arrives split |
| integration → gateway | `{"type": "ha_ws", "payload": {"id": n, "type": "result", "success": false, "error": {"code": "not_allowed", "message": "…"}}}` | Reply to a disallowed command: it never reaches HA; if it carries an integer `id`, the reply uses it |
| integration → gateway | `{"type": "ha_ws", "payload": {…}}` | Each answer to a command of the gateway and each event of its subscriptions, as HA wrote it (access tokens in states removed). Anything else from HA is not forwarded |
| integration → gateway | `{"type": "ha_ws_part", "data": "…", "last": false}` | If the serialised `ha_ws` exceeds 1 MiB: it is split by **Unicode characters** (never by bytes) into parts of at most **200,000** characters, the last one with `last: true`, with no other message interleaved between the parts |

**How it connects to HA.** Over the network, to `ws(s)://127.0.0.1:<port>/api/websocket`, with the port and SSL setting from `hass.config.api`; with SSL the certificate is not verified (it is loopback). This forwards exactly the messages the gateway sees and does not touch HA internals. Known limit: if `http.server_host` does not listen on loopback, or a client certificate is required, the tunnel stays `unavailable`.

**The "Fogar" user.** Only its id is stored in the entry, never a token. If it was deleted, disabled or is no longer an administrator, the integration recreates or repairs it on its own. It is deleted when the integration is removed.

**Rules**

- **Never forward** `auth_required`, `auth` or `auth_ok`.
- **Nothing of our own goes over the tunnel connection:** no `ping`, no subscriptions, no `supported_features`. No `coalesce_messages`: the gateway expects one HA message per `payload`. If the integration needs the API for something else, it opens another connection.
- **Allowlist (gateway → HA):** `unsubscribe_events`, `get_states`, `config/{floor,area,device,entity,label}_registry/list`, `config/entity_registry/get_entries` (read-only, the entity aliases), `homeassistant/expose_entity/list`; `subscribe_events` only with `event_type` `state_changed` or `{floor,area,device,entity,label}_registry_updated`; `call_service` only with the domain/service pairs from the gateway's action catalogue (`SERVICE_PARAMS` in `tunnel.py`), with `target` exactly `{"entity_id": <one entity of that domain, exposed to Assist>}` and in `service_data` only that action's parameters (never `code`, `variables` or any `*_id`). The integration rebuilds the command from those keys before sending it to HA. Anything else gets `not_allowed`. Only the `type` is logged, at WARNING. Ranges and values are still the gateway's job.
- **The `id`s belong to the gateway** and start at 1 after each `ha_ws_opened`.
- **Drops:** after `ha_ws_closed`, retry with backoff from 1 s to 60 s and, when back, send another `ha_ws_opened`. If the bridge to the gateway drops, the internal connection is closed and reopened when the bridge comes back.
- **Hygiene:** tunnel content never goes to the log above DEBUG, and at DEBUG only the type, `id` and length. Diagnostics say whether the tunnel is open and how many messages went through, never what they were.

**What the gateway sends through the tunnel.** On open: `subscribe_events` (`state_changed` and the five `*_registry_updated`), `config/{floor,area,device,entity,label}_registry/list`, `get_states` and `homeassistant/expose_entity/list`. Then, every 30 s, `homeassistant/expose_entity/list` again. Since I3, `call_service` on one entity at a time, only with actions from its catalogue and never with a `code`. Each command waits 10 s for its `result`.

## 4. "Cut from HA" switch (I3, issue #5)

- Off: the tunnel's internal connection is closed, `{"type": "ha_ws_closed", "reason": "disabled"}` is sent, and it is not reopened until the switch is turned on. The `/ws/ha` bridge stays connected.
- On the gateway, the copy becomes `disabled` and reads and commands answer `503 ha_unavailable`. The panel says it was cut from Home Assistant.
- If the bridge reconnects while the switch is off, `ha_ws_closed` `disabled` must be sent again (without it, the gateway goes to `disconnected`).
- The gateway never reopens the tunnel on its own: it comes back with the next `ha_ws_opened`.
- The cut covers the whole tunnel (reads and control). There is no control-only cut.

## 5. Fogar inside HA (I4, issues #6 to #8)

These use the gateway 5.0 endpoints, not `/ws/ha`:

- **Fogar devices** → `GET /home/devices` (`home:read`). One HA device per Fogar device, with an "Active" sensor (`is_active`, diagnostic) and, with a 5.2 gateway, a "Connected" sensor (`connected`, `connected_since`) kept up to date with the `device_*` events from `/events` (§18). The list is re-read at startup, on `resync`, when a turn names an unknown device and every 15 minutes; devices that disappear become "unavailable", they are not deleted.
- **Events and notifications** → `GET /events` (SSE, `conversations:read`), reconnecting with `Last-Event-ID` and backoff from 1 s to 60 s. Only `fogar_turn_start` (`conversation`, `turn_id`, `origin`, `device_id`) and `fogar_turn_end` (`conversation`, `turn_id`, `reason`, `message_id`) are passed to the HA bus. A notification is a `turn_start` with `origin: "push"`. **No event carries user or assistant text.**
- **Assist conversation agent** → `POST /v1/chat/completions` (`conversations:write`) with `stream: true` and **without `X-Fogar-Conversation`**, so the gateway uses the `ha` device's daily conversation. Only the last sentence is sent; the gateway provides continuity. The SSE chunks (`choices[0].delta.content`, up to `data: [DONE]`) are passed to Assist as they arrive (`_attr_supports_streaming`). Stable error codes are turned into short Assist messages, whether they come as JSON before the stream (401, 403, 400, 404…) or as `error.message` inside the stream; an error or a cut midway leaves no half answer in the history: Assist shows the error. A gateway that answers plain JSON (no `stream`) is accepted as a whole answer. Network limits: 300 s without receiving anything (reset by every chunk) and 900 s in total. Neither the sentence nor the answer goes to the log.
- **`notify` through Fogar devices** → does not exist in the gateway yet (issue #8).
