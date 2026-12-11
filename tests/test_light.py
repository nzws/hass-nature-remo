"""Tests for the light entity."""

import copy
from typing import Any

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from tests.conftest import BASE, all_appliances, mock_api, setup_integration

ENTITY = "light.light_appliance_1"
LIGHT_URL = f"{BASE}/1/appliances/appliance-light-1/light"


def state(hass: HomeAssistant) -> str:
    found = hass.states.get(ENTITY)
    assert found is not None
    return found.state


def sent(mock: AiohttpClientMocker) -> list[Any]:
    return [call[2] for call in mock.mock_calls if str(call[1]) == LIGHT_URL]


async def call(hass: HomeAssistant, service: str) -> None:
    await hass.services.async_call("light", service, {"entity_id": ENTITY}, blocking=True)


async def test_light_with_on_off(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    await setup_integration(hass, aioclient_mock)

    found = hass.states.get(ENTITY)
    assert found is not None
    assert found.state == STATE_OFF
    assert found.attributes["supported_color_modes"] == ["onoff"]
    assert found.attributes["assumed_state"] is True


async def test_turn_on_updates_state_immediately(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup_integration(hass, aioclient_mock)
    aioclient_mock.mock_calls.clear()
    aioclient_mock.post(LIGHT_URL, json={})

    await call(hass, "turn_on")

    assert sent(aioclient_mock) == [{"button": "on"}]
    assert state(hass) == STATE_ON

    await call(hass, "turn_off")
    assert sent(aioclient_mock)[-1] == {"button": "off"}
    assert state(hass) == STATE_OFF


async def test_two_toggles_within_interval_send_on_then_off(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup_integration(hass, aioclient_mock)
    aioclient_mock.mock_calls.clear()
    aioclient_mock.post(LIGHT_URL, json={})

    await call(hass, "toggle")
    await call(hass, "toggle")

    assert sent(aioclient_mock) == [{"button": "on"}, {"button": "off"}]


async def test_state_reconciled_by_poll(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = await setup_integration(hass, aioclient_mock)
    appliances = copy.deepcopy(all_appliances())
    light = next(a for a in appliances if a["id"] == "appliance-light-1")
    light["light"]["state"]["power"] = "on"

    mock_api(aioclient_mock, appliances=appliances)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert state(hass) == STATE_ON


async def test_light_that_loses_its_power_buttons_becomes_unavailable(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = await setup_integration(hass, aioclient_mock)
    appliances = copy.deepcopy(all_appliances())
    light = next(a for a in appliances if a["id"] == "appliance-light-1")
    light["light"]["buttons"] = [{"name": "onoff", "image": "ico_io", "label": "onoff"}]

    mock_api(aioclient_mock, appliances=appliances)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert state(hass) == STATE_UNAVAILABLE
