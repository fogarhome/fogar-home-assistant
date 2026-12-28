"""Fogar actions in Home Assistant (issue #8)."""

from __future__ import annotations

import logging

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN
from .ha_user import async_may_control
from .home import MAX_ANNOUNCE_LENGTH, AnnounceError, FogarHome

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

# Gateway code (§18) → translation key. Anything else falls back to `announce_failed`.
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
    if not await async_may_control(hass, call.context.user_id):
        raise Unauthorized(context=call.context)
    if not hass.config_entries.async_loaded_entries(DOMAIN):
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
    registry = dr.async_get(hass)
    message: str = call.data[ATTR_MESSAGE]

    # There may be several gateways: each device goes through its own entry's gateway.
    targets: list[tuple[FogarHome, str, str]] = []  # (gateway, Fogar id, name)
    for ha_id in dict.fromkeys(call.data[ATTR_DEVICE_ID]):  # the same device twice speaks once
        device = registry.async_get(ha_id)
        fogar_id = next((i for d, i in device.identifiers if d == DOMAIN), None) if device else None
        home = None
        if device is not None and fogar_id is not None:
            for entry_id in device.config_entries:
                entry = hass.config_entries.async_get_entry(entry_id)
                if (
                    entry is not None
                    and entry.domain == DOMAIN
                    and entry.state is ConfigEntryState.LOADED
                    and fogar_id in (entry.runtime_data.home.coordinator.data or {})
                ):
                    home = entry.runtime_data.home
                    break
        if home is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="announce_not_a_fogar_device",
                translation_placeholders={"device": ha_id},
            )
        targets.append((home, fogar_id, device.name_by_user or device.name or fogar_id))

    failure: HomeAssistantError | None = None
    for home, fogar_id, name in targets:  # one call per device (§18); all are attempted
        try:
            await home.async_say(fogar_id, message)
        except AnnounceError as err:
            _LOGGER.debug("announce to %s: %s", fogar_id, err.code)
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
