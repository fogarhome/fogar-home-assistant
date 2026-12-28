"""Answers from the gateway have a size limit: Assist (100,000 characters), `/home/devices` (2 MiB)."""

from homeassistant.core import HomeAssistant

from .test_conversation import OK_STREAM, _chunk, _finish, _say, _setup, _sse, v1  # noqa: F401
from .test_home import _until, device, fast_backoff, gateway, setup  # noqa: F401


async def test_endless_assist_answer_is_cut(hass: HomeAssistant, v1) -> None:  # noqa: F811
    fake, url = v1
    entity_id = await _setup(hass, url)
    piece = "x" * 50_000
    fake.events = [*[_chunk(piece)] * 6, _finish("stop"), _sse("[DONE]")]
    response, _ = await _say(hass, entity_id)
    assert response["response_type"] == "error"


async def test_endless_json_answer_is_cut(hass: HomeAssistant, v1) -> None:  # noqa: F811
    fake, url = v1
    entity_id = await _setup(hass, url)
    fake.body = {"choices": [{"message": {"content": "x" * 300_000}}]}
    response, _ = await _say(hass, entity_id)
    assert response["response_type"] == "error"


async def test_big_device_list_under_the_limit_is_read_whole(hass: HomeAssistant, gateway, setup) -> None:  # noqa: F811
    gateway.devices = [device("c-big", "x" * (1024 * 1024))]  # many network chunks, under 2 MiB
    await setup.runtime_data.home.coordinator.async_refresh()
    assert setup.runtime_data.home.coordinator.last_update_success is True


async def test_huge_device_list_is_refused(hass: HomeAssistant, gateway, setup) -> None:  # noqa: F811
    gateway.devices = [device("c-big", "x" * (3 * 1024 * 1024))]
    await setup.runtime_data.home.coordinator.async_refresh()
    assert setup.runtime_data.home.coordinator.last_update_success is False
