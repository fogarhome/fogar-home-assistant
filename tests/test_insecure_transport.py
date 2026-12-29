"""Over `http://` to another machine, Home Assistant says so: a repair issue and the pairing step."""

from unittest.mock import patch

import pytest

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.fogar.api import GatewayInfo
from custom_components.fogar.const import CONF_TOKEN, CONF_URL, DOMAIN

INFO = "custom_components.fogar.config_flow.async_get_gateway_info"


@pytest.mark.parametrize(
    ("url", "warned"),
    [
        ("http://192.168.1.50:8004", True),
        ("http://gateway.local:8004", True),
        ("https://gw.example.ts.net:8004", False),
        ("http://127.0.0.1:8004", False),
        ("http://localhost:8004", False),
    ],
)
async def test_repair_issue_only_in_clear(hass: HomeAssistant, url: str, warned: bool) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=2, data={CONF_URL: url, CONF_TOKEN: "t"})
    entry.add_to_hass(hass)
    with (
        patch("custom_components.fogar.FogarBridge.start"),
        patch("custom_components.fogar.FogarHome.start"),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"insecure_transport_{entry.entry_id}")
    assert (issue is not None) is warned
    await hass.config_entries.async_unload(entry.entry_id)
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"insecure_transport_{entry.entry_id}") is None


async def test_pairing_step_shows_the_address_and_warns_over_http(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(INFO, return_value=GatewayInfo(version="5.2.0", gateway_id="gw-x")):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "http://192.168.1.77:8004"}
        )
    assert result["step_id"] == "pair_insecure"
    assert result["description_placeholders"]["url"] == "http://192.168.1.77:8004"


async def test_pairing_step_over_https_is_the_usual_one(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(INFO, return_value=GatewayInfo(version="5.2.0", gateway_id="gw-x")):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "https://gw.example.ts.net:8004"}
        )
    assert result["step_id"] == "pair"
    assert result["description_placeholders"]["url"] == "https://gw.example.ts.net:8004"
