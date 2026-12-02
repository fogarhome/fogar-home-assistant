"""Estado de la conexión con el gateway."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import FogarConfigEntry
from .const import CONF_GATEWAY_NAME, DOMAIN


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FogarConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([FogarConnectionSensor(entry)])


class FogarConnectionSensor(BinarySensorEntity):
    """Encendido si el puente con el gateway está abierto."""

    _attr_has_entity_name = True
    _attr_translation_key = "connection"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False

    def __init__(self, entry: FogarConfigEntry) -> None:
        self._bridge = entry.runtime_data
        self._attr_unique_id = f"{entry.entry_id}_connection"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.data.get(CONF_GATEWAY_NAME, "Fogar"),
            manufacturer="Fogar",
            model="Gateway",
        )

    @property
    def is_on(self) -> bool:
        return self._bridge.connected

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        return {"tunnel": self._bridge.tunnel_state}

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self._bridge.signal, self.async_write_ha_state
            )
        )
