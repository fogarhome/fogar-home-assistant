# CLAUDE.md

Guide for Claude Code in this repo: the `fogar` Home Assistant integration (custom component, HACS). It connects a Home Assistant to a Fogar gateway ([fogarhome/fogar-gateway](https://github.com/fogarhome/fogar-gateway)).

## Where everything is

- **The contract with the gateway**: [`docs/bridge-protocol.md`](docs/bridge-protocol.md) says what the integration does. The source of truth is `docs/client-protocol.md` §17 in fogar-gateway, on the `feature/home-assistant` branch. If they disagree, §17 wins.
- **The work**: this repo's GitHub issues (#2 to #9, one per piece, each with its "Done when").
- **Roadmap, phases, decisions and status**: in Obsidian, folder `Producto Jota/fogar-home-assistant/` (note `fogar-home-assistant`, prefix `FHA`, roadmap `FHA Roadmap`). What the gateway offers is summarised in `FHA Lo que ofrece el gateway`. The overall plan for the HA integration lives on the gateway side: `JGW Plan 2026-11-23 - Integración con Home Assistant`. (Obsidian note and folder names are kept verbatim.)
- **The gateway code**, for reference: `~/fogar-gateway-ha` on the development server (a worktree of `feature/home-assistant`). The bridge modules are `api/ha_routes.py`, `services/ha_link.py`, `services/ha/` (`tunnel.py`, `client.py`, `home.py`, `model.py`, `actions.py`, `policy.py`) and `api/ha_home_routes.py` / `api/ha_control_routes.py`.

## Work order

Done and on `main`: I1 (#2), I2 (#3, #4), I3 (#5), all of I4 (#6, #7, #8 `fogar.announce` and the "Connected" sensor with the `device_*` events) and the zeroconf part of #9. Decision taken: the tunnel connects to HA over the network, to loopback.

Left from **#9**: branding and icons, releases, quality scale and user documentation. There is no `single_config_entry` any more (Sito's decision, 2026-12-03): several gateways are supported, one per entry (`unique_id` = `gateway_id`; without it, never two entries with the same URL), and discovery does **not** update the URL if the IP changes (the mDNS announcement is not authenticated: it would redirect the token); only the manual flow updates it, where the user types it. Everything global (the `fogar.announce` action) looks up each device's entry, never `entries[0]`.

## Commands

```bash
uv venv --python 3.13 .venv && . .venv/bin/activate
uv pip install -r requirements_test.txt      # pytest-homeassistant-custom-component (pulls in HA)
pytest                                     # pytest.ini: asyncio_mode = auto
```

CI (`.github/workflows/ci.yml`) runs `hassfest`, the HACS validation and `pytest` on Python 3.13; the `test` job groups them and is the required check on `main`. Run them before opening a PR.

Releases are cut by `.github/workflows/release.yml` (the shared `fogarhome/.github` release) on merge to `main`, based on conventional commits (`feat:`, `fix:`): version in `manifest.json`, `CHANGELOG.md`, tag and `fogar.zip` with `SHA256SUMS` and an attestation. The version is never changed by hand.

## Development environment (Sito's server)

- **This repo**: `~/fogar-home-assistant`.
- **Development gateway** (with `/ws/ha`, from `feature/home-assistant`):
  - code in `~/fogar-gateway-ha`, database and configuration in `~/.fogar-gateway-ha`;
  - listens on **port 8024** (`0.0.0.0`), in the tmux session `fogar-ha`, logging to `~/.fogar-gateway-ha/gateway.log`;
  - voice off (`STT_PROVIDER=off`, `TTS_PROVIDER=off`) and no OpenClaw: `/ready` says `unavailable`, but `/ws/ha` does not depend on OpenClaw.
- **The production gateway** (port 8004, service `fogar-gateway`) runs `main` and **has no `/ws/ha`**: do not use it for the integration. The one on port 8014 (`fogar-prueba`) is for something else: do not touch it.

```bash
# Pairing code to set up the integration on the development gateway
cd ~/fogar-gateway-ha && FOGAR_GATEWAY_HOME=~/.fogar-gateway-ha .venv/bin/fogar-gw --url http://127.0.0.1:8024 pair --type ha

# Bridge state and the gateway's copy of the home
FOGAR_GATEWAY_HOME=~/.fogar-gateway-ha .venv/bin/fogar-gw --url http://127.0.0.1:8024 status

# Restart the development gateway after updating the branch
tmux kill-session -t fogar-ha
cd ~/fogar-gateway-ha && git pull && uv sync --extra dev
tmux new-session -d -s fogar-ha "cd ~/fogar-gateway-ha && FOGAR_GATEWAY_HOME=~/.fogar-gateway-ha .venv/bin/uvicorn fogar_gateway.main:app --host 0.0.0.0 --port 8024 --ws-max-size 1048576 2>&1 | tee ~/.fogar-gateway-ha/gateway.log"
```

From Home Assistant, the development gateway URL is `http://<development server IP>:8024` (LAN) or its tailnet name. Real addresses are never written in this repo: it is public.

**Test Home Assistant on the development server** (disposable, for live tests): configuration in `~/.fogar-ha-prueba` with `custom_components` linked to this repo, port 8125, tmux session `fogar-ha-prueba` and log in `~/.fogar-ha-prueba/hass.log`. It is paired with the development gateway. `bash ~/.fogar-ha-prueba/token.sh` gives an access token for its disposable owner (`prueba`) to call its API. After changing code, restart it:

```bash
tmux kill-session -t fogar-ha-prueba
tmux new-session -d -s fogar-ha-prueba "cd ~/fogar-home-assistant && .venv/bin/hass -c ~/.fogar-ha-prueba 2>&1 | tee ~/.fogar-ha-prueba/hass.log"
```

Create the venv with `uv venv --python 3.13 .venv` (with the system Python 3.12, pip installs an old HA and a test fails). `ruff check .` is not in CI: run it locally.

## Rules that are never broken

- **No token leaves where it lives.** The gateway `token` (`fgr_…`) and the HA tokens of the "Fogar" user never go to the log, to diagnostics or to Obsidian, not even as a prefix. To correlate, use the `client_id`.
- **The tunnel is transparent, except for the allowlist.** Gateway `id`s are forwarded untouched (whole numbers that only go up, as HA requires); `auth*` is never forwarded; nothing of our own goes over the tunnel connection; parts are split by characters, never by bytes. From HA, only answers to the gateway's commands and events of its subscriptions go out, each by its rule in `RESULT_RULES` / `EVENT_RULES` (a type without a rule does not leave). What a rule does not change leaves with HA's own text, not written again (and not even parsed when its rule needs nothing from it).
- **HA content stays out of the log.** Names, states and attributes that go through the tunnel never go above DEBUG, and at DEBUG only type, `id` and length.
- **The integration does not decide on control, but sets a floor.** The action catalogue and the policy live in the gateway. "Fogar" is an administrator in HA, so `tunnel.py` only lets through the `type`s the gateway uses (`ALLOWED_TYPES`, `subscribe_events` only with the `event_type`s in `ALLOWED_EVENTS`, `call_service` only with the domain/service pairs and parameters in `SERVICE_PARAMS`, a copy of the gateway's `CATALOG`), and a `call_service` only on one entity exposed to Assist, rebuilt with only those keys (Sito's decision, 2026-12-28). Anything else is answered to the gateway with a `result` with `success: false` and `error.code: not_allowed`. If the gateway adds a command or an action, extend the list here. On top of that, the switch cuts the whole tunnel (#5).
- **Closes 4000–4899 do not reconnect.** 4010 and 4200 ask for reauth. 4011 creates a *repair issue*. 4201 (another HA holds the bridge) creates the `bridge_taken` *repair issue* and retries every 5 min (`REPLACED_RETRY_S`); `ready` clears it. Everything else reconnects with a 1 s to 60 s backoff.
- **If something from the gateway does not match §17, do not patch around it here:** open an issue in fogar-gateway or tell Sito.

## Obsidian sync

Same as in fogar-gateway. When starting an issue, read its `FHA-<n> …` note and check it against `gh issue view <n>`. When starting, opening a PR and merging, update its `status`, its `synced` and the `FHA Roadmap` table. Decisions go to `Decisiones/FHA Decisión - Tema`. At the end of the session, add one line under `Actividad IA` in the daily note. If Obsidian or the MCP fails, do not retry in a loop: say so.

Commit and push only when Sito asks.

<!-- BEGIN:fogar-skills -->
Shared agent skills and when to use them:
@AGENTS.md
<!-- END:fogar-skills -->
