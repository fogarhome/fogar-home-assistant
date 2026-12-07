"""Shared fixtures."""

import pytest
from homeassistant.setup import async_setup_component


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Allow loading custom_components/fogar in the tests."""
    yield


@pytest.fixture(autouse=True)
async def setup_homeassistant(hass):
    """`conversation` (a manifest dependency) requires `homeassistant` to be set up."""
    assert await async_setup_component(hass, "homeassistant", {})


@pytest.fixture(autouse=True)
def no_unique_id_backfill():
    """On startup, an entry without a `unique_id` asks the gateway for it in the background.

    In the tests there is no gateway at that URL: the request would do DNS after the resolver
    is closed (a teardown error, in CI). Tests that exercise it patch it again.
    """
    from unittest.mock import patch

    from custom_components.fogar.api import CannotConnect

    with patch("custom_components.fogar.async_get_gateway_info", side_effect=CannotConnect):
        yield
