"""Diagnósticos (sin el token del aparato)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import FogarConfigEntry
from .const import CONF_TOKEN
from .ha_user import async_user_info

TO_REDACT = {CONF_TOKEN}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: FogarConfigEntry
) -> dict[str, Any]:
    bridge = entry.runtime_data
    return {
        "ha_user": await async_user_info(hass, entry),
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "bridge": {
            "connected": bridge.connected,
            "last_error": bridge.last_error,
            "last_close_code": bridge.last_close_code,
            "gateway": bridge.gateway_info,
            # Del túnel, solo el estado y cuántos mensajes pasaron; nunca su contenido.
            "tunnel": bridge.tunnel_state,
            "tunnel_messages": bridge.tunnel_messages,
        },
        # De /events y /home/devices, solo el estado y cuántos aparatos; nunca contenido.
        "events": {
            "connected": bridge.home.events_connected,
            "devices": len(bridge.home.coordinator.data or {}),
        },
    }
