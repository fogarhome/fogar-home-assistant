"""The "Fogar" Home Assistant system user, which the tunnel uses to talk to HA."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.auth.const import GROUP_ID_ADMIN
from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.auth.models import User
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_HA_USER_ID

_LOGGER = logging.getLogger(__name__)

USER_NAME = "Fogar"


async def _async_ensure_user(hass: HomeAssistant, entry: ConfigEntry) -> User:
    """Return the "Fogar" user; create or repair it if missing, inactive or not an admin."""
    user = None
    if user_id := entry.data.get(CONF_HA_USER_ID):
        user = await hass.auth.async_get_user(user_id)
    if user is None:
        user = await hass.auth.async_create_system_user(
            USER_NAME, group_ids=[GROUP_ID_ADMIN]
        )
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_HA_USER_ID: user.id}
        )
        _LOGGER.info('System user "%s" created', USER_NAME)
        return user
    if not user.is_admin:
        await hass.auth.async_update_user(user, group_ids=[GROUP_ID_ADMIN])
        _LOGGER.info('User "%s" repaired: administrator again', USER_NAME)
    if not user.is_active:
        await hass.auth.async_activate_user(user)
        _LOGGER.info('User "%s" repaired: active again', USER_NAME)
    return user


async def async_get_access_token(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """Fresh access token for the "Fogar" user. Creates or recreates the user if missing."""
    user = await _async_ensure_user(hass, entry)
    refresh_token = next(iter(user.refresh_tokens.values()), None)
    if refresh_token is None:
        refresh_token = await hass.auth.async_create_refresh_token(user)
    return hass.auth.async_create_access_token(refresh_token)


async def async_remove_user(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the "Fogar" user (and, with it, its tokens)."""
    if user_id := entry.data.get(CONF_HA_USER_ID):
        if user := await hass.auth.async_get_user(user_id):
            await hass.auth.async_remove_user(user)
            _LOGGER.info('System user "%s" deleted', USER_NAME)


async def async_may_control(hass: HomeAssistant, user_id: str | None) -> bool:
    """Whether a request from this HA user may make Fogar act: it needs control of every entity.

    Fogar acts as the "Fogar" administrator, so a user with less (read-only) does not get
    through. Without a user (a satellite, an automation) it is not a person's permission: yes.
    """
    if user_id is None:
        return True
    user = await hass.auth.async_get_user(user_id)
    return user is not None and user.permissions.access_all_entities(POLICY_CONTROL)


async def async_user_info(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    """User state for diagnostics. Never a token."""
    user_id = entry.data.get(CONF_HA_USER_ID)
    user = await hass.auth.async_get_user(user_id) if user_id else None
    return {
        "exists": user is not None,
        "id": user.id if user else None,
        "is_admin": bool(user and user.is_admin),
    }
