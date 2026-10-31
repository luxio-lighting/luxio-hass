"""Luxio's local protobuf WebSocket API, independent of Home Assistant."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from typing import Any

import aiohttp
from google.protobuf.message import DecodeError
from yarl import URL

from . import luxio_pb2 as pb
from .const import DEFAULT_PORT, MAX_MESSAGE_SIZE, REQUEST_TIMEOUT


class LuxioError(Exception):
    """A failed Luxio command or connection."""


class LuxioClient:
    """One connection with serialized commands and ordered push updates."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        port: int = DEFAULT_PORT,
        device_id: str | None = None,
    ) -> None:
        self.session = session
        self.url = URL.build(scheme="ws", host=host.strip("[]"), port=port, path="/api/ws")
        self.device_id = device_id
        self.state: pb.State | None = None
        self.on_state: Callable[[pb.State], None] | None = None
        self.on_disconnect: Callable[[Exception], None] | None = None
        self.disconnected = asyncio.Event()
        self.disconnected.set()
        self._socket: aiohttp.ClientWebSocketResponse | None = None
        self._reader: asyncio.Task | None = None
        self._pending: dict[int, asyncio.Future] = {}
        self._lock = asyncio.Lock()
        self._request_id = 0

    async def connect(self) -> pb.State:
        """Connect and verify identity before exposing the controller."""
        await self.close()
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                self._socket = await self.session.ws_connect(
                    self.url, heartbeat=30, max_msg_size=MAX_MESSAGE_SIZE, compress=0
                )
            self.disconnected.clear()
            self._reader = asyncio.create_task(self._receive(), name="Luxio WebSocket reader")
            response = await self.request(pb.GET_STATE)
            if not response.HasField("state"):
                raise LuxioError("Luxio did not return its state")
            return response.state
        except BaseException:
            await self.close()
            raise

    async def close(self) -> None:
        """Close and await the reader; never leave requests waiting on unload."""
        if self._reader is not None:
            self._reader.cancel()
            with suppress(asyncio.CancelledError):
                await self._reader
            self._reader = None
        if self._socket is not None:
            await self._socket.close()
            self._socket = None
        self.disconnected.set()

    async def _receive(self) -> None:
        socket = self._socket
        error = LuxioError("Luxio disconnected")
        try:
            async for message in socket:
                if message.type != aiohttp.WSMsgType.BINARY:
                    raise LuxioError("Luxio sent a non-binary WebSocket message")
                response = pb.Response.FromString(message.data)
                pending = self._pending.get(response.id)
                if response.id and pending is None:
                    raise LuxioError("Luxio returned an unexpected request ID")
                if response.HasField("state"):
                    state = response.state
                    if not state.device_id or (
                        self.device_id is not None and state.device_id != self.device_id
                    ):
                        raise LuxioError("Luxio device identity changed")
                    self.device_id = state.device_id
                    self.state = state
                    if self.on_state is not None:
                        self.on_state(state)
                if pending is not None and not pending.done():
                    if response.error:
                        pending.set_exception(LuxioError(response.error))
                    else:
                        pending.set_result(response)
                elif response.error:
                    raise LuxioError(response.error)
        except (aiohttp.ClientError, OSError, DecodeError, LuxioError) as exc:
            error = LuxioError(str(exc))
        finally:
            for pending in self._pending.values():
                if not pending.done():
                    pending.set_exception(error)
            await socket.close()
            self.disconnected.set()
            if self.on_disconnect is not None:
                self.on_disconnect(error)

    async def request(self, operation: int, **fields: Any) -> pb.Response:
        """Send one command; a timeout invalidates the whole connection."""
        socket = self._socket
        async with self._lock:
            if socket is None or socket is not self._socket or socket.closed:
                raise LuxioError("Luxio is not connected")
            self._request_id = self._request_id % 0xFFFFFFFF + 1
            request_id = self._request_id
            payload = pb.Request(id=request_id, operation=operation, **fields).SerializeToString()
            if len(payload) > MAX_MESSAGE_SIZE:
                raise LuxioError("Luxio request exceeds 32 KiB")
            future = asyncio.get_running_loop().create_future()
            self._pending[request_id] = future
            try:
                async with asyncio.timeout(REQUEST_TIMEOUT):
                    await socket.send_bytes(payload)
                    return await future
            except (TimeoutError, aiohttp.ClientError, OSError, asyncio.CancelledError):
                await self.close()
                # A send failure may leave a failed future that was never awaited.
                if future.done() and not future.cancelled():
                    future.exception()
                raise
            finally:
                self._pending.pop(request_id, None)

    async def list_items(self, kind: str) -> list:
        """Read all library pages, including libraries larger than 64 items."""
        operation, collection, offset_field, next_field = {
            "color": (pb.LIST_COLORS, "colors", "color_offset", "next_color_offset"),
            "gradient": (pb.LIST_GRADIENTS, "gradients", "gradient_offset", "next_gradient_offset"),
            "animation": (pb.LIST_SCRIPTS, "scripts", "script_offset", "next_script_offset"),
        }[kind]
        items = []
        offset = 0
        while True:
            response = await self.request(operation, **{offset_field: offset})
            items.extend(getattr(response, collection))
            next_offset = getattr(response, next_field)
            if next_offset == 0:
                return items
            if next_offset <= offset:
                raise LuxioError("Luxio returned an invalid library page offset")
            offset = next_offset
