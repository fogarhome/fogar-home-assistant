"""Schemeless address: a TLS certificate error stops the setup, it never falls back to `http://`."""

import ssl
from types import SimpleNamespace
from unittest.mock import patch

import aiohttp

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.fogar.api import CannotConnect, GatewayInfo
from custom_components.fogar.const import CONF_URL, DOMAIN

INFO = "custom_components.fogar.config_flow.async_get_gateway_info"


def _cert_error() -> CannotConnect:
    key = SimpleNamespace(host="mi-servidor", port=8004, is_ssl=True, ssl=True)
    err = CannotConnect()
    err.__cause__ = aiohttp.ClientConnectorCertificateError(
        key, ssl.SSLCertVerificationError("self-signed certificate")
    )
    return err


async def test_certificate_error_does_not_fall_back_to_http(hass: HomeAssistant) -> None:
    seen: list[str] = []

    async def fake(session, url: str) -> GatewayInfo:
        seen.append(url)
        if url.startswith("https://"):
            raise _cert_error()
        return GatewayInfo(version="5.2.0", gateway_id="gw-1")

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(INFO, side_effect=fake):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "mi-servidor"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "tls_error"}
    assert seen == ["https://mi-servidor:8004"]


async def test_no_tls_at_all_still_falls_back_to_http(hass: HomeAssistant) -> None:
    """A LAN gateway that only speaks http: `https://` fails without a certificate, `http://` follows."""

    async def fake(session, url: str) -> GatewayInfo:
        if url.startswith("https://"):
            err = CannotConnect()
            err.__cause__ = aiohttp.ClientConnectorSSLError(
                SimpleNamespace(host="mi-servidor", port=8004, is_ssl=True, ssl=True),
                ssl.SSLError("wrong version number"),
            )
            raise err
        return GatewayInfo(version="5.2.0", gateway_id="gw-1")

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(INFO, side_effect=fake):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "mi-servidor"}
        )
    assert result["step_id"] == "pair_insecure"
