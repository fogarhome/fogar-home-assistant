"""Tests del usuario de sistema «Fogar»."""

from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.fogar.const import CONF_HA_USER_ID, CONF_TOKEN, CONF_URL, DOMAIN
from custom_components.fogar.ha_user import (
    async_get_access_token,
    async_remove_user,
    async_user_info,
)


def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, data={CONF_URL: "http://gw", CONF_TOKEN: "fgr_x"}
    )
    entry.add_to_hass(hass)
    return entry


async def test_crea_el_usuario_una_vez_y_lo_reutiliza(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    token = await async_get_access_token(hass, entry)
    user_id = entry.data[CONF_HA_USER_ID]

    user = await hass.auth.async_get_user(user_id)
    assert user.system_generated and user.is_admin and user.name == "Fogar"
    assert (hass.auth.async_validate_access_token(token)).user.id == user_id

    await async_get_access_token(hass, entry)
    assert entry.data[CONF_HA_USER_ID] == user_id
    assert len(user.refresh_tokens) == 1


async def test_se_recrea_si_se_borro(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    await async_get_access_token(hass, entry)
    old = entry.data[CONF_HA_USER_ID]
    await hass.auth.async_remove_user(await hass.auth.async_get_user(old))

    token = await async_get_access_token(hass, entry)
    assert entry.data[CONF_HA_USER_ID] != old
    assert hass.auth.async_validate_access_token(token)


async def test_se_repara_si_inactivo_o_no_admin(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    await async_get_access_token(hass, entry)
    user = await hass.auth.async_get_user(entry.data[CONF_HA_USER_ID])
    await hass.auth.async_deactivate_user(user)
    await hass.auth.async_update_user(user, group_ids=["system-users"])

    await async_get_access_token(hass, entry)
    assert user.is_active and user.is_admin
    assert entry.data[CONF_HA_USER_ID] == user.id


async def test_se_borra_al_quitar_la_entrada(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    await async_get_access_token(hass, entry)
    user_id = entry.data[CONF_HA_USER_ID]

    await hass.config_entries.async_remove(entry.entry_id)
    assert await hass.auth.async_get_user(user_id) is None


async def test_unload_no_lo_borra(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    bridge = MagicMock(stop=AsyncMock())
    with (
        patch("custom_components.fogar.FogarBridge", return_value=bridge),
        patch("custom_components.fogar.FogarHome.start"),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await async_get_access_token(hass, entry)
        user_id = entry.data[CONF_HA_USER_ID]
        assert await hass.config_entries.async_unload(entry.entry_id)
    assert await hass.auth.async_get_user(user_id) is not None


async def test_remove_sin_usuario_no_falla(hass: HomeAssistant) -> None:
    await async_remove_user(hass, _entry(hass))


async def test_user_info_sin_token(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    assert await async_user_info(hass, entry) == {"exists": False, "id": None, "is_admin": False}
    token = await async_get_access_token(hass, entry)
    info = await async_user_info(hass, entry)
    assert info == {"exists": True, "id": entry.data[CONF_HA_USER_ID], "is_admin": True}
    assert token not in str(info)
