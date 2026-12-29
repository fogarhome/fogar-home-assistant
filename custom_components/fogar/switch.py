"""Switch that cuts the tunnel from Home Assistant (I3, issue #5)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import FogarConfigEntry
from .const import CONF_HA_USER_ID, CONF_TUNNEL_ENABLED, DOMAIN


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FogarConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([FogarTunnelSwitch(entry)])


class FogarTunnelSwitch(SwitchEntity):
    """When off, Fogar neither sees nor controls the home. The bridge to the gateway stays open."""

    _attr_has_entity_name = True
    _attr_translation_key = "tunnel"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_should_poll = False

    def __init__(self, entry: FogarConfigEntry) -> None:
        self._entry = entry
        self._bridge = entry.runtime_data
        self._attr_unique_id = f"{entry.entry_id}_tunnel"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})

    @property
    def is_on(self) -> bool:
        return self._bridge.tunnel_enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)

    async def _set(self, enabled: bool) -> None:
        # The switch is the home's cut against the gateways: no gateway turns it (its own or another's).
        user_id = self._context.user_id if self._context else None
        if user_id and user_id in {
            e.data.get(CONF_HA_USER_ID) for e in self.hass.config_entries.async_entries(DOMAIN)
        }:
            raise Unauthorized(context=self._context)
        # Stored in the entry options rather than with RestoreEntity: it is known before the
        # bridge starts, so the tunnel never opens, not even briefly, after restarting while off.
        self.hass.config_entries.async_update_entry(
            self._entry, options={**self._entry.options, CONF_TUNNEL_ENABLED: enabled}
        )
        await self._bridge.async_set_tunnel_enabled(enabled)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self._bridge.signal, self.async_write_ha_state
            )
        )
