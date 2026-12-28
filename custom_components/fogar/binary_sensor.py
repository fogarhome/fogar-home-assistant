"""Connection state of the gateway and of each Fogar device (issue #6)."""

from __future__ import annotations

import logging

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

_LOGGER = logging.getLogger(__name__)

# Devices of one gateway shown in HA, and the length of their id and texts: the gateway cannot
# fill HA's registry.
MAX_DEVICES = 200
MAX_NAME = 100


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FogarConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([FogarConnectionSensor(entry)])
    coordinator = entry.runtime_data.home.coordinator
    known: set[str] = set()
    known_connected: set[str] = set()

    @callback
    def _add_new_devices() -> None:
        """New devices appear without reloading the integration."""
        # shortcut: devices that disappear become "unavailable"; they are not removed from the registry.
        data = coordinator.data or {}
        new = [d for d in data if d not in known and len(d) <= MAX_NAME]
        if len(known) + len(new) > MAX_DEVICES:
            _LOGGER.warning("The gateway lists more than %s devices: the rest are not added", MAX_DEVICES)
            new = new[: MAX_DEVICES - len(known)]
        known.update(new)
        # The connection sensor only if the gateway provides `connected` (5.2, §18).
        new_connected = [
            d for d, v in data.items() if "connected" in v and d in known and d not in known_connected
        ]
        known_connected.update(new_connected)
        entities: list[BinarySensorEntity] = [
            FogarDeviceSensor(coordinator, entry.entry_id, d) for d in new
        ]
        entities += [FogarDeviceConnectedSensor(coordinator, entry.entry_id, d) for d in new_connected]
        if entities:
            async_add_entities(entities)

    _add_new_devices()
    entry.async_on_unload(coordinator.async_add_listener(_add_new_devices))


class FogarConnectionSensor(BinarySensorEntity):
    """On if the bridge to the gateway is open."""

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
    """A Fogar device: on if it is active on the gateway.

    `GET /home/devices` does not say whether it is connected right now: it gives `is_active`
    and `last_seen_at`. That is why this is not a connectivity sensor: "connected" would be a lie.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "device_active"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, coordinator: DataUpdateCoordinator[dict], entry_id: str, device_id: str
    ) -> None:
        super().__init__(coordinator)
        self._device_id = device_id
        self._attr_unique_id = f"device_{device_id}_active"
        device = coordinator.data[device_id]
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            name=str(device.get("name") or device_id)[:MAX_NAME],
            manufacturer="Fogar",
            model=str(device["client_type"])[:MAX_NAME] if device.get("client_type") else None,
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


class FogarDeviceConnectedSensor(FogarDeviceSensor):
    """A Fogar device: on if it currently has a live connection (gateway 5.2, §18).

    Kept up to date with the `device_connected`/`device_disconnected` events from `/events`.
    """

    _attr_translation_key = "device_connected"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = None

    def __init__(
        self, coordinator: DataUpdateCoordinator[dict], entry_id: str, device_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, device_id)
        self._attr_unique_id = f"device_{device_id}_connected"

    @property
    def is_on(self) -> bool:
        return bool(self._device and self._device.get("connected"))

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        return {"connected_since": (self._device or {}).get("connected_since")}
