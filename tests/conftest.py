"""A real local protobuf server and a lightweight Home Assistant instance."""

import asyncio
from unittest.mock import patch

import aiohttp
import pytest
from aiohttp import web
from homeassistant import config_entries, loader
from homeassistant.core import HomeAssistant
from homeassistant.helpers import frame

from custom_components.luxio import luxio_pb2 as pb


@pytest.fixture
async def hass(tmp_path):
    hass = HomeAssistant(str(tmp_path))
    frame.async_setup(hass)
    loader.async_setup(hass)
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    await hass.config_entries.async_initialize()
    # Use a loopback-only HTTP session without starting HA's multicast resolver.
    async with aiohttp.ClientSession() as session:
        with (
            patch(
                "custom_components.luxio.config_flow.async_get_clientsession", return_value=session
            ),
            patch(
                "custom_components.luxio.coordinator.async_get_clientsession", return_value=session
            ),
        ):
            yield hass
            await hass.async_stop(force=True)


@pytest.fixture
def entry(hass):
    entry = config_entries.ConfigEntry(
        domain="luxio",
        title="Test strip",
        data={"host": "127.0.0.1", "port": 80},
        unique_id="luxio-test",
        version=1,
        minor_version=1,
        source="user",
        options={},
        discovery_keys={},
        subentries_data=[],
    )
    hass.config_entries._entries[entry.entry_id] = entry
    return entry


@pytest.fixture
async def device():
    class Device:
        def __init__(self):
            self.state = pb.State(
                device_id="luxio-test",
                build=42,
                on=True,
                brightness=256,
                config=pb.Config(name="Test strip", strip_type="WS2805", led_count=60),
                color=pb.Color(red=255),
            )
            self.requests = []
            self.sockets = []
            self.behavior = None
            self.connected = asyncio.Event()

        async def handle(self, request):
            socket = web.WebSocketResponse()
            await socket.prepare(request)
            self.sockets.append(socket)
            self.connected.set()
            async for message in socket:
                command = pb.Request.FromString(message.data)
                self.requests.append(command)
                if self.behavior is not None:
                    await self.behavior(socket, command)
                    continue
                response = pb.Response(id=command.id)
                if command.operation == pb.LIST_COLORS:
                    response.colors.add(id="saved-red", name="Red", color=pb.Color(red=255))
                elif command.operation == pb.LIST_GRADIENTS:
                    response.gradients.add(id="saved-gradient", name="Sunset")
                elif command.operation == pb.LIST_SCRIPTS:
                    response.scripts.add(id="saved-animation", name="Rainbow")
                else:
                    if command.operation == pb.SET_POWER:
                        self.state.on = command.on
                    elif command.operation == pb.SET_BRIGHTNESS:
                        self.state.brightness = command.brightness
                    elif command.operation == pb.SET_COLOR:
                        self.state.color.CopyFrom(command.color)
                        self.state.mode = pb.COLOR
                        self.state.on = True
                    elif command.operation == pb.SET_GRADIENT:
                        self.state.gradient.CopyFrom(command.gradient)
                        self.state.mode = pb.GRADIENT
                        self.state.on = True
                    response.state.CopyFrom(self.state)
                await socket.send_bytes(response.SerializeToString())
            return socket

    device = Device()
    app = web.Application()
    app.router.add_get("/api/ws", device.handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    device.port = site._server.sockets[0].getsockname()[1]
    yield device
    for socket in device.sockets:
        await socket.close()
    await runner.cleanup()
