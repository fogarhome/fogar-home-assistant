"""`fogar.announce` with the same device twice says it once."""

from homeassistant.core import HomeAssistant

from .test_announce import _announce, _ha_id, gateway, setup  # noqa: F401


async def test_repeated_device_is_announced_once(hass: HomeAssistant, gateway, setup) -> None:  # noqa: F811
    cocina = _ha_id(hass, "c-cocina")
    await _announce(hass, [cocina, cocina], "Hola")
    assert gateway.says == [("c-cocina", {"text": "Hola"})]
