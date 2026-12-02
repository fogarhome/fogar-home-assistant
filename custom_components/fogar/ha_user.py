"""Usuario de sistema «Fogar» de Home Assistant, con el que el túnel habla con HA."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.auth.const import GROUP_ID_ADMIN
from homeassistant.auth.models import User
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_HA_USER_ID

_LOGGER = logging.getLogger(__name__)

USER_NAME = "Fogar"


async def _async_ensure_user(hass: HomeAssistant, entry: ConfigEntry) -> User:
    """Devuelve el usuario «Fogar»; lo crea o lo repara si falta, está inactivo o no es admin."""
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
        _LOGGER.info("Usuario de sistema «%s» creado", USER_NAME)
        return user
    if not user.is_admin:
        await hass.auth.async_update_user(user, group_ids=[GROUP_ID_ADMIN])
        _LOGGER.info("Usuario «%s» reparado: vuelve a ser administrador", USER_NAME)
    if not user.is_active:
        await hass.auth.async_activate_user(user)
        _LOGGER.info("Usuario «%s» reparado: vuelve a estar activo", USER_NAME)
    return user


async def async_get_access_token(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """Access token fresco del usuario «Fogar». Crea o recrea el usuario si falta."""
    user = await _async_ensure_user(hass, entry)
    refresh_token = next(iter(user.refresh_tokens.values()), None)
    if refresh_token is None:
        refresh_token = await hass.auth.async_create_refresh_token(user)
    return hass.auth.async_create_access_token(refresh_token)


async def async_remove_user(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Borra el usuario «Fogar» (y con él sus tokens)."""
    if user_id := entry.data.get(CONF_HA_USER_ID):
        if user := await hass.auth.async_get_user(user_id):
            await hass.auth.async_remove_user(user)
            _LOGGER.info("Usuario de sistema «%s» borrado", USER_NAME)


def user_info(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    """Estado del usuario para los diagnósticos. Nunca un token."""
    # shortcut: AuthManager no tiene getter síncrono, se lee del almacén; cambiar si HA lo añade.
    user = hass.auth._store._users.get(entry.data.get(CONF_HA_USER_ID))  # noqa: SLF001
    return {
        "exists": user is not None,
        "id": user.id if user else None,
        "is_admin": bool(user and user.is_admin),
    }
