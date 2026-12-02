"""Tests del config flow."""

from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.fogar.api import GatewayInfo, GatewayTooOld, InvalidCode, Pairing
from custom_components.fogar.const import CONF_SCOPES, CONF_TOKEN, CONF_URL, DOMAIN

INFO = "custom_components.fogar.config_flow.async_get_gateway_info"
PAIR = "custom_components.fogar.config_flow.async_pair"
SETUP = "custom_components.fogar.async_setup_entry"


async def test_full_flow(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["step_id"] == "user"

    with patch(INFO, return_value=GatewayInfo(version="5.0.0")):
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

    with patch(PAIR, side_effect=GatewayTooOld):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"code": "123456"}
        )
    assert result["errors"] == {"base": "gateway_too_old"}

    with (
        patch(PAIR, return_value=Pairing("c1", "secret", "green-house", ("home:read", "homeassistant:bridge"))),
        patch(SETUP, return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"code": "123 456"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "green-house"
    assert result["data"][CONF_URL] == "http://green-house:8004"
    assert result["data"][CONF_TOKEN] == "secret"
    assert result["data"][CONF_SCOPES] == ["home:read", "homeassistant:bridge"]
    assert result["version"] == 2


async def test_migrate_v1_entry(hass: HomeAssistant) -> None:
    """Las entradas anteriores a la 5.0 guardaban `client_key`: pasa a `token`."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        data={CONF_URL: "http://green-house:8004", "client_id": "c1", "client_key": "old"},
    )
    entry.add_to_hass(hass)
    with patch(SETUP, return_value=True):
        assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.version == 2
    assert entry.data[CONF_TOKEN] == "old"
    assert "client_key" not in entry.data
    assert entry.data[CONF_SCOPES] == []


async def test_pair_without_bridge_scope_creates_no_entry(hass: HomeAssistant) -> None:
    """Si /pair no concede `homeassistant:bridge`, /ws/ha cerraría con 4011: se avisa."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(INFO, return_value=GatewayInfo(version="5.1.0")):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "green-house"}
        )
    with patch(PAIR, return_value=Pairing("c1", "secret", "g", ("home:read",))):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"code": "123456"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "missing_bridge_scope"}
    assert hass.config_entries.async_entries(DOMAIN) == []
