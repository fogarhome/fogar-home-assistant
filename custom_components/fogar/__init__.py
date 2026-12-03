"""Integración Fogar: une Home Assistant con un gateway de Fogar."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from .api import FogarError, async_get_gateway_info
from .bridge import FogarBridge
from .const import CONF_SCOPES, CONF_TOKEN, CONF_TUNNEL_ENABLED, CONF_URL, DOMAIN, LEGACY_CONF_CLIENT_KEY
from .ha_user import async_get_access_token, async_remove_user
from .home import FogarHome
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.CONVERSATION, Platform.SWITCH]

type FogarConfigEntry = ConfigEntry[FogarBridge]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Registra las acciones (una vez, no por entrada)."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: FogarConfigEntry) -> bool:
    """Arranca el puente con el gateway."""
    integration = await async_get_integration(hass, DOMAIN)

    @callback
    def _auth_failed() -> None:
        entry.async_start_reauth(hass)

    bridge = FogarBridge(
        hass,
        entry.entry_id,
        entry.data[CONF_URL],
        entry.data[CONF_TOKEN],
        str(integration.version),
        _auth_failed,
        lambda: async_get_access_token(hass, entry),
    )
    bridge.tunnel_enabled = entry.options.get(CONF_TUNNEL_ENABLED, True)
    bridge.home = FogarHome(hass, entry)
    entry.runtime_data = bridge
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    bridge.start()
    bridge.home.start()
    if entry.unique_id is None:
        entry.async_create_background_task(
            hass, _async_backfill_unique_id(hass, entry), "fogar_unique_id"
        )
    return True


async def _async_backfill_unique_id(hass: HomeAssistant, entry: FogarConfigEntry) -> None:
    """Entradas de antes de la 5.2: toman el `gateway_id` fijo como `unique_id`.

    Así el descubrimiento reconoce el gateway que ya está dado de alta. Sin prisa: si el
    gateway no responde o es anterior a la 5.2, se vuelve a intentar en el próximo arranque.
    """
    try:
        info = await async_get_gateway_info(async_get_clientsession(hass), entry.data[CONF_URL])
    except FogarError:
        return
    if info.gateway_id and entry.unique_id is None:
        hass.config_entries.async_update_entry(entry, unique_id=info.gateway_id)


async def async_unload_entry(hass: HomeAssistant, entry: FogarConfigEntry) -> bool:
    """Cierra el puente y el flujo de eventos."""
    await entry.runtime_data.home.stop()
    await entry.runtime_data.stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: FogarConfigEntry) -> None:
    """Al quitar la integración se borra el usuario «Fogar» y con él sus tokens."""
    await async_remove_user(hass, entry)


async def async_migrate_entry(hass: HomeAssistant, entry: FogarConfigEntry) -> bool:
    """v1 → v2: `client_key` pasa a llamarse `token` (gateway 5.0)."""
    if entry.version > 2:
        return False  # entrada de una versión más nueva de la integración
    if entry.version == 1:
        data = dict(entry.data)
        if LEGACY_CONF_CLIENT_KEY in data:
            data[CONF_TOKEN] = data.pop(LEGACY_CONF_CLIENT_KEY)
        data.setdefault(CONF_SCOPES, [])
        hass.config_entries.async_update_entry(entry, data=data, version=2)
        _LOGGER.debug("Entrada de Fogar migrada a la versión 2")
    return True
