"""Home Assistant integration for Luxio LED controllers."""

import json
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import HomeAssistant

from .coordinator import LuxioCoordinator

PLATFORMS = [Platform.LIGHT]
type LuxioConfigEntry = ConfigEntry[LuxioCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: LuxioConfigEntry) -> bool:
    """Connect before loading entities, so offline controllers retry setup."""
    contents = await hass.async_add_executor_job(Path(__file__).with_name("presets.json").read_text)
    coordinator = LuxioCoordinator(hass, entry, json.loads(contents))
    try:
        await coordinator.async_config_entry_first_refresh()
        entry.runtime_data = coordinator
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        await coordinator.async_shutdown()
        raise
    coordinator.async_start()

    async def shutdown(event) -> None:
        await coordinator.async_shutdown()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, shutdown))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: LuxioConfigEntry) -> bool:
    if await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_shutdown()
        return True
    return False
