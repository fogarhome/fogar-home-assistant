"""Zeroconf discovery (issue #9) and `unique_id` = `gateway_id` (gateway 5.2, #472)."""

from ipaddress import ip_address
from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.fogar.api import CannotConnect, GatewayInfo, Pairing
from custom_components.fogar.const import CONF_TOKEN, CONF_URL, DOMAIN

INFO = "custom_components.fogar.config_flow.async_get_gateway_info"
INIT_INFO = "custom_components.fogar.async_get_gateway_info"
PAIR = "custom_components.fogar.config_flow.async_pair"
SETUP = "custom_components.fogar.async_setup_entry"
GW_ID = "0b6f3e52-1c4d-4f7a-9a2e-5d8c7b6a4f31"
GOOD = GatewayInfo(version="5.2.0", gateway_id=GW_ID)
PAIRING = Pairing("c1", "secret", "mi-servidor", ("homeassistant:bridge", "home:announce"))


def discovery(**props) -> ZeroconfServiceInfo:
    properties = {"version": "5.2.0", "gateway_id": GW_ID, "instance_id": "3f9a", "protocol": "5",
                  "https": "0", **props}
    return ZeroconfServiceInfo(
        ip_address=ip_address("192.168.1.50"),
        ip_addresses=[ip_address("192.168.1.50")],
        hostname="fogar-mi-servidor.local.",
        name="Fogar Gateway (mi-servidor)._fogar-gateway._tcp.local.",
        port=8004,
        type="_fogar-gateway._tcp.local.",
        properties={k: v for k, v in properties.items() if v is not None},
    )


async def _discover(hass: HomeAssistant, info: ZeroconfServiceInfo):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=info
    )


async def test_discovered_gateway_only_asks_for_the_code(hass: HomeAssistant) -> None:
    with patch(INFO, return_value=GOOD) as info:
        result = await _discover(hass, discovery())
    info.assert_awaited_once()
    assert info.call_args.args[1] == "http://192.168.1.50:8004"
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair_insecure"
    flow = hass.config_entries.flow.async_get(result["flow_id"])
    assert flow["context"]["title_placeholders"] == {"name": "Fogar Gateway (mi-servidor)"}
    assert flow["context"]["unique_id"] == GW_ID

    with patch(PAIR, return_value=PAIRING), patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "123456"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_URL] == "http://192.168.1.50:8004"
    assert result["result"].unique_id == GW_ID


async def test_https_flag(hass: HomeAssistant) -> None:
    with patch(INFO, return_value=GOOD) as info:
        await _discover(hass, discovery(https="1"))
    assert info.call_args.args[1] == "https://192.168.1.50:8004"


async def test_without_gateway_id_is_not_offered(hass: HomeAssistant) -> None:
    with patch(INFO) as info:
        result = await _discover(hass, discovery(gateway_id=None))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_gateway_id"
    info.assert_not_called()


async def test_address_that_answers_as_another_gateway(hass: HomeAssistant) -> None:
    with patch(INFO, return_value=GatewayInfo(version="5.2.0", gateway_id="otro")):
        result = await _discover(hass, discovery())
    assert result["reason"] == "not_fogar"


async def test_unreachable_announced_address(hass: HomeAssistant) -> None:
    with patch(INFO, side_effect=CannotConnect):
        result = await _discover(hass, discovery())
    assert result["reason"] == "cannot_connect"


async def test_already_configured_gateway_is_not_offered(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, version=2, unique_id=GW_ID,
                    data={CONF_URL: "http://192.168.1.60:8004", CONF_TOKEN: "t"}).add_to_hass(hass)
    with patch(INFO) as info:
        result = await _discover(hass, discovery())
    assert result["type"] is FlowResultType.ABORT
    info.assert_not_called()


async def test_ignored_discovery_stays_ignored(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, version=2, unique_id=GW_ID,
                    source=config_entries.SOURCE_IGNORE, data={}).add_to_hass(hass)
    with patch(INFO) as info:
        result = await _discover(hass, discovery())
    assert result["type"] is FlowResultType.ABORT
    info.assert_not_called()


async def test_manual_flow_takes_the_same_unique_id(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(INFO, return_value=GOOD):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "mi-servidor"}
        )
    with patch(PAIR, return_value=PAIRING), patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "123456"})
    assert result["result"].unique_id == GW_ID


async def test_manual_flow_with_old_gateway_has_no_unique_id(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(INFO, return_value=GatewayInfo(version="5.1.2")):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "mi-servidor"}
        )
    with patch(PAIR, return_value=PAIRING), patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "123456"})
    assert result["result"].unique_id is None


async def test_old_entry_gets_its_unique_id(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=2,
                            data={CONF_URL: "http://192.168.1.50:8004", "client_id": "c-ha",
                                  CONF_TOKEN: "t"})
    entry.add_to_hass(hass)
    with (
        patch("custom_components.fogar.FogarBridge.start"),
        patch("custom_components.fogar.FogarHome.start"),
        patch(INIT_INFO, return_value=GOOD),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.unique_id == GW_ID
    await hass.config_entries.async_unload(entry.entry_id)


async def test_discovery_never_changes_the_saved_url(hass: HomeAssistant) -> None:
    """The `gateway_id` is public: an announcement with another IP cannot redirect the stored token."""
    entry = MockConfigEntry(domain=DOMAIN, version=2, unique_id=GW_ID,
                            data={CONF_URL: "http://192.168.1.60:8004", CONF_TOKEN: "t"})
    entry.add_to_hass(hass)
    with patch(INFO) as info:
        result = await _discover(hass, discovery())
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_URL] == "http://192.168.1.60:8004"
    info.assert_not_called()


async def test_manual_flow_moves_a_configured_gateway_only_with_a_code(hass: HomeAssistant) -> None:
    """In the manual flow the user types the URL: it is updated, but only after a new pairing."""
    entry = MockConfigEntry(domain=DOMAIN, version=2, unique_id=GW_ID,
                            data={CONF_URL: "http://192.168.1.60:8004", CONF_TOKEN: "t"})
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(INFO, return_value=GOOD), patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "http://192.168.1.50:8004"}
        )
    assert result["step_id"] in ("pair", "pair_insecure")
    assert entry.data[CONF_URL] == "http://192.168.1.60:8004"  # nothing moves before the code
    assert entry.data[CONF_TOKEN] == "t"
    with (
        patch(PAIR, return_value=Pairing("c2", "nuevo", "casa", ("homeassistant:bridge",))),
        patch(SETUP, return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "123456"})
    assert result["reason"] == "address_updated"
    assert entry.data[CONF_URL] == "http://192.168.1.50:8004"
    assert entry.data[CONF_TOKEN] == "nuevo"


async def test_entry_deleted_while_moving_is_added_again(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=2, unique_id=GW_ID,
                            data={CONF_URL: "http://192.168.1.60:8004", CONF_TOKEN: "t"})
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(INFO, return_value=GOOD):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "http://192.168.1.50:8004"}
        )
    await hass.config_entries.async_remove(entry.entry_id)
    with patch(PAIR, return_value=PAIRING), patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "123456"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_URL] == "http://192.168.1.50:8004"


async def test_manual_flow_same_address_is_already_configured(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=2, unique_id=GW_ID,
                            data={CONF_URL: "http://192.168.1.60:8004", CONF_TOKEN: "t"})
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(INFO, return_value=GOOD):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "http://192.168.1.60:8004"}
        )
    assert result["reason"] == "already_configured"


async def test_a_second_gateway_can_be_added(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, version=2, unique_id="otro-gateway",
                    data={CONF_URL: "http://192.168.1.60:8004", CONF_TOKEN: "t"}).add_to_hass(hass)
    with patch(INFO, return_value=GOOD):
        result = await _discover(hass, discovery())
    assert result["step_id"] == "pair_insecure"


async def test_old_gateway_cannot_be_added_twice_by_url(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, version=2,
                    data={CONF_URL: "http://mi-servidor:8004", CONF_TOKEN: "t"}).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(INFO, return_value=GatewayInfo(version="5.1.2")):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "http://mi-servidor:8004"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_https_gateway_does_not_move_to_http(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=2, unique_id=GW_ID,
                            data={CONF_URL: "https://gw.example.ts.net:8004", CONF_TOKEN: "t"})
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(INFO, return_value=GOOD):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "http://192.168.1.50:8004"}
        )
    assert result["errors"] == {"base": "https_required"}
    assert entry.data[CONF_URL] == "https://gw.example.ts.net:8004"


async def test_ignored_gateway_can_be_added_by_hand(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, version=2, unique_id=GW_ID, source=config_entries.SOURCE_IGNORE,
                    data={}).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(INFO, return_value=GOOD):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "http://192.168.1.50:8004"}
        )
    assert result["step_id"] in ("pair", "pair_insecure")
