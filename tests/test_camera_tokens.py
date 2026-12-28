"""Access tokens in entity attributes (cameras, media players) never go through the tunnel."""

import json

from homeassistant.core import HomeAssistant
from homeassistant.helpers.json import json_dumps

from custom_components.fogar.tunnel import HaTunnel

CAMERA = {
    "entity_id": "camera.portal",
    "state": "idle",
    "attributes": {
        "access_token": "tok-camara",
        "entity_picture": "/api/camera_proxy/camera.portal?token=tok-camara",
        "friendly_name": "Portal",
    },
}
PLAYER = {
    "entity_id": "media_player.salon",
    "state": "playing",
    "attributes": {
        "entity_picture": "/api/media_player_proxy/media_player.salon?token=tok-player&cache=1",
        "entity_picture_local": "/api/media_player_proxy/media_player.salon?token=tok-player&cache=1",
        "friendly_name": "Salón",
    },
}
PERSON = {
    "entity_id": "person.ana",
    "state": "home",
    "attributes": {"entity_picture": "/api/image/serve/abc/512x512", "friendly_name": "Ana"},
}


async def _forward(hass: HomeAssistant, payload: dict, command: dict) -> str:
    """What the gateway gets for HA's `payload`, answering `command` (as HA writes it: orjson)."""
    sent: list[str] = []

    async def send(text: str) -> None:
        sent.append(text)

    tunnel = HaTunnel(hass, lambda: None, lambda: None)
    tunnel._send = send
    tunnel._expect({**command, "id": payload["id"]})
    await tunnel._forward(json_dumps(payload))
    return "".join(sent)


GET_STATES = {"type": "get_states"}
SUBSCRIBE = {"type": "subscribe_events", "event_type": "state_changed"}


async def test_get_states_without_tokens(hass: HomeAssistant) -> None:
    out = await _forward(hass, {"id": 3, "type": "result", "success": True, "result": [CAMERA, PERSON, PLAYER]}, GET_STATES)
    assert "tok-camara" not in out and "tok-player" not in out
    states = json.loads(out)["payload"]["result"]
    assert states[0]["attributes"] == {"friendly_name": "Portal"}
    assert states[1] == PERSON


async def test_state_changed_without_tokens(hass: HomeAssistant) -> None:
    event = {
        "id": 4,
        "type": "event",
        "event": {
            "event_type": "state_changed",
            "data": {"entity_id": "camera.portal", "old_state": CAMERA, "new_state": CAMERA},
        },
    }
    out = await _forward(hass, event, SUBSCRIBE)
    assert "tok-camara" not in out
    assert json.loads(out)["payload"]["event"]["data"]["new_state"]["attributes"] == {
        "friendly_name": "Portal"
    }
