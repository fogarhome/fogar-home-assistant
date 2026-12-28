"""Config flow tests."""

from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.fogar.api import CannotConnect, GatewayInfo, GatewayTooOld, InvalidCode, Pairing
from custom_components.fogar.const import CONF_SCOPES, CONF_TOKEN, CONF_URL, DOMAIN

INFO = "custom_components.fogar.config_flow.async_get_gateway_info"
PAIR = "custom_components.fogar.config_flow.async_pair"
SETUP = "custom_components.fogar.async_setup_entry"


def lan_only(info: GatewayInfo):
    """A LAN gateway: it only answers over `http://` (`https://` does not connect)."""

    async def fake(session, url: str) -> GatewayInfo:
        if url.startswith("https://"):
            raise CannotConnect
        return info

    return fake


async def test_full_flow(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["step_id"] == "user"

    with patch(INFO, side_effect=lan_only(GatewayInfo(version="5.0.0"))):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "mi-servidor"}
        )
    assert result["step_id"] == "pair_insecure"  # http to another machine: the step warns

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
        patch(PAIR, return_value=Pairing("c1", "secret", "mi-servidor", ("home:read", "homeassistant:bridge"))),
        patch(SETUP, return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"code": "123 456"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "mi-servidor"
    assert result["data"][CONF_URL] == "http://mi-servidor:8004"
    assert result["data"][CONF_TOKEN] == "secret"
    assert result["data"][CONF_SCOPES] == ["home:read", "homeassistant:bridge"]
    assert result["version"] == 2


async def test_migrate_v1_entry(hass: HomeAssistant) -> None:
    """Entries from before 5.0 stored `client_key`: it becomes `token`."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        data={CONF_URL: "http://mi-servidor:8004", "client_id": "c1", "client_key": "old"},
    )
    entry.add_to_hass(hass)
    with patch(SETUP, return_value=True):
        assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.version == 2
    assert entry.data[CONF_TOKEN] == "old"
    assert "client_key" not in entry.data
    assert entry.data[CONF_SCOPES] == []


async def test_pair_without_bridge_scope_creates_no_entry(hass: HomeAssistant) -> None:
    """If /pair does not grant `homeassistant:bridge`, /ws/ha would close with 4011: warn."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(INFO, return_value=GatewayInfo(version="5.1.0")):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "mi-servidor"}
        )
    with patch(PAIR, return_value=Pairing("c1", "secret", "g", ("home:read",))):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"code": "123456"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "missing_bridge_scope"}
    assert hass.config_entries.async_entries(DOMAIN) == []


async def test_reauth_keeps_ha_user_id(hass: HomeAssistant) -> None:
    """Re-pairing must not lose the "Fogar" user id: it would leave an orphaned admin."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        data={CONF_URL: "http://mi-servidor:8004", CONF_TOKEN: "viejo", "ha_user_id": "u1"},
    )
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "pair_insecure"
    with (
        patch(PAIR, return_value=Pairing("c1", "nuevo", "g", ("homeassistant:bridge",))),
        patch(SETUP, return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"code": "123456"}
        )
        await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_TOKEN] == "nuevo"
    assert entry.data["ha_user_id"] == "u1"


async def test_tailnet_gateway_is_reached_by_https(hass: HomeAssistant) -> None:
    """On the tailnet with `fogar-gw access setup`, a schemeless address is reached over `https://`."""
    seen: list[str] = []

    async def fake(session, url: str) -> GatewayInfo:
        seen.append(url)
        return GatewayInfo(version="5.2.0")

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(INFO, side_effect=fake):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "mi-servidor.tail1234.ts.net"}
        )
    assert result["step_id"] == "pair"
    assert seen == ["https://mi-servidor.tail1234.ts.net:8004"]


async def test_explicit_scheme_is_the_only_try(hass: HomeAssistant) -> None:
    seen: list[str] = []

    async def fake(session, url: str) -> GatewayInfo:
        seen.append(url)
        raise CannotConnect

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(INFO, side_effect=fake):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "http://192.168.1.50:8004"}
        )
    assert result["errors"] == {"base": "cannot_connect"}
    assert seen == ["http://192.168.1.50:8004"]


async def test_cannot_connect_shows_the_real_reason(hass: HomeAssistant) -> None:
    """Setup shows why it cannot connect (DNS, TLS, timeout...), not just "cannot connect"."""

    async def fake(session, url: str) -> GatewayInfo:
        raise CannotConnect from OSError("Name or service not known")

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(INFO, side_effect=fake):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "https://gw.example.ts.net:8004"}
        )
    assert result["errors"] == {"base": "cannot_connect"}
    assert result["description_placeholders"]["error"] == (
        "https://gw.example.ts.net:8004: OSError: Name or service not known"
    )
