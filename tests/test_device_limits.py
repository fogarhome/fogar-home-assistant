"""The gateway cannot fill Home Assistant's registry with devices or endless names."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr


from .test_home import _until, device, fast_backoff, gateway, setup  # noqa: F401


async def test_device_count_and_name_are_capped(hass: HomeAssistant, gateway, setup) -> None:  # noqa: F811
    home = setup.runtime_data.home
    many = {f"d{i}": device(f"d{i}", "n" * 600) for i in range(250)}
    home.coordinator.async_set_updated_data(many)
    await hass.async_block_till_done()
    devices = [
        d for d in dr.async_entries_for_config_entry(dr.async_get(hass), setup.entry_id)
        if d.via_device_id is not None
    ]
    assert len(devices) <= 200
    assert all(len(d.name) <= 100 for d in devices)
