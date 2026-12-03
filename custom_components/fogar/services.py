"""Acciones de Fogar en Home Assistant (issue #8)."""

from __future__ import annotations

import logging

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN
from .home import MAX_ANNOUNCE_LENGTH, AnnounceError

_LOGGER = logging.getLogger(__name__)

SERVICE_ANNOUNCE = "announce"
ATTR_DEVICE_ID = "device_id"
ATTR_MESSAGE = "message"

ANNOUNCE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_DEVICE_ID): vol.All(cv.ensure_list, [cv.string], vol.Length(min=1)),
        vol.Required(ATTR_MESSAGE): vol.All(cv.string, str.strip, vol.Length(min=1, max=MAX_ANNOUNCE_LENGTH)),
    }
)

# Código del gateway (§18) → clave de traducción. Lo demás cae en `announce_failed`.
_ERRORS = {
    "missing_scope": "announce_missing_scope",
    "device_offline": "announce_device_offline",
    "device_no_audio": "announce_device_no_audio",
    "push_disabled": "announce_push_disabled",
    "tts_unavailable": "announce_tts_unavailable",
    "device_not_found": "announce_device_not_found",
    "device_not_allowed": "announce_device_not_allowed",
    "unauthorized": "announce_unauthorized",
    "unreachable": "announce_unreachable",
}


async def _async_announce(call: ServiceCall) -> None:
    hass = call.hass
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
    home = entries[0].runtime_data.home
    known = home.coordinator.data or {}
    registry = dr.async_get(hass)
    message: str = call.data[ATTR_MESSAGE]

    targets: list[tuple[str, str]] = []  # (id de Fogar, nombre)
    for ha_id in call.data[ATTR_DEVICE_ID]:
        device = registry.async_get(ha_id)
        fogar_id = next((i for d, i in device.identifiers if d == DOMAIN), None) if device else None
        if fogar_id is None or fogar_id not in known:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="announce_not_a_fogar_device",
                translation_placeholders={"device": ha_id},
            )
        targets.append((fogar_id, device.name_by_user or device.name or fogar_id))

    failure: HomeAssistantError | None = None
    for fogar_id, name in targets:  # una llamada por aparato (§18); se intentan todos
        try:
            await home.async_say(fogar_id, message)
        except AnnounceError as err:
            _LOGGER.debug("announce a %s: %s", fogar_id, err.code)
            key = _ERRORS.get(err.code, "announce_failed")
            error_cls = ServiceValidationError if err.code in _ERRORS else HomeAssistantError
            failure = failure or error_cls(
                translation_domain=DOMAIN,
                translation_key=key,
                translation_placeholders={"device": name, "code": err.code},
            )
    if failure:
        raise failure


def async_setup_services(hass: HomeAssistant) -> None:
    hass.services.async_register(DOMAIN, SERVICE_ANNOUNCE, _async_announce, schema=ANNOUNCE_SCHEMA)
