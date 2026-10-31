"""Luxio lights, effects, and automation actions."""

from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    ATTR_RGBW_COLOR,
    ATTR_RGBWW_COLOR,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_platform
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import LuxioConfigEntry
from . import luxio_pb2 as pb
from .client import LuxioError
from .const import DOMAIN, MAX_KELVIN, MIN_KELVIN
from .coordinator import LuxioCoordinator


async def async_setup_entry(
    hass: HomeAssistant, entry: LuxioConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([LuxioLight(entry.runtime_data)])
    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        "set_gradient",
        {
            vol.Required("colors"): vol.All(
                [vol.Match(r"^#?[0-9a-fA-F]{6}$")], vol.Length(min=2, max=8)
            )
        },
        "async_set_gradient",
    )
    platform.async_register_entity_service(
        "set_saved_item",
        {
            vol.Required("kind"): vol.In(["color", "gradient", "animation"]),
            vol.Required("item_id"): vol.All(str, vol.Length(min=1)),
        },
        "async_set_saved_item",
    )
    platform.async_register_entity_service(
        "set_preset",
        {
            vol.Required("kind"): vol.In(["color", "gradient", "animation"]),
            vol.Required("preset_id"): vol.All(str, vol.Length(min=1)),
        },
        "async_set_preset",
    )
    platform.async_register_entity_service("refresh_library", {}, "async_refresh_library")


class LuxioLight(CoordinatorEntity[LuxioCoordinator], LightEntity):
    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_min_color_temp_kelvin = MIN_KELVIN
    _attr_max_color_temp_kelvin = MAX_KELVIN

    def __init__(self, coordinator: LuxioCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = coordinator.data.device_id

    @property
    def device_info(self) -> DeviceInfo:
        state = self.coordinator.data
        return DeviceInfo(
            identifiers={(DOMAIN, state.device_id)},
            name=state.config.name or "Luxio",
            manufacturer="Luxio",
            model=f"{state.config.strip_type} LED controller",
            sw_version=str(state.build),
        )

    @property
    def is_on(self) -> bool:
        return self.coordinator.data.on

    @property
    def brightness(self) -> int:
        return max(1, min(255, round(self.coordinator.data.brightness * 255 / 256)))

    @property
    def supported_color_modes(self) -> set[ColorMode]:
        strip = self.coordinator.data.config.strip_type
        if strip == "WS2805":
            return {ColorMode.RGBWW, ColorMode.COLOR_TEMP}
        if strip in ("WS2814", "SK6812"):
            return {ColorMode.RGBW}
        return {ColorMode.RGB}

    @property
    def color_mode(self) -> ColorMode:
        state = self.coordinator.data
        color = state.color
        if state.config.strip_type == "WS2805":
            if (
                state.mode == pb.COLOR
                and not (color.red or color.green or color.blue)
                and color.warm_white + color.cool_white > 0
            ):
                return ColorMode.COLOR_TEMP
            return ColorMode.RGBWW
        if state.config.strip_type in ("WS2814", "SK6812"):
            return ColorMode.RGBW
        return ColorMode.RGB

    @property
    def rgb_color(self) -> tuple[int, int, int] | None:
        state = self.coordinator.data
        if state.mode == pb.ANIMATION:
            return None
        color = state.gradient.colors[0] if state.gradient.colors else state.color
        return color.red, color.green, color.blue

    @property
    def rgbw_color(self) -> tuple[int, int, int, int] | None:
        state = self.coordinator.data
        if state.mode == pb.ANIMATION:
            return None
        color = state.gradient.colors[0] if state.gradient.colors else state.color
        return color.red, color.green, color.blue, color.white

    @property
    def rgbww_color(self) -> tuple[int, int, int, int, int] | None:
        state = self.coordinator.data
        if state.mode == pb.ANIMATION:
            return None
        color = state.gradient.colors[0] if state.gradient.colors else state.color
        # Home Assistant orders white channels cold, then warm.
        return color.red, color.green, color.blue, color.cool_white, color.warm_white

    @property
    def color_temp_kelvin(self) -> int | None:
        color = self.coordinator.data.color
        total = color.warm_white + color.cool_white
        if self.color_mode != ColorMode.COLOR_TEMP or not total:
            return None
        return round(MIN_KELVIN + (MAX_KELVIN - MIN_KELVIN) * color.cool_white / total)

    @property
    def effects(self) -> dict[str, dict]:
        effects = {
            f"{preset['kind'].capitalize()}: {preset['name']}": preset
            for preset in self.coordinator.presets
        }
        for kind, items in self.coordinator.library.items():
            for item in items:
                effects[f"Saved {kind}: {item.name} [{item.id}]"] = {
                    "kind": kind,
                    "id": item.id,
                    "saved": True,
                }
        return effects

    @property
    def effect_list(self) -> list[str]:
        return ["None", *self.effects]

    @property
    def effect(self) -> str | None:
        state = self.coordinator.data
        for label, item in self.effects.items():
            if item.get("saved"):
                active_id = {
                    "color": state.active_color_id,
                    "gradient": state.active_gradient_id,
                    "animation": state.active_script_id,
                }[item["kind"]]
                if active_id and active_id == item["id"]:
                    return label
            elif item["kind"] == "color" and state.mode == pb.COLOR:
                if not state.active_color_id and state.color == pb.Color(**item["color"]):
                    return label
            elif item["kind"] == "gradient" and state.mode == pb.GRADIENT:
                if not state.active_gradient_id and list(state.gradient.colors) == [
                    pb.Color(**color) for color in item["colors"]
                ]:
                    return label
            elif item["kind"] == "animation" and state.mode == pb.ANIMATION:
                if not state.active_script_id and state.script_name == item["name"]:
                    return label
        return "None" if state.mode == pb.COLOR else None

    @property
    def extra_state_attributes(self) -> dict:
        state = self.coordinator.data
        return {
            "luxio_mode": {
                pb.COLOR: "color",
                pb.GRADIENT: "gradient",
                pb.ANIMATION: "animation",
            }.get(state.mode, "unknown"),
            "led_count": state.config.led_count,
            "active_color_id": state.active_color_id or None,
            "active_gradient_id": state.active_gradient_id or None,
            "active_animation_id": state.active_script_id or None,
            "animation_name": state.script_name or None,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        if kwargs.get(ATTR_BRIGHTNESS) == 0:
            await self.async_turn_off()
            return
        commands: list[tuple[int, dict]] = []
        if ATTR_BRIGHTNESS in kwargs:
            brightness = max(1, min(256, round(kwargs[ATTR_BRIGHTNESS] * 256 / 255)))
            commands.append((pb.SET_BRIGHTNESS, {"brightness": brightness}))
        if ATTR_EFFECT in kwargs:
            effect = kwargs[ATTR_EFFECT]
            if effect == "None":
                color = self.coordinator.data.color
                commands.append((pb.SET_COLOR, {"color": color}))
            elif (item := self.effects.get(effect)) is None:
                raise ServiceValidationError(f"Unknown Luxio effect: {effect}")
            elif item.get("saved"):
                operation, field = {
                    "color": (pb.RUN_COLOR, "color_id"),
                    "gradient": (pb.RUN_GRADIENT, "gradient_id"),
                    "animation": (pb.RUN_SCRIPT, "script_id"),
                }[item["kind"]]
                commands.append((operation, {field: item["id"]}))
            elif item["kind"] == "color":
                commands.append((pb.SET_COLOR, {"color": item["color"]}))
            elif item["kind"] == "gradient":
                commands.append((pb.SET_GRADIENT, {"gradient": {"colors": item["colors"]}}))
            else:
                commands.append(
                    (
                        pb.SET_SCRIPT,
                        {
                            "script": {
                                "name": item["name"],
                                "source": item["source"],
                                "mode": pb.ANIMATION,
                            }
                        },
                    )
                )
        elif ATTR_COLOR_TEMP_KELVIN in kwargs:
            if ColorMode.COLOR_TEMP not in self.supported_color_modes:
                raise ServiceValidationError("This strip does not have tunable white channels")
            kelvin = max(MIN_KELVIN, min(MAX_KELVIN, kwargs[ATTR_COLOR_TEMP_KELVIN]))
            cool = round(255 * (kelvin - MIN_KELVIN) / (MAX_KELVIN - MIN_KELVIN))
            commands.append(
                (pb.SET_COLOR, {"color": {"cool_white": cool, "warm_white": 255 - cool}})
            )
        elif ATTR_RGBWW_COLOR in kwargs:
            if ColorMode.RGBWW not in self.supported_color_modes:
                raise ServiceValidationError("This strip does not have RGBWW channels")
            red, green, blue, cool, warm = kwargs[ATTR_RGBWW_COLOR]
            commands.append(
                (
                    pb.SET_COLOR,
                    {
                        "color": {
                            "red": red,
                            "green": green,
                            "blue": blue,
                            "cool_white": cool,
                            "warm_white": warm,
                        }
                    },
                )
            )
        elif ATTR_RGBW_COLOR in kwargs:
            if ColorMode.RGBW not in self.supported_color_modes:
                raise ServiceValidationError("This strip does not have RGBW channels")
            red, green, blue, white = kwargs[ATTR_RGBW_COLOR]
            commands.append(
                (
                    pb.SET_COLOR,
                    {"color": {"red": red, "green": green, "blue": blue, "white": white}},
                )
            )
        elif ATTR_RGB_COLOR in kwargs:
            red, green, blue = kwargs[ATTR_RGB_COLOR]
            commands.append((pb.SET_COLOR, {"color": {"red": red, "green": green, "blue": blue}}))
        commands.append((pb.SET_POWER, {"on": True}))
        try:
            async with self.coordinator.command_lock:
                for operation, fields in commands:
                    await self.coordinator.client.request(operation, **fields)
        except (LuxioError, aiohttp.ClientError, OSError, TimeoutError) as exc:
            raise HomeAssistantError(str(exc)) from exc

    async def async_turn_off(self, **kwargs: Any) -> None:
        try:
            async with self.coordinator.command_lock:
                await self.coordinator.client.request(pb.SET_POWER, on=False)
        except (LuxioError, aiohttp.ClientError, OSError, TimeoutError) as exc:
            raise HomeAssistantError(str(exc)) from exc

    async def async_set_gradient(self, colors: list[str]) -> None:
        stops = []
        for value in colors:
            value = value.removeprefix("#")
            stops.append(
                {
                    "red": int(value[:2], 16),
                    "green": int(value[2:4], 16),
                    "blue": int(value[4:], 16),
                }
            )
        try:
            async with self.coordinator.command_lock:
                await self.coordinator.client.request(pb.SET_GRADIENT, gradient={"colors": stops})
        except (LuxioError, aiohttp.ClientError, OSError, TimeoutError) as exc:
            raise HomeAssistantError(str(exc)) from exc

    async def async_set_saved_item(self, kind: str, item_id: str) -> None:
        operation, field = {
            "color": (pb.RUN_COLOR, "color_id"),
            "gradient": (pb.RUN_GRADIENT, "gradient_id"),
            "animation": (pb.RUN_SCRIPT, "script_id"),
        }[kind]
        try:
            async with self.coordinator.command_lock:
                await self.coordinator.client.request(operation, **{field: item_id})
        except (LuxioError, aiohttp.ClientError, OSError, TimeoutError) as exc:
            raise HomeAssistantError(str(exc)) from exc

    async def async_set_preset(self, kind: str, preset_id: str) -> None:
        for label, item in self.effects.items():
            if not item.get("saved") and item["kind"] == kind and item["id"] == preset_id:
                await self.async_turn_on(effect=label)
                return
        raise ServiceValidationError(f"Unknown Luxio {kind} preset: {preset_id}")

    async def async_refresh_library(self) -> None:
        try:
            await self.coordinator.async_refresh_library()
        except (LuxioError, aiohttp.ClientError, OSError, TimeoutError) as exc:
            raise HomeAssistantError(str(exc)) from exc
