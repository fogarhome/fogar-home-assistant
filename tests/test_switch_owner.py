"""No Fogar user (of this gateway or another) can turn the tunnel switch on or off."""

import pytest

from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import Unauthorized
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.fogar.const import CONF_HA_USER_ID, CONF_TOKEN, CONF_URL, DOMAIN

from .test_switch import _setup


async def test_a_fogar_user_cannot_flip_any_switch(hass: HomeAssistant) -> None:
    other = await hass.auth.async_create_system_user("Fogar", group_ids=["system-admin"])
    MockConfigEntry(
        domain=DOMAIN, version=2, data={CONF_URL: "http://otro:8004", CONF_TOKEN: "t", CONF_HA_USER_ID: other.id},
    ).add_to_hass(hass)
    entry, entity_id = await _setup(hass, {"tunnel_enabled": False})
    for service in ("turn_on", "toggle"):
        with pytest.raises(Unauthorized):
            await hass.services.async_call(
                "switch", service, {"entity_id": entity_id}, blocking=True, context=Context(user_id=other.id)
            )
    assert entry.runtime_data.tunnel_enabled is False
    assert hass.states.get(entity_id).state == "off"


async def test_a_person_still_flips_it(hass: HomeAssistant) -> None:
    entry, entity_id = await _setup(hass, {"tunnel_enabled": False})
    user = await hass.auth.async_create_user("Ana", group_ids=["system-admin"])
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": entity_id}, blocking=True, context=Context(user_id=user.id)
    )
    assert entry.runtime_data.tunnel_enabled is True
