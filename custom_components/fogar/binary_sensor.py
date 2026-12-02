"""Estado de la conexión con el gateway y de cada aparato de Fogar (issue #6)."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)

from . import FogarConfigEntry
from .const import CONF_GATEWAY_NAME, DOMAIN


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FogarConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([FogarConnectionSensor(entry)])
    coordinator = entry.runtime_data.home.coordinator
    known: set[str] = set()

    @callback
    def _add_new_devices() -> None:
        """Los aparatos nuevos aparecen sin recargar la integración."""
        # shortcut: los que desaparecen quedan «no disponibles», no se borran del registro.
        new = [d for d in coordinator.data or {} if d not in known]
        known.update(new)
        if new:
            async_add_entities(
                FogarDeviceSensor(coordinator, entry.entry_id, d) for d in new
            )

    _add_new_devices()
    entry.async_on_unload(coordinator.async_add_listener(_add_new_devices))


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


class FogarDeviceSensor(CoordinatorEntity[DataUpdateCoordinator[dict]], BinarySensorEntity):
    """Un aparato de Fogar: encendido si está activo en el gateway.

    `GET /home/devices` no dice si está conectado ahora: da `is_active` y `last_seen_at`.
    Por eso no es un sensor de conexión: decir «conectado» sería mentir.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "device_active"

    def __init__(
        self, coordinator: DataUpdateCoordinator[dict], entry_id: str, device_id: str
    ) -> None:
        super().__init__(coordinator)
        self._device_id = device_id
        self._attr_unique_id = f"device_{device_id}_active"
        device = coordinator.data[device_id]
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            name=device.get("name") or device_id,
            manufacturer="Fogar",
            model=device.get("client_type"),
            via_device=(DOMAIN, entry_id),
        )

    @property
    def _device(self) -> dict | None:
        return (self.coordinator.data or {}).get(self._device_id)

    @property
    def available(self) -> bool:
        return super().available and self._device is not None

    @property
    def is_on(self) -> bool:
        return bool(self._device and self._device.get("is_active"))

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        return {"last_seen": (self._device or {}).get("last_seen_at")}
