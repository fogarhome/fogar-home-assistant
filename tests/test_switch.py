"""Interruptor que corta el túnel desde Home Assistant (issue #5)."""

from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.fogar.const import CONF_TOKEN, CONF_URL, DOMAIN


async def _setup(hass: HomeAssistant, options: dict) -> tuple[MockConfigEntry, str]:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        data={CONF_URL: "http://gw:8004", CONF_TOKEN: "fgr_x"},
        options=options,
    )
    entry.add_to_hass(hass)
    with (
        patch("custom_components.fogar.FogarBridge.start"),
        patch("custom_components.fogar.FogarHome.start"),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    entity_id = er.async_get(hass).async_get_entity_id(
        "switch", DOMAIN, f"{entry.entry_id}_tunnel"
    )
    assert entity_id
    return entry, entity_id


async def test_on_by_default(hass: HomeAssistant) -> None:
    entry, entity_id = await _setup(hass, {})
    assert hass.states.get(entity_id).state == "on"
    assert entry.runtime_data.tunnel_enabled is True


async def test_off_survives_restart(hass: HomeAssistant) -> None:
    """Apagado antes de reiniciar: el puente arranca ya con el túnel cortado."""
    entry, entity_id = await _setup(hass, {"tunnel_enabled": False})
    assert hass.states.get(entity_id).state == "off"
    assert entry.runtime_data.tunnel_enabled is False


async def test_turning_off_cuts_and_persists(hass: HomeAssistant) -> None:
    entry, entity_id = await _setup(hass, {})
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": entity_id}, blocking=True
    )
    assert hass.states.get(entity_id).state == "off"
    assert entry.runtime_data.tunnel_enabled is False
    assert entry.options["tunnel_enabled"] is False

    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": entity_id}, blocking=True
    )
    assert hass.states.get(entity_id).state == "on"
    assert entry.runtime_data.tunnel_enabled is True
    assert entry.options["tunnel_enabled"] is True
