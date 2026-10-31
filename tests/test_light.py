import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.light import ColorMode
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.luxio import luxio_pb2 as pb
from custom_components.luxio.client import LuxioError
from custom_components.luxio.coordinator import LuxioCoordinator
from custom_components.luxio.light import LuxioLight


@pytest.fixture
async def light(hass, entry):
    presets = json.loads(Path("custom_components/luxio/presets.json").read_text())
    coordinator = LuxioCoordinator(hass, entry, presets)
    coordinator.data = pb.State(
        device_id="luxio-test",
        on=True,
        brightness=256,
        config=pb.Config(name="Strip", strip_type="WS2805", led_count=60),
        color=pb.Color(red=255),
    )
    coordinator.client.request = AsyncMock(return_value=pb.Response())
    yield LuxioLight(coordinator)
    await coordinator.async_shutdown()


@pytest.mark.parametrize(
    "strip,modes",
    [
        ("WS2805", {ColorMode.RGBWW, ColorMode.COLOR_TEMP}),
        ("WS2814", {ColorMode.RGBW}),
        ("SK6812", {ColorMode.RGBW}),
        ("WS2812", {ColorMode.RGB}),
    ],
)
async def test_strip_capabilities(light, strip, modes):
    light.coordinator.data.config.strip_type = strip
    assert light.supported_color_modes == modes
    assert light.color_mode in modes


async def test_brightness_and_power(light):
    request = light.coordinator.client.request
    assert light.brightness == 255
    await light.async_turn_on(brightness=255)
    assert request.call_args_list[0].args == (pb.SET_BRIGHTNESS,)
    assert request.call_args_list[0].kwargs == {"brightness": 256}
    request.assert_awaited_with(pb.SET_POWER, on=True)
    request.reset_mock()
    await light.async_turn_on(brightness=0)
    request.assert_awaited_once_with(pb.SET_POWER, on=False)
    request.reset_mock()
    await light.async_turn_on(brightness=1)
    assert request.call_args_list[0].kwargs == {"brightness": 1}
    assert all(call.args != (pb.SET_COLOR,) for call in request.call_args_list)


async def test_rgbww_channel_order_and_kelvin(light):
    request = light.coordinator.client.request
    await light.async_turn_on(rgbww_color=(1, 2, 3, 4, 5))
    assert request.call_args_list[0].kwargs["color"] == {
        "red": 1,
        "green": 2,
        "blue": 3,
        "cool_white": 4,
        "warm_white": 5,
    }
    light.coordinator.data.color.CopyFrom(
        pb.Color(red=1, green=2, blue=3, cool_white=4, warm_white=5)
    )
    assert light.rgbww_color == (1, 2, 3, 4, 5)
    for kelvin, warm, cool in ((2700, 255, 0), (6500, 0, 255), (4600, 127, 128)):
        request.reset_mock()
        await light.async_turn_on(color_temp_kelvin=kelvin)
        color = request.call_args_list[0].kwargs["color"]
        assert color == {"warm_white": warm, "cool_white": cool}
        light.coordinator.data.color.CopyFrom(pb.Color(**color))
        assert light.color_mode == ColorMode.COLOR_TEMP
        assert abs(light.color_temp_kelvin - kelvin) < 10


async def test_rgbw_and_rgb_clear_other_channels(light):
    light.coordinator.data.config.strip_type = "SK6812"
    request = light.coordinator.client.request
    await light.async_turn_on(rgbw_color=(10, 20, 30, 40))
    assert request.call_args_list[0].kwargs == {
        "color": {"red": 10, "green": 20, "blue": 30, "white": 40}
    }
    request.reset_mock()
    await light.async_turn_on(rgb_color=(255, 128, 0))
    assert request.call_args_list[0].kwargs == {"color": {"red": 255, "green": 128, "blue": 0}}
    with pytest.raises(ServiceValidationError):
        await light.async_turn_on(color_temp_kelvin=3000)


async def test_presets_and_saved_effects(light):
    request = light.coordinator.client.request
    assert len(light.effect_list) == 59
    assert light.effect == "Color: Ruby"
    for preset in light.coordinator.presets:
        request.reset_mock()
        await light.async_set_preset(preset["kind"], preset["id"])
        operation, fields = request.call_args_list[0].args[0], request.call_args_list[0].kwargs
        assert (
            operation
            == {"color": pb.SET_COLOR, "gradient": pb.SET_GRADIENT, "animation": pb.SET_SCRIPT}[
                preset["kind"]
            ]
        )
        # Every bundled preset must fit the firmware's wire limit.
        assert len(pb.Request(id=1, operation=operation, **fields).SerializeToString()) <= 32768
    light.coordinator.library = {
        "animation": [pb.Script(id="a", name="Same"), pb.Script(id="b", name="Same")]
    }
    assert "Saved animation: Same [a]" in light.effect_list
    assert "Saved animation: Same [b]" in light.effect_list
    request.reset_mock()
    await light.async_turn_on(effect="Saved animation: Same [b]")
    assert request.call_args_list[0].kwargs == {"script_id": "b"}
    light.coordinator.data.mode = pb.ANIMATION
    light.coordinator.data.active_script_id = "b"
    assert light.effect == "Saved animation: Same [b]"
    assert light.rgbww_color is None


async def test_gradient_and_invalid_effect(light):
    request = light.coordinator.client.request
    await light.async_set_gradient(["#ff0000", "00FF00", "0000ff"])
    request.assert_awaited_once_with(
        pb.SET_GRADIENT,
        gradient={
            "colors": [
                {"red": 255, "green": 0, "blue": 0},
                {"red": 0, "green": 255, "blue": 0},
                {"red": 0, "green": 0, "blue": 255},
            ]
        },
    )
    request.reset_mock()
    with pytest.raises(ServiceValidationError):
        await light.async_turn_on(brightness=128, effect="missing")
    request.assert_not_awaited()
    request.side_effect = LuxioError("offline")
    with pytest.raises(HomeAssistantError, match="offline"):
        await light.async_turn_off()


async def test_commands_do_not_interleave(light):
    commands = []

    async def request(operation, **kwargs):
        commands.append((operation, kwargs))
        await asyncio.sleep(0)

    light.coordinator.client.request = request
    await asyncio.gather(light.async_turn_on(brightness=128), light.async_turn_off())
    assert [operation for operation, _ in commands] == [
        pb.SET_BRIGHTNESS,
        pb.SET_POWER,
        pb.SET_POWER,
    ]
    assert commands[-1][1] == {"on": False}
