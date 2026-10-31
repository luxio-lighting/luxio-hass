import asyncio

import aiohttp
import pytest

from custom_components.luxio import client as client_module
from custom_components.luxio import luxio_pb2 as pb
from custom_components.luxio.client import LuxioClient, LuxioError


async def test_connect_push_and_commands(device):
    async with aiohttp.ClientSession() as session:
        client = LuxioClient(session, "127.0.0.1", device.port)
        updates = []
        pushed = asyncio.Event()

        def update(state):
            updates.append(state)
            pushed.set()

        client.on_state = update
        try:
            state = await client.connect()
            assert state.device_id == "luxio-test"
            assert state.brightness == 256
            await client.request(pb.SET_POWER, on=False)
            assert client.state.on is False
            pushed.clear()
            device.state.brightness = 128
            await device.sockets[-1].send_bytes(pb.Response(state=device.state).SerializeToString())
            await asyncio.wait_for(pushed.wait(), 1)
            assert updates[-1].brightness == 128
            assert [request.id for request in device.requests] == [1, 2]
        finally:
            await client.close()
        assert client.disconnected.is_set()
        assert not client._pending


async def test_wrong_identity_rejected(device):
    async with aiohttp.ClientSession() as session:
        client = LuxioClient(session, "127.0.0.1", device.port, "another-device")
        with pytest.raises(LuxioError, match="identity"):
            await client.connect()
        assert client.disconnected.is_set()
        assert client._reader is None


@pytest.mark.parametrize(
    "kind,field,offset_field,next_field,operation",
    [
        ("color", "colors", "color_offset", "next_color_offset", pb.LIST_COLORS),
        ("gradient", "gradients", "gradient_offset", "next_gradient_offset", pb.LIST_GRADIENTS),
        ("animation", "scripts", "script_offset", "next_script_offset", pb.LIST_SCRIPTS),
    ],
)
async def test_library_pagination(device, kind, field, offset_field, next_field, operation):
    async with aiohttp.ClientSession() as session:
        client = LuxioClient(session, "127.0.0.1", device.port)
        await client.connect()

        async def pages(socket, request):
            assert request.operation == operation
            offset = getattr(request, offset_field)
            response = pb.Response(id=request.id)
            for index in range(offset, min(offset + 64, 70)):
                getattr(response, field).add(id=str(index), name=f"Item {index}")
            setattr(response, next_field, 64 if offset == 0 else 0)
            await socket.send_bytes(response.SerializeToString())

        device.behavior = pages
        try:
            items = await client.list_items(kind)
            assert len(items) == 70
            assert items[-1].id == "69"
            assert getattr(device.requests[-1], offset_field) == 64
        finally:
            await client.close()


@pytest.mark.parametrize("failure", ["text", "malformed", "id", "identity", "closed"])
async def test_bad_responses_disconnect_and_fail_pending(device, failure):
    async with aiohttp.ClientSession() as session:
        client = LuxioClient(session, "127.0.0.1", device.port)
        await client.connect()

        async def bad_response(socket, request):
            if failure == "text":
                await socket.send_str("invalid")
            elif failure == "malformed":
                await socket.send_bytes(b"\xff")
            elif failure == "id":
                await socket.send_bytes(pb.Response(id=request.id + 1).SerializeToString())
            elif failure == "identity":
                await socket.send_bytes(
                    pb.Response(
                        id=request.id, state=pb.State(device_id="another-device")
                    ).SerializeToString()
                )
            else:
                await socket.close()

        device.behavior = bad_response
        try:
            with pytest.raises(LuxioError):
                await asyncio.wait_for(client.request(pb.GET_STATE), 1)
            await asyncio.wait_for(client.disconnected.wait(), 1)
        finally:
            await client.close()


async def test_command_error_keeps_connection(device):
    async with aiohttp.ClientSession() as session:
        client = LuxioClient(session, "127.0.0.1", device.port)
        await client.connect()

        async def error_response(socket, request):
            await socket.send_bytes(
                pb.Response(id=request.id, error="Missing color").SerializeToString()
            )

        device.behavior = error_response
        try:
            with pytest.raises(LuxioError, match="Missing color"):
                await client.request(pb.RUN_COLOR, color_id="missing")
            assert not client.disconnected.is_set()
            device.behavior = None
            assert (await client.request(pb.GET_STATE)).state.device_id == "luxio-test"
        finally:
            await client.close()


async def test_timeout_closes_socket(device, monkeypatch):
    async with aiohttp.ClientSession() as session:
        client = LuxioClient(session, "127.0.0.1", device.port)
        await client.connect()

        async def no_response(socket, request):
            pass

        device.behavior = no_response
        monkeypatch.setattr(client_module, "REQUEST_TIMEOUT", 0.02)
        with pytest.raises(TimeoutError):
            await client.request(pb.GET_STATE)
        assert client.disconnected.is_set()
        assert client._reader is None
        assert not client._pending


async def test_cancel_and_oversized_payload(device):
    async with aiohttp.ClientSession() as session:
        client = LuxioClient(session, "127.0.0.1", device.port)
        await client.connect()
        with pytest.raises(LuxioError, match="32 KiB"):
            await client.request(pb.SET_SCRIPT, script={"source": "x" * 32768})
        assert not client._pending
        received = asyncio.Event()

        async def no_response(socket, request):
            received.set()

        device.behavior = no_response
        task = asyncio.create_task(client.request(pb.GET_STATE))
        await received.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert client.disconnected.is_set()
        assert client._reader is None
        assert not client._pending
