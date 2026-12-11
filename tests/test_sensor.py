"""Tests for the Remo sensors and device handling."""

import copy
from typing import Any

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.nature_remo_cloud.const import DOMAIN
from tests.conftest import DEVICES_URL, load_fixture, mock_api, setup_integration


def devices_with_events(**events: dict[str, Any]) -> list[dict[str, Any]]:
    devices: list[dict[str, Any]] = copy.deepcopy(load_fixture("devices"))
    devices[0]["newest_events"].update(events)
    return devices


async def test_sensor_states(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    events = load_fixture("devices")[0]["newest_events"]

    await setup_integration(hass, aioclient_mock)

    temperature = hass.states.get("sensor.remo_1_temperature")
    assert temperature is not None
    assert float(temperature.state) == events["te"]["val"]
    assert temperature.attributes["device_class"] == "temperature"
    assert temperature.attributes["unit_of_measurement"] == "°C"
    assert temperature.attributes["state_class"] == "measurement"
    humidity = hass.states.get("sensor.remo_1_humidity")
    assert humidity is not None
    assert float(humidity.state) == events["hu"]["val"]
    assert humidity.attributes["unit_of_measurement"] == "%"
    assert hass.states.get("sensor.remo_2_temperature") is not None
    assert hass.states.get("sensor.remo_2_humidity") is None
    assert hass.states.get("sensor.remo_1_illuminance") is None
    assert hass.states.get("sensor.remo_1_last_motion") is None


async def test_device_registry(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, device_registry: dr.DeviceRegistry
) -> None:
    entry = await setup_integration(hass, aioclient_mock)

    device = device_registry.async_get_device_by_identifier((DOMAIN, "device-1"), entry.entry_id)
    assert device is not None
    assert device.name == "Remo 1"
    assert device.manufacturer == "Nature"
    assert device.sw_version == "Nature-2W3/2.2.0"
    assert device.serial_number == "SERIAL0001"


async def test_unique_ids(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, entity_registry: er.EntityRegistry
) -> None:
    await setup_integration(hass, aioclient_mock)

    entry = entity_registry.async_get("sensor.remo_1_temperature")
    assert entry is not None
    assert entry.unique_id == "device-1_temperature"


async def test_illuminance_and_last_motion(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    devices = devices_with_events(
        il={"val": 120, "created_at": "2026-12-11T10:00:00Z"},
        mo={"val": 1, "created_at": "2026-12-11T09:30:00Z"},
    )

    await setup_integration(hass, aioclient_mock, devices=devices)

    illuminance = hass.states.get("sensor.remo_1_illuminance")
    assert illuminance is not None
    assert float(illuminance.state) == 120
    assert "device_class" not in illuminance.attributes
    assert "unit_of_measurement" not in illuminance.attributes
    assert illuminance.attributes["state_class"] == "measurement"
    motion = hass.states.get("sensor.remo_1_last_motion")
    assert motion is not None
    assert motion.state == "2026-12-11T09:30:00+00:00"
    assert motion.attributes["device_class"] == "timestamp"


async def test_sensor_added_when_value_appears(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = await setup_integration(hass, aioclient_mock)
    assert hass.states.get("sensor.remo_1_illuminance") is None

    mock_api(
        aioclient_mock,
        devices=devices_with_events(il={"val": 80, "created_at": "2026-12-11T10:00:00Z"}),
    )
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    illuminance = hass.states.get("sensor.remo_1_illuminance")
    assert illuminance is not None
    assert float(illuminance.state) == 80
    assert entry.state.name == "LOADED"


async def test_device_added_and_removed_without_reload(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, device_registry: dr.DeviceRegistry
) -> None:
    devices = load_fixture("devices")
    entry = await setup_integration(hass, aioclient_mock, devices=devices[:1])
    assert hass.states.get("sensor.remo_2_temperature") is None

    mock_api(aioclient_mock, devices=devices)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.remo_2_temperature") is not None

    mock_api(aioclient_mock, devices=devices[:1])
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert (
        device_registry.async_get_device_by_identifier((DOMAIN, "device-2"), entry.entry_id) is None
    )
    assert hass.states.get("sensor.remo_2_temperature") is None
    assert (
        device_registry.async_get_device_by_identifier((DOMAIN, "device-1"), entry.entry_id)
        is not None
    )


async def test_failed_poll_removes_nothing(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, device_registry: dr.DeviceRegistry
) -> None:
    entry = await setup_integration(hass, aioclient_mock)

    aioclient_mock.clear_requests()
    aioclient_mock.get(DEVICES_URL, status=500)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert (
        device_registry.async_get_device_by_identifier((DOMAIN, "device-2"), entry.entry_id)
        is not None
    )
    state = hass.states.get("sensor.remo_1_temperature")
    assert state is not None
    assert state.state == STATE_UNAVAILABLE

    mock_api(aioclient_mock)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get("sensor.remo_1_temperature")
    assert state is not None
    assert state.state != STATE_UNAVAILABLE


async def test_entities_unavailable_after_401(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = await setup_integration(hass, aioclient_mock)

    aioclient_mock.clear_requests()
    aioclient_mock.get(DEVICES_URL, status=401)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    state = hass.states.get("sensor.remo_1_temperature")
    assert state is not None
    assert state.state == STATE_UNAVAILABLE


async def test_reading_that_disappears_becomes_unknown(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = await setup_integration(hass, aioclient_mock)
    devices = copy.deepcopy(load_fixture("devices"))
    del devices[0]["newest_events"]["hu"]

    mock_api(aioclient_mock, devices=devices)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    state = hass.states.get("sensor.remo_1_humidity")
    assert state is not None
    assert state.state == "unknown"


async def test_device_that_returns_gets_its_entities_back(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    devices = load_fixture("devices")
    entry = await setup_integration(hass, aioclient_mock)

    for listed in (devices[:1], devices):
        mock_api(aioclient_mock, devices=listed)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()

    state = hass.states.get("sensor.remo_2_temperature")
    assert state is not None
    assert state.state != STATE_UNAVAILABLE
