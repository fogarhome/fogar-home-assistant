"""Integración Fogar: une Home Assistant con un gateway de Fogar."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.loader import async_get_integration

from .bridge import FogarBridge
from .const import CONF_CLIENT_KEY, CONF_URL, DOMAIN

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR]

type FogarConfigEntry = ConfigEntry[FogarBridge]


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
        entry.data[CONF_CLIENT_KEY],
        str(integration.version),
        _auth_failed,
    )
    entry.runtime_data = bridge
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    bridge.start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: FogarConfigEntry) -> bool:
    """Cierra el puente."""
    await entry.runtime_data.stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
