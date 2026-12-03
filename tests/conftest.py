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


@pytest.fixture(autouse=True)
def no_unique_id_backfill():
    """Al arrancar, una entrada sin `unique_id` lo pide al gateway en segundo plano.

    En los tests no hay gateway en esa URL: la petición haría DNS después de cerrar el
    resolvedor (error en el teardown, en el CI). Quien lo prueba lo vuelve a parchear.
    """
    from unittest.mock import patch

    from custom_components.fogar.api import CannotConnect

    with patch("custom_components.fogar.async_get_gateway_info", side_effect=CannotConnect):
        yield
