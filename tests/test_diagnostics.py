"""Diagnósticos: estado del puente, del túnel y del usuario, sin ningún token."""

from unittest.mock import patch

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.fogar.const import CONF_TOKEN, CONF_URL, DOMAIN
from custom_components.fogar.diagnostics import async_get_config_entry_diagnostics
from custom_components.fogar.ha_user import async_get_access_token


async def test_diagnostics_without_tokens(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        data={CONF_URL: "http://gw:8004", "client_id": "c1", CONF_TOKEN: "fgr_secreto"},
    )
    entry.add_to_hass(hass)
    with (
        patch("custom_components.fogar.FogarBridge.start"),
        patch("custom_components.fogar.FogarHome.start"),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
    ha_token = await async_get_access_token(hass, entry)

    diag = await async_get_config_entry_diagnostics(hass, entry)

    assert diag["bridge"]["tunnel"] == "closed"
    assert diag["bridge"]["tunnel_messages"] == 0
    assert diag["ha_user"]["exists"] is True
    assert diag["ha_user"]["is_admin"] is True
    assert "fgr_secreto" not in str(diag)
    assert ha_token not in str(diag)
