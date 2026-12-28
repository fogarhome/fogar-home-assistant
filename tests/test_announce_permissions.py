"""`fogar.announce` respects Home Assistant's permissions: a read-only user cannot make a speaker talk."""

import pytest

from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import Unauthorized

from custom_components.fogar.const import DOMAIN

from .test_announce import _ha_id, gateway, setup  # noqa: F401


async def test_read_only_user_cannot_announce(hass: HomeAssistant, gateway, setup) -> None:  # noqa: F811
    await hass.auth.async_create_user("Owner")  # the first user is the owner, with every permission
    user = await hass.auth.async_create_user("Invitado", group_ids=["system-read-only"])
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN, "announce", {"device_id": _ha_id(hass, "c-cocina"), "message": "Aviso falso"},
            blocking=True, context=Context(user_id=user.id),
        )
    assert gateway.says == []


async def test_normal_user_can_announce(hass: HomeAssistant, gateway, setup) -> None:  # noqa: F811
    await hass.auth.async_create_user("Owner")
    user = await hass.auth.async_create_user("Ana", group_ids=["system-users"])
    await hass.services.async_call(
        DOMAIN, "announce", {"device_id": _ha_id(hass, "c-cocina"), "message": "Hola"},
        blocking=True, context=Context(user_id=user.id),
    )
    assert gateway.says == [("c-cocina", {"text": "Hola"})]
