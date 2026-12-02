"""Fixtures comunes."""

import pytest
from homeassistant.setup import async_setup_component


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Permite cargar custom_components/fogar en los tests."""
    yield


@pytest.fixture(autouse=True)
async def setup_homeassistant(hass):
    """`conversation` (dependencia del manifest) pide que `homeassistant` esté montado."""
    assert await async_setup_component(hass, "homeassistant", {})
