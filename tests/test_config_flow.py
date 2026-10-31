from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from custom_components.luxio import luxio_pb2 as pb
from custom_components.luxio.config_flow import LuxioConfigFlow


@pytest.fixture
def flow(hass):
    flow = LuxioConfigFlow()
    flow.hass = hass
    flow.handler = "luxio"
    flow.context = {"source": "user"}
    return flow


async def test_user_connect(flow, device):
    result = await flow.async_step_user({"host": "127.0.0.1", "port": device.port})
    assert result["type"] == "create_entry"
    assert result["title"] == "Test strip"
    assert result["data"] == {"host": "127.0.0.1", "port": device.port}
    assert flow.unique_id == "luxio-test"


async def test_cannot_connect_and_retry(flow, device):
    with patch("custom_components.luxio.config_flow.LuxioClient.connect", side_effect=OSError):
        result = await flow.async_step_user({"host": "127.0.0.1", "port": device.port})
    assert result["errors"] == {"base": "cannot_connect"}
    result = await flow.async_step_user({"host": "127.0.0.1", "port": device.port})
    assert result["type"] == "create_entry"


async def test_discovery_confirms_identity(flow, device):
    flow.context = {"source": "zeroconf"}
    info = ZeroconfServiceInfo(
        ip_address="127.0.0.1",
        ip_addresses=["127.0.0.1"],
        hostname="luxio.local.",
        name="Luxio._luxio._tcp.local.",
        port=device.port,
        type="_luxio._tcp.local.",
        properties={"id": "luxio-test", "name": "Test strip"},
    )
    result = await flow.async_step_zeroconf(info)
    assert result["step_id"] == "confirm"
    assert not device.requests
    result = await flow.async_step_confirm({})
    assert result["type"] == "create_entry"


async def test_duplicate_updates_address(flow, hass, entry, device):
    hass.config_entries._entries[entry.entry_id] = entry
    with pytest.raises(AbortFlow) as error:
        await flow.async_step_user({"host": "127.0.0.1", "port": device.port})
    assert error.value.reason == "already_configured"
    assert entry.data["port"] == device.port


async def test_reconfigure_rejects_different_device(flow, hass, entry, device):
    hass.config_entries._entries[entry.entry_id] = entry
    flow.context = {"source": "reconfigure", "entry_id": entry.entry_id}
    device.state.device_id = "other-device"
    with pytest.raises(AbortFlow) as error:
        await flow.async_step_reconfigure({"host": "127.0.0.1", "port": device.port})
    assert error.value.reason == "unique_id_mismatch"
    assert entry.data["port"] == 80


async def test_reconfigure_same_device(flow, hass, entry, device):
    hass.config_entries._entries[entry.entry_id] = entry
    flow.context = {"source": "reconfigure", "entry_id": entry.entry_id}
    with patch.object(hass.config_entries, "async_reload", new=AsyncMock()):
        result = await flow.async_step_reconfigure({"host": "127.0.0.1", "port": device.port})
        await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["port"] == device.port


async def test_discovery_wrong_device(flow, device):
    await flow.async_set_unique_id("expected-device")
    flow._discovered = {"host": "127.0.0.1", "port": device.port}
    result = await flow.async_step_confirm({})
    assert result["errors"] == {"base": "cannot_connect"}


async def test_missing_state(flow, device):
    async def empty(socket, request):
        await socket.send_bytes(pb.Response(id=request.id).SerializeToString())

    device.behavior = empty
    result = await flow.async_step_user({"host": "127.0.0.1", "port": device.port})
    assert result["errors"] == {"base": "cannot_connect"}
