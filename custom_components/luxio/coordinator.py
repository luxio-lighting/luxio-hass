"""Push state updates and reconnect a Luxio controller."""

import asyncio
import logging
from contextlib import suppress

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import luxio_pb2 as pb
from .client import LuxioClient, LuxioError
from .const import DOMAIN

LOGGER = logging.getLogger(__name__)


class LuxioCoordinator(DataUpdateCoordinator[pb.State]):
    """Maintain a local push connection and the device's saved library."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, presets: list[dict]) -> None:
        super().__init__(hass, LOGGER, name=DOMAIN, config_entry=entry)
        self.client = LuxioClient(
            async_get_clientsession(hass), entry.data["host"], entry.data["port"], entry.unique_id
        )
        self.presets = presets
        self.library: dict[str, list] = {}
        self.client.on_state = self.async_set_updated_data
        self.client.on_disconnect = self._disconnected
        self._reconnect_task: asyncio.Task | None = None
        self._stopping = False
        # Keep multi-command light changes from interleaving with other actions.
        self.command_lock = asyncio.Lock()

    async def _async_update_data(self) -> pb.State:
        try:
            state = await self.client.connect()
            await self.async_refresh_library()
            return self.client.state or state
        except (LuxioError, aiohttp.ClientError, OSError, TimeoutError) as exc:
            await self.client.close()
            raise UpdateFailed(str(exc)) from exc

    async def async_refresh_library(self) -> None:
        library = {}
        for kind in ("color", "gradient", "animation"):
            library[kind] = await self.client.list_items(kind)
        self.library = library
        if self.client.state is not None:
            self.async_set_updated_data(self.client.state)

    @callback
    def _disconnected(self, error: Exception) -> None:
        if not self._stopping:
            self.async_set_update_error(UpdateFailed(str(error)))

    @callback
    def async_start(self) -> None:
        self._reconnect_task = self.hass.async_create_background_task(
            self._reconnect(), "Luxio reconnect"
        )

    async def _reconnect(self) -> None:
        delay = 1
        while True:
            await self.client.disconnected.wait()
            await asyncio.sleep(delay)
            await self.async_refresh()
            delay = 1 if self.last_update_success else min(delay * 2, 30)

    async def async_shutdown(self) -> None:
        self._stopping = True
        if self._reconnect_task is not None:
            self._reconnect_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._reconnect_task
            self._reconnect_task = None
        await self.client.close()
        await super().async_shutdown()
