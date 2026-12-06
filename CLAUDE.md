# CLAUDE.md

Guía para Claude Code en este repo: la integración `fogar` de Home Assistant (custom component, HACS). Une un Home Assistant con un gateway de Fogar ([fogarhome/fogar-gateway](https://github.com/fogarhome/fogar-gateway)).

## Dónde está cada cosa

- **El contrato con el gateway**: [`docs/protocolo-puente.md`](docs/protocolo-puente.md) dice lo que hace la integración. La fuente de verdad es `docs/client-protocol.md` §17 de fogar-gateway, en la rama `feature/home-assistant`. Si no coinciden, manda §17.
- **El trabajo**: las issues de GitHub de este repo (#2 a #9, una por pieza, con su «Hecho cuando»).
- **Roadmap, fases, decisiones y estado**: en Obsidian, carpeta `Producto Jota/fogar-home-assistant/` (ficha `fogar-home-assistant`, prefijo `FHA`, roadmap `FHA Roadmap`). Lo que ofrece el gateway está resumido en `FHA Lo que ofrece el gateway`. El plan general de la integración con HA vive en el gateway: `JGW Plan 2026-11-23 - Integración con Home Assistant`.
- **El código del gateway**, para consultarlo: `~/fogar-gateway-ha` en el servidor de desarrollo (worktree de `feature/home-assistant`). Los módulos del puente son `api/ha_routes.py`, `services/ha_link.py`, `services/ha/` (`tunnel.py`, `client.py`, `home.py`, `model.py`, `actions.py`, `policy.py`) y `api/ha_home_routes.py` / `api/ha_control_routes.py`.

## Orden de trabajo

Hechas y en `main`: I1 (#2), I2 (#3, #4), I3 (#5), I4 entera (#6, #7, #8 `fogar.announce` y el sensor «Conectado» con los eventos `device_*`) y el zeroconf de #9. Decisión tomada: el túnel conecta con HA por red, a loopback.

Queda de **#9**: marca e iconos, releases, escala de calidad y documentación de usuario. Ya no hay `single_config_entry` (decisión de Sito, 2026-12-03): admite varios gateways, uno por entrada (`unique_id` = `gateway_id`; sin él, no dos entradas con la misma URL), y el descubrimiento **no** corrige la URL si cambia la IP (el anuncio mDNS no está autenticado: redirigiría el token); solo la corrige el flujo manual, donde la escribe el usuario. Todo lo global (la acción `fogar.announce`) busca la entrada de cada aparato, nunca `entries[0]`.

## Comandos

```bash
uv venv --python 3.13 .venv && . .venv/bin/activate
uv pip install -r requirements_test.txt      # pytest-homeassistant-custom-component (trae HA)
pytest                                     # pytest.ini: asyncio_mode = auto
```

El CI (`.github/workflows/ci.yml`) pasa `hassfest`, la validación de HACS y `pytest` con Python 3.13; el job `test` los agrupa y es el check obligatorio de `main`. Pásalos antes de abrir una PR.

Las releases las saca `.github/workflows/release.yml` (release común de `fogarhome/.github`) al mergear en `main`, según los commits convencionales (`feat:`, `fix:`): versión en `manifest.json`, `CHANGELOG.md`, tag y `fogar.zip` con `SHA256SUMS` y attestation. No se cambia la versión a mano.

## Entorno de desarrollo (servidor de Sito)

- **Este repo**: `~/fogar-home-assistant`.
- **Gateway de desarrollo** (con `/ws/ha`, de `feature/home-assistant`):
  - código en `~/fogar-gateway-ha`, base de datos y configuración en `~/.fogar-gateway-ha`;
  - escucha en el **puerto 8024** (`0.0.0.0`), en la sesión de tmux `fogar-ha`, con el log en `~/.fogar-gateway-ha/gateway.log`;
  - voz apagada (`STT_PROVIDER=off`, `TTS_PROVIDER=off`) y sin OpenClaw: `/ready` dice `unavailable`, pero `/ws/ha` no depende de OpenClaw.
- **El gateway de producción** (puerto 8004, servicio `fogar-gateway`) corre `main` y **no tiene `/ws/ha`**: no lo uses para la integración. El del puerto 8014 (`fogar-prueba`) es de otra cosa: no lo toques.

```bash
# Código para dar de alta la integración en el gateway de desarrollo
cd ~/fogar-gateway-ha && FOGAR_GATEWAY_HOME=~/.fogar-gateway-ha .venv/bin/fogar-gw --url http://127.0.0.1:8024 pair --type ha

# Estado del puente y de la copia de la casa
FOGAR_GATEWAY_HOME=~/.fogar-gateway-ha .venv/bin/fogar-gw --url http://127.0.0.1:8024 status

# Reiniciar el gateway de desarrollo tras actualizar la rama
tmux kill-session -t fogar-ha
cd ~/fogar-gateway-ha && git pull && uv sync --extra dev
tmux new-session -d -s fogar-ha "cd ~/fogar-gateway-ha && FOGAR_GATEWAY_HOME=~/.fogar-gateway-ha .venv/bin/uvicorn fogar_gateway.main:app --host 0.0.0.0 --port 8024 --ws-max-size 1048576 2>&1 | tee ~/.fogar-gateway-ha/gateway.log"
```

Desde Home Assistant, la URL del gateway de desarrollo es `http://<IP del servidor de desarrollo>:8024` (LAN) o su nombre de la tailnet. Las direcciones reales no se escriben en este repo: es público.

**Home Assistant de pruebas en el servidor de desarrollo** (desechable, para las pruebas en vivo): configuración en `~/.fogar-ha-prueba` con `custom_components` enlazado a este repo, puerto 8125, sesión de tmux `fogar-ha-prueba` y log en `~/.fogar-ha-prueba/hass.log`. Está emparejado con el gateway de desarrollo. `bash ~/.fogar-ha-prueba/token.sh` da un access token de su dueño desechable (`prueba`) para llamar a su API. Tras cambiar código, reinícialo:

```bash
tmux kill-session -t fogar-ha-prueba
tmux new-session -d -s fogar-ha-prueba "cd ~/fogar-home-assistant && .venv/bin/hass -c ~/.fogar-ha-prueba 2>&1 | tee ~/.fogar-ha-prueba/hass.log"
```

El venv se crea con `uv venv --python 3.13 .venv` (con el Python 3.12 del sistema, pip instala un HA viejo y falla un test). `ruff check .` no está en el CI: pásalo en local.

## Reglas que no se rompen

- **Ningún token sale de donde vive.** El `token` del gateway (`fgr_…`) y los tokens de HA del usuario «Fogar» nunca van al log, a los diagnósticos ni a Obsidian, tampoco como prefijo. Para correlacionar, el `client_id`.
- **El túnel es transparente, salvo la lista blanca.** Los `id` del gateway se reenvían sin tocar; nunca se reenvía `auth*`; por la conexión del túnel no va nada propio; los trozos se cortan por caracteres, nunca por bytes.
- **El contenido de HA no va al log.** Nombres, estados y atributos que pasan por el túnel nunca van por encima de DEBUG, y en DEBUG solo tipo, `id` y longitud.
- **La integración no decide sobre el control.** El catálogo de acciones y la política viven en el gateway. Aquí no se interpreta ni se valida el contenido de las órdenes, pero «Fogar» es administrador en HA, así que `tunnel.py` solo deja pasar los `type` que el gateway usa (`ALLOWED_TYPES`, `subscribe_events` solo con los `event_type` de `ALLOWED_EVENTS`, `call_service` solo con los dominio/servicio de `ALLOWED_SERVICES`, copia del `CATALOG` del gateway). Lo demás se contesta al gateway con un `result` `success: false` y `error.code: not_allowed`. Si el gateway añade una orden o una acción, se amplía la lista aquí. Además, el interruptor corta el túnel entero (#5).
- **Los cierres 4000–4899 no reconectan.** 4010 y 4200 piden reauth. 4011 crea una *repair issue*. 4201 (otro HA ocupa el puente) crea la *repair issue* `bridge_taken` y reintenta cada 5 min (`REPLACED_RETRY_S`); el `ready` la borra. El resto reconecta con espera de 1 s a 60 s.
- **Si algo del gateway no cuadra con §17, no lo arregles aquí con un apaño:** abre una issue en fogar-gateway o avisa a Sito.

## Sincronización con Obsidian

Igual que en fogar-gateway. Al empezar una issue se lee su nota `FHA-<n> …` y se contrasta con `gh issue view <n>`. Al empezar, abrir PR y mergear, se actualizan su `status`, su `synced` y la tabla de `FHA Roadmap`. Las decisiones van a `Decisiones/FHA Decisión - Tema`. Al terminar la sesión, una línea en `Actividad IA` del diario. Si Obsidian o el MCP fallan, no reintentes en bucle: dilo.

Commit y push solo cuando Sito lo pida.

<!-- BEGIN:fogar-skills -->
Shared agent skills and when to use them:
@AGENTS.md
<!-- END:fogar-skills -->
