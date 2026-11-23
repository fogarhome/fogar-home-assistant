"""Tests del config flow."""

from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.fogar.api import GatewayInfo, InvalidCode, Pairing
from custom_components.fogar.const import CONF_CLIENT_KEY, CONF_URL, DOMAIN

INFO = "custom_components.fogar.config_flow.async_get_gateway_info"
PAIR = "custom_components.fogar.config_flow.async_pair"
SETUP = "custom_components.fogar.async_setup_entry"


async def test_full_flow(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["step_id"] == "user"

    with patch(INFO, return_value=GatewayInfo(name="green-house", version="4.0.0")):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "green-house"}
        )
    assert result["step_id"] == "pair"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": "12"}
    )
    assert result["errors"] == {"code": "code_format"}

    with patch(PAIR, side_effect=InvalidCode):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"code": "123456"}
        )
    assert result["errors"] == {"code": "invalid_code"}

    with (
        patch(PAIR, return_value=Pairing("c1", "secret", "green-house")),
        patch(SETUP, return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"code": "123 456"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "green-house"
    assert result["data"][CONF_URL] == "http://green-house:8004"
    assert result["data"][CONF_CLIENT_KEY] == "secret"
