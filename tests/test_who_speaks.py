"""Assist: a Home Assistant user without control permission does not get Fogar to act for them."""

from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_USER
from homeassistant.components import conversation
from homeassistant.core import Context, HomeAssistant

from .test_conversation import _setup, v1  # noqa: F401

GROUP_ID_READ_ONLY = "system-read-only"


async def _converse(hass: HomeAssistant, entity_id: str, user_id: str) -> dict:
    result = await conversation.async_converse(
        hass, "abre la puerta", None, Context(user_id=user_id), language="es", agent_id=entity_id
    )
    return result.as_dict()["response"]


async def test_read_only_user_is_not_sent_to_the_gateway(hass: HomeAssistant, v1) -> None:  # noqa: F811
    fake, url = v1
    entity_id = await _setup(hass, url)
    await hass.auth.async_create_user("Owner")  # the first user is the owner, with every permission
    user = await hass.auth.async_create_user("Invitado", group_ids=[GROUP_ID_READ_ONLY])
    response = await _converse(hass, entity_id, user.id)
    assert response["response_type"] == "error"
    assert fake.calls == []


async def test_normal_and_admin_users_still_talk(hass: HomeAssistant, v1) -> None:  # noqa: F811
    fake, url = v1
    entity_id = await _setup(hass, url)
    await hass.auth.async_create_user("Owner")
    for group in (GROUP_ID_USER, GROUP_ID_ADMIN):
        user = await hass.auth.async_create_user(group, group_ids=[group])
        response = await _converse(hass, entity_id, user.id)
        assert response["response_type"] == "action_done"
    assert len(fake.calls) == 2
