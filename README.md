# Fogar for Home Assistant

A Home Assistant integration that connects your home to a [Fogar gateway](https://github.com/fogarhome/fogar-gateway), whether the gateway runs at home or on a server.

> [!WARNING]
> **Experimental.** The integration is under active development (0.x releases): phases I1 to I4 are done and I5 is in progress (see [Status](#status)). Expect changes between releases.

## What it does

- **Setup and pairing** with the same 6-digit code as any other Fogar device, by typing the gateway address or through **automatic discovery** on your local network.
- **Bridge to the gateway**: a persistent connection that Home Assistant opens towards the gateway, with automatic reconnection.
- **Home Assistant API tunnel**: the gateway sees your home (areas, devices, entities, states) and can run a closed set of actions, through the bridge. What the gateway is allowed to do is decided on the gateway; the integration only lets through the commands the gateway uses (see [Security](#security)).
- **A switch to cut it off**: *Fogar access to the home* closes the whole tunnel (reads and control) while the bridge stays up.
- **Fogar devices as Home Assistant devices**, each with an *Active* sensor and, with gateway 5.2 or later, a *Connected* sensor.
- **Events** on the Home Assistant bus for automations (identifiers only, never conversation text).
- **Assist conversation agent**: use Fogar as the agent of an Assist pipeline, with streamed answers.
- **The `fogar.announce` action**: say a text through a Fogar device (speaker, TV…).
- **Repair issues and diagnostics** (the gateway token is redacted).

## Requirements

- Home Assistant **2026.11.0** or later (any installation type: OS or Container).
- fogar-gateway **5.2.0** or later, already installed and running: see [its README](https://github.com/fogarhome/fogar-gateway#instalación). The gateway needs an [OpenClaw](https://docs.openclaw.ai/install) instance; its installer checks for one and stops without it. With a 5.1.x gateway, setup warns that the pairing code does not grant the bridge permission.
- Home Assistant must be able to reach the gateway (same LAN, or over Tailscale). The gateway does **not** need to reach Home Assistant, and you do not need to open any port at home.

## Installation (HACS, custom repository)

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=fogarhome&repository=fogar-home-assistant&category=integration)

1. In HACS → menu → *Custom repositories*, add `https://github.com/fogarhome/fogar-home-assistant` with category *Integration*.
2. Install **Fogar** and restart Home Assistant. HACS installs the `fogar.zip` from the GitHub release.

## Manual installation (without HACS)

1. Download `fogar.zip` from the [latest release](https://github.com/fogarhome/fogar-home-assistant/releases/latest).
2. Unzip it into `<config>/custom_components/fogar/` (create the folder). The files are at the root of the archive, so `manifest.json` must end up at `<config>/custom_components/fogar/manifest.json`.
3. Restart Home Assistant.

To verify a release by hand:

```bash
gh release download v<version> -R fogarhome/fogar-home-assistant
sha256sum -c SHA256SUMS
gh attestation verify fogar.zip -R fogarhome/fogar-home-assistant --signer-repo fogarhome/.github
```

## Pairing

1. If the gateway is on your network, it shows up under *Settings → Devices & services → Discovered*: select *Configure* and go to step 3. A gateway running in Docker only announces itself with `MDNS_ANNOUNCE=on` and host networking; otherwise use step 2.
2. Otherwise, go to *Add integration → Fogar* and type the gateway address: `host`, `host:port` or `https://…`. Without a scheme, the integration tries `https://` first and then `http://`, on port 8004 by default. If the `https://` address answers with a certificate that is not valid, pairing stops there instead of trying `http://`: check the address, or type `http://` yourself if the gateway really has no encryption. Over `http://` to another machine, the pairing step says so before asking for the code, and Home Assistant keeps a repair issue open while the address stays `http://`.
3. On the gateway, open a pairing code with `fogar-gw pair --type ha` (or from the web panel) and type it in Home Assistant.

`fogar-gw pair --type ha` proposes the permissions the integration needs: `conversations:read`, `conversations:write`, `home:read`, `homeassistant:bridge` and `home:announce`. `home:announce` is optional: without it, everything works except `fogar.announce`. It never asks for `home:control`: it only carries traffic, and control is decided by the gateway.

If the gateway later rejects the credential, Home Assistant asks you to pair again (reauthentication) with the same address.

## Connecting over Tailscale

If the gateway is not on the same network as Home Assistant (it runs on a server, or at home but is only reachable over your tailnet), connect over Tailscale:

1. Add Home Assistant to your tailnet: on HA OS, with the official Tailscale add-on; on HA Container, with Tailscale installed on the host.
2. On the gateway, enable HTTPS on the tailnet with `fogar-gw access setup`. After that, the tailnet `http://` address stops answering: you have to use `https://`.
3. In *Add integration → Fogar*, type `<machine>.<tailnet>.ts.net` (no scheme: the integration tries `https://` first, on port 8004).

There is **no automatic discovery over the tailnet**: the gateway announces itself with multicast (mDNS), which Tailscale does not carry. You type the address once. Home Assistant always opens the connection towards the gateway; the gateway never needs to reach your Home Assistant.

## Several gateways

You can add more than one gateway: each one is a separate entry with its own devices, its own switch and its own "Fogar" user. The same gateway cannot be added twice: it is recognised by its `gateway_id` (gateway 5.2 and later).

Only one Home Assistant can hold a gateway's bridge at a time. If another one is connected, Home Assistant shows a repair issue and retries every 5 minutes, getting in on its own once the other one is gone.

If the gateway's IP address changes, Home Assistant does **not** update it by itself: the mDNS announcement is not authenticated, and if it could change the stored address, anyone on your network could walk off with the integration's credential. To change it, add the integration again, type the new address and a new pairing code: the gateway is recognised by its `gateway_id` and the existing entry's address is updated. The code is asked for so that the stored credential never goes to whatever answers at the new address. With a gateway older than 5.2, delete the entry and add it again. Better still, give the gateway a fixed IP address.

`fogar.announce` sends each device's announcement through the gateway it belongs to.

## Using it

### Speak through a device

```yaml
action: fogar.announce
data:
  device_id: <Fogar device>
  message: The washing machine has finished
```

It needs the `home:announce` permission (proposed by `fogar-gw pair --type ha`). Only household devices can announce (not personal ones), and the device has to be connected, able to play audio and have notifications turned on. The gateway must have a text-to-speech (TTS) provider configured (`fogar-gw onboard`); without one, the action fails with "The gateway's voice (TTS) is off or unavailable". Messages are limited to 1000 characters.

### Events

The integration fires these events on the Home Assistant bus, with identifiers only (never user or assistant text):

| Event | Data |
|---|---|
| `fogar_turn_start` | `conversation`, `turn_id`, `origin`, `device_id` (a notification is a turn with `origin: push`) |
| `fogar_turn_end` | `conversation`, `turn_id`, `reason`, `message_id` |
| `fogar_device_connected`, `fogar_device_disconnected` | `device_id` (gateway 5.2 and later) |

### Assist

Select **Fogar** as the conversation agent of an Assist pipeline. Each sentence goes to the gateway, in the daily conversation of the Home Assistant device; the gateway keeps the history. The answer comes from the gateway's OpenClaw agent, so OpenClaw needs a model configured.

## Security

- **Outbound only.** Home Assistant opens the connection to the gateway. Nothing needs to be exposed at home.
- **Tokens stay where they live.** The gateway token is never logged and is redacted from diagnostics. The integration creates a "Fogar" system user in Home Assistant for the tunnel; only its id is stored, never a token. The user is deleted when you remove the integration.
- **An allowlist in front of Home Assistant.** The "Fogar" user is an administrator (Home Assistant requires it to list exposed entities), so the tunnel only lets through the command types the gateway uses: reading registries and states, subscribing to state and registry changes, and calling the services in the gateway's action catalogue. Anything else is rejected without reaching Home Assistant. Which actions may run, by whom, and what needs confirmation is decided by the gateway.
- **You can cut it off.** Turning off *Fogar access to the home* closes the whole tunnel; the setting survives restarts, and the tunnel does not open even briefly after a restart while it is off.
- **Home content stays out of the logs.** Names, states and attributes that go through the tunnel are never logged above DEBUG, and at DEBUG only the message type, id and length.
- **Discovery cannot redirect the credential.** A discovered gateway is only offered if it answers with the announced `gateway_id`, and discovery never changes the address of an existing entry.

## Known limitations

- The tunnel connects to Home Assistant's own API on `127.0.0.1`. If `http.server_host` does not listen on loopback, or a client certificate is required, the tunnel stays unavailable.
- Fogar devices that disappear from the gateway become unavailable; they are not removed from Home Assistant.
- Notifications through Fogar devices as a `notify` platform are not available yet (the gateway does not provide them).

## Status

| Phase | What | Integration | Gateway |
|---|---|---|---|
| I1 | Setup, pairing, outbound connection with reconnection, connection sensor and diagnostics | Done (#2) | I0 done |
| I2 | "Fogar" system user and tunnel of the Home Assistant WebSocket API | Done (#3, #4) | Done |
| I3 | Control from the gateway and a switch to cut the tunnel | Done (#5): *Fogar access to the home* switch | Done (the action catalogue, policy and logging live in the gateway) |
| I4 | Fogar devices as HA devices (with a *Connected* sensor), `fogar_*` events, Assist conversation agent and the `fogar.announce` action | Done (#6, #7, #8) | Done (5.2: `say`, `connected`, `device_*`) |
| I5 | Automatic discovery (zeroconf) and HACS publication | Zeroconf, branding and releases done; quality scale and user docs pending (#9) | Done (5.2: mDNS announcement) |

The bridge protocol is described in [`docs/bridge-protocol.md`](docs/bridge-protocol.md).

## Development

```bash
uv venv --python 3.13 .venv && . .venv/bin/activate
uv pip install -r requirements_test.txt
pytest
```

CI runs `hassfest`, the HACS validation and `pytest` on Python 3.13.

## License

MIT
