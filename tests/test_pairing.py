"""Tests for `async_pair` against real `/pair` responses (gateway 5.x and 4.x)."""

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.fogar.api import (
    CannotConnect,
    GatewayTooOld,
    InvalidCode,
    async_get_gateway_info,
    async_pair,
)
from custom_components.fogar.const import REQUESTED_SCOPES

BASE = "http://mi-servidor:8004"


async def test_pair_5x(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(
        f"{BASE}/pair",
        status=201,
        json={
            "client_id": "c-1",
            "name": "Casa",
            "token": "tok",
            "scopes": ["conversations:read", "home:read"],
            "gateway": {"name": "mi-servidor", "version": "5.1.0"},
        },
    )
    pairing = await async_pair(async_get_clientsession(hass), BASE, "123456", "Casa")
    assert pairing.token == "tok"
    assert pairing.client_id == "c-1"
    assert pairing.gateway_name == "mi-servidor"
    assert pairing.scopes == ("conversations:read", "home:read")

    sent = aioclient_mock.mock_calls[0][2]
    assert sent["client_type"] == "ha"
    assert sent["scopes"] == list(REQUESTED_SCOPES)
    assert "homeassistant:bridge" in sent["scopes"]
    assert "home:control" not in sent["scopes"]  # the integration only carries traffic


async def test_pair_4x_gateway(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(
        f"{BASE}/pair",
        status=201,
        json={"client_id": "c-1", "client_key": "k", "gateway": {"name": "g"}},
    )
    with pytest.raises(GatewayTooOld):
        await async_pair(async_get_clientsession(hass), BASE, "123456", "Casa")


async def test_pair_invalid_code(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(f"{BASE}/pair", status=400, json={"detail": "invalid or expired code"})
    with pytest.raises(InvalidCode):
        await async_pair(async_get_clientsession(hass), BASE, "123456", "Casa")


async def test_pair_malformed(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(f"{BASE}/pair", status=201, json=["nope"])
    with pytest.raises(CannotConnect):
        await async_pair(async_get_clientsession(hass), BASE, "123456", "Casa")


async def test_well_known_without_name(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Since 5.0 `/.well-known` does not include the name."""
    aioclient_mock.get(
        f"{BASE}/.well-known/fogar-gateway",
        json={"service": "fogar-gateway", "version": "5.1.0", "instance_id": "ab"},
    )
    info = await async_get_gateway_info(async_get_clientsession(hass), BASE)
    assert info.version == "5.1.0"
    assert info.name is None


def test_describe_error_follows_the_cause() -> None:
    from custom_components.fogar.api import describe_error

    try:
        try:
            raise TimeoutError
        except TimeoutError as err:
            raise CannotConnect from err
    except CannotConnect as err:
        assert describe_error(err) == "no answer within 5 s"
    assert describe_error(CannotConnect("unexpected status 502")) == (
        "CannotConnect: unexpected status 502"
    )
