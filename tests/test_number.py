"""Tests for the auto mode temperature offset."""

import copy
from typing import Any

import pytest
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from tests.conftest import BASE, load_fixture, setup_integration

ENTITY = "number.ac_appliance_1_auto_temperature_offset"
AIRCON_URL = f"{BASE}/2/appliances/appliance-ac-1/aircon_settings"


def aircon(**settings: Any) -> dict[str, Any]:
    raw: dict[str, Any] = copy.deepcopy(load_fixture("appliances")[0])
    raw["settings"].update(settings)
    return raw


async def test_offset_in_auto_mode(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup_integration(hass, aioclient_mock, appliances=[aircon(mode="auto", temp="-1.5")])

    state = hass.states.get(ENTITY)
    assert state is not None
    assert float(state.state) == -1.5
    assert state.attributes["min"] == -8
    assert state.attributes["max"] == 8
    assert state.attributes["step"] == 0.5
    assert state.attributes["device_class"] == "temperature_delta"
    assert state.attributes["unit_of_measurement"] == "°C"


@pytest.mark.parametrize(
    "settings", [{"mode": "warm"}, {"mode": "auto", "temp": "0", "button": "power-off"}]
)
async def test_offset_unavailable_outside_auto_or_while_off(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, settings: dict[str, str]
) -> None:
    await setup_integration(hass, aioclient_mock, appliances=[aircon(**settings)])

    state = hass.states.get(ENTITY)
    assert state is not None
    assert state.state == STATE_UNAVAILABLE
    assert state.attributes["min"] == -8
    assert state.attributes["max"] == 8
    assert state.attributes["step"] == 0.5


async def test_offset_set_sends_raw(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup_integration(hass, aioclient_mock, appliances=[aircon(mode="auto", temp="0")])
    aioclient_mock.mock_calls.clear()
    aioclient_mock.post(AIRCON_URL, json=aircon(mode="auto", temp="-1.5"))

    await hass.services.async_call(
        "number", "set_value", {"entity_id": ENTITY, "value": -1.5}, blocking=True
    )

    assert [call[2] for call in aioclient_mock.mock_calls] == [{"temperature": "-1.5"}]
    state = hass.states.get(ENTITY)
    assert state is not None
    assert float(state.state) == -1.5


async def test_offset_not_created_without_relative_mode(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    raw = aircon()
    del raw["aircon"]["range"]["modes"]["auto"]

    await setup_integration(hass, aioclient_mock, appliances=[raw])

    assert hass.states.get(ENTITY) is None


async def test_offset_not_converted_as_absolute_in_fahrenheit_home(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    hass.config.units = US_CUSTOMARY_SYSTEM

    await setup_integration(hass, aioclient_mock, appliances=[aircon(mode="auto", temp="0")])

    state = hass.states.get(ENTITY)
    assert state is not None
    assert float(state.state) == 0


async def test_range_follows_the_current_relative_mode(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    raw = aircon(mode="eco", temp="1")
    raw["aircon"]["range"]["modes"]["eco"] = {
        "temp": ["-2", "-1", "0", "1", "2"],
        "vol": ["auto"],
        "dir": ["auto"],
        "dirh": ["auto"],
    }

    await setup_integration(hass, aioclient_mock, appliances=[raw])

    state = hass.states.get(ENTITY)
    assert state is not None
    assert (state.attributes["min"], state.attributes["max"], state.attributes["step"]) == (
        -2,
        2,
        1,
    )
    assert float(state.state) == 1
