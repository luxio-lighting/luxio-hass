"""Load the custom integration through Home Assistant's real entity platform."""

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import area_registry, device_registry, entity_registry


async def test_setup_services_and_unload(hass, entry, device):
    hass.config.skip_pip = True
    await area_registry.async_load(hass)
    if hasattr(device_registry, "async_setup"):
        device_registry.async_setup(hass)
    await device_registry.async_load(hass)
    await entity_registry.async_load(hass)
    hass.config_entries.async_update_entry(entry, data={"host": "127.0.0.1", "port": device.port})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state == ConfigEntryState.LOADED
    state = hass.states.get("light.test_strip")
    assert state is not None
    assert state.state == "on"
    assert state.attributes["brightness"] == 255
    assert hass.services.has_service("luxio", "set_gradient")
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": "light.test_strip", "brightness": 128}, blocking=True
    )
    assert device.state.brightness == 129
    await hass.services.async_call(
        "luxio",
        "set_gradient",
        {"entity_id": "light.test_strip", "colors": ["ff0000", "0000ff"]},
        blocking=True,
    )
    assert len(device.state.gradient.colors) == 2
    coordinator = entry.runtime_data
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert coordinator.client._reader is None
    assert coordinator._reconnect_task is None
