"""Tests for the button entities."""

import copy
from typing import Any

import pytest
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from tests.conftest import BASE, load_fixture, setup_integration


async def press(hass: HomeAssistant, entity_id: str) -> None:
    await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)


def posts(mock: AiohttpClientMocker) -> list[tuple[str, Any]]:
    return [(str(call[1]), call[2]) for call in mock.mock_calls if call[0] == "POST"]


async def test_ir_signals_become_buttons(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup_integration(hass, aioclient_mock)
    aioclient_mock.post(f"{BASE}/1/signals/signal-2/send", json={})

    for number in (1, 2, 3):
        assert hass.states.get(f"button.ir_appliance_1_signal_{number}") is not None
    await press(hass, "button.ir_appliance_1_signal_2")

    assert posts(aioclient_mock) == [(f"{BASE}/1/signals/signal-2/send", None)]


async def test_learned_signal_on_tv_gets_button(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup_integration(hass, aioclient_mock)
    aioclient_mock.post(f"{BASE}/1/signals/signal-tv-1/send", json={})

    await press(hass, "button.tv_appliance_1_subtitles")

    assert posts(aioclient_mock) == [(f"{BASE}/1/signals/signal-tv-1/send", None)]


async def test_tv_buttons(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    await setup_integration(hass, aioclient_mock)
    aioclient_mock.post(f"{BASE}/1/appliances/appliance-tv-1/tv", json={"input": "t"})

    for name in ("power", "vol_up", "vol_down", "ch_up", "ch_down", "mute"):
        assert hass.states.get(f"button.tv_appliance_1_{name}") is not None
    await press(hass, "button.tv_appliance_1_vol_up")

    assert posts(aioclient_mock) == [
        (f"{BASE}/1/appliances/appliance-tv-1/tv", {"button": "vol-up"})
    ]


async def test_light_buttons(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    await setup_integration(hass, aioclient_mock)
    aioclient_mock.post(f"{BASE}/1/appliances/appliance-light-1/light", json={})

    for name in ("on_100", "night", "bright_up", "bright_down"):
        assert hass.states.get(f"button.light_appliance_1_{name}") is not None
    assert hass.states.get("button.light_appliance_1_on") is None
    assert hass.states.get("button.light_appliance_1_off") is None
    await press(hass, "button.light_appliance_1_night")

    assert posts(aioclient_mock) == [
        (f"{BASE}/1/appliances/appliance-light-1/light", {"button": "night"})
    ]


async def test_light_toggle_only_has_button_and_no_light_entity(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup_integration(hass, aioclient_mock)

    assert hass.states.get("button.light_appliance_2_onoff") is not None
    assert hass.states.get("light.light_appliance_2") is None


async def test_duplicate_and_empty_signal_names(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    raw = copy.deepcopy(load_fixture("appliances")[1])
    raw["signals"] = [
        {"id": "s-a", "name": "Power", "image": "ico_io"},
        {"id": "s-b", "name": "Power", "image": "ico_io"},
        {"id": "s-c", "name": "", "image": "ico_io"},
    ]

    await setup_integration(hass, aioclient_mock, appliances=[raw])

    buttons = [state.entity_id for state in hass.states.async_all("button")]
    assert len(buttons) == 3
    assert len(set(buttons)) == 3


async def test_button_press_failure_raises_translated_error(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup_integration(hass, aioclient_mock)
    aioclient_mock.post(f"{BASE}/1/signals/signal-1/send", exc=TimeoutError())

    with pytest.raises(HomeAssistantError) as excinfo:
        await press(hass, "button.ir_appliance_1_signal_1")

    assert excinfo.value.translation_key == "cannot_connect"
    state = hass.states.get("button.ir_appliance_1_signal_2")
    assert state is not None
    assert state.state == STATE_UNAVAILABLE
