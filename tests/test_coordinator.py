import asyncio

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ConfigEntryNotReady

from custom_components.luxio.coordinator import LuxioCoordinator


async def test_push_disconnect_reconnect_and_shutdown(hass, entry, device):
    entry._async_set_state(hass, ConfigEntryState.SETUP_IN_PROGRESS, None)
    hass.config_entries.async_update_entry(entry, data={"host": "127.0.0.1", "port": device.port})
    coordinator = LuxioCoordinator(hass, entry, [])
    await coordinator.async_config_entry_first_refresh()
    assert coordinator.data.device_id == "luxio-test"
    assert coordinator.library["color"][0].id == "saved-red"
    coordinator.async_start()
    try:
        await device.sockets[-1].close()
        await asyncio.wait_for(coordinator.client.disconnected.wait(), 1)
        assert not coordinator.last_update_success
        device.connected.clear()
        await asyncio.wait_for(device.connected.wait(), 3)
        async with asyncio.timeout(1):
            while not coordinator.last_update_success:
                await asyncio.sleep(0.01)
        assert len(device.sockets) == 2
        assert coordinator.data.on
    finally:
        await coordinator.async_shutdown()
    assert coordinator._reconnect_task is None
    assert coordinator.client._reader is None


async def test_initial_connection_failure_retries_setup(hass, entry, device):
    entry._async_set_state(hass, ConfigEntryState.SETUP_IN_PROGRESS, None)
    hass.config_entries.async_update_entry(entry, data={"host": "127.0.0.1", "port": device.port})
    device.state.device_id = "wrong-controller"
    coordinator = LuxioCoordinator(hass, entry, [])
    try:
        with pytest.raises(ConfigEntryNotReady):
            await coordinator.async_config_entry_first_refresh()
        assert not coordinator.last_update_success
        assert coordinator.client._reader is None
    finally:
        await coordinator.async_shutdown()
