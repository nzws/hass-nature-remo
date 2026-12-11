"""Tests for the climate entity."""

import asyncio
import copy
from typing import Any

import pytest
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.nature_remo_cloud.const import DOMAIN
from tests.conftest import (
    BASE,
    DEVICES_URL,
    all_appliances,
    load_fixture,
    mock_api,
    setup_integration,
)

ENTITY = "climate.ac_appliance_1"
AIRCON_URL = f"{BASE}/2/appliances/appliance-ac-1/aircon_settings"


def aircon(**settings: Any) -> dict[str, Any]:
    raw: dict[str, Any] = copy.deepcopy(load_fixture("appliances")[0])
    raw["settings"].update(settings)
    return raw


def with_mode(raw: dict[str, Any], mode: str, **fields: list[str]) -> dict[str, Any]:
    raw["aircon"]["range"]["modes"].setdefault(mode, {"temp": [], "vol": [], "dir": [], "dirh": []})
    raw["aircon"]["range"]["modes"][mode].update(fields)
    return raw


async def setup(hass: HomeAssistant, mock: AiohttpClientMocker, raw: dict[str, Any]) -> Any:
    entry = await setup_integration(hass, mock, appliances=[raw])
    mock.mock_calls.clear()
    return entry


def attrs(hass: HomeAssistant) -> dict[str, Any]:
    state = hass.states.get(ENTITY)
    assert state is not None
    return dict(state.attributes)


def state_of(hass: HomeAssistant) -> str:
    state = hass.states.get(ENTITY)
    assert state is not None
    return state.state


async def call(hass: HomeAssistant, service: str, **data: Any) -> None:
    await hass.services.async_call("climate", service, {"entity_id": ENTITY, **data}, blocking=True)


def sent(mock: AiohttpClientMocker) -> list[dict[str, str]]:
    return [call[2] for call in mock.mock_calls if str(call[1]) == AIRCON_URL]


async def test_state_heating(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    events = load_fixture("devices")[0]["newest_events"]

    await setup(hass, aioclient_mock, aircon())

    assert state_of(hass) == "heat"
    attributes = attrs(hass)
    assert attributes["temperature"] == 22
    assert attributes["fan_mode"] == "auto"
    assert attributes["swing_mode"] == "auto"
    assert attributes["swing_horizontal_mode"] == "auto"
    assert attributes["current_temperature"] == events["te"]["val"]
    assert attributes["current_humidity"] == events["hu"]["val"]
    assert attributes["fan_modes"] == ["1", "2", "3", "4", "5", "6", "auto"]
    assert attributes["swing_modes"] == ["1", "2", "3", "4", "5", "6", "auto", "swing"]
    assert attributes["swing_horizontal_modes"] == ["1", "2", "3", "4", "5", "auto", "swing"]


async def test_hvac_modes_and_range(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon())

    attributes = attrs(hass)
    assert set(attributes["hvac_modes"]) == {"off", "auto", "cool", "dry", "fan_only", "heat"}
    assert attributes["min_temp"] == 14
    assert attributes["max_temp"] == 32
    assert attributes["target_temp_step"] == 0.5


async def test_off_state(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    await setup(hass, aioclient_mock, aircon(button="power-off"))

    assert state_of(hass) == "off"


async def test_auto_mode_is_available_without_target(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(mode="auto", temp="0"))

    assert state_of(hass) == "auto"
    assert attrs(hass)["temperature"] is None


@pytest.mark.parametrize(("api_mode", "state"), [("dry", "dry"), ("blow", "fan_only")])
async def test_dry_and_blow_are_available(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, api_mode: str, state: str
) -> None:
    await setup(hass, aioclient_mock, aircon(mode=api_mode, temp="", vol=""))

    assert state_of(hass) == state
    assert attrs(hass)["temperature"] is None


async def test_dry_has_no_fan_choice(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(mode="dry", temp="", vol=""))

    assert "fan_modes" not in attrs(hass)
    assert "swing_modes" in attrs(hass)


async def test_set_temperature_snaps_and_sends_raw(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon())
    aioclient_mock.post(AIRCON_URL, json=aircon(temp="22.5"))

    await call(hass, "set_temperature", temperature=22.4)

    assert sent(aioclient_mock) == [{"temperature": "22.5"}]
    assert attrs(hass)["temperature"] == 22.5


async def test_set_temperature_integer_keeps_raw_string(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon())
    aioclient_mock.post(AIRCON_URL, json=aircon(temp="23"))

    await call(hass, "set_temperature", temperature=23.0)

    assert sent(aioclient_mock) == [{"temperature": "23"}]


async def test_set_temperature_clamps_to_destination_mode(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(mode="cool", temp="26"))
    aioclient_mock.post(AIRCON_URL, json=aircon(temp="30"))

    await call(hass, "set_temperature", temperature=32, hvac_mode="heat")

    assert sent(aioclient_mock) == [{"operation_mode": "warm", "temperature": "30", "button": ""}]


@pytest.mark.parametrize(
    "settings",
    [
        {"mode": "auto", "temp": "0"},
        {"mode": "dry", "temp": "", "vol": ""},
        {"button": "power-off"},
    ],
)
async def test_set_temperature_with_mode_from_anywhere(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, settings: dict[str, str]
) -> None:
    await setup(hass, aioclient_mock, aircon(**settings))
    aioclient_mock.post(AIRCON_URL, json=aircon(mode="cool", temp="22"))

    await call(hass, "set_temperature", temperature=22, hvac_mode="cool")

    assert sent(aioclient_mock) == [{"operation_mode": "cool", "temperature": "22", "button": ""}]
    assert state_of(hass) == "cool"


@pytest.mark.parametrize("mode", ["auto", "dry"])
async def test_set_temperature_without_mode_raises_where_not_settable(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mode: str
) -> None:
    await setup(hass, aioclient_mock, aircon(mode=mode, temp="0" if mode == "auto" else ""))

    with pytest.raises(ServiceValidationError) as excinfo:
        await call(hass, "set_temperature", temperature=22)

    assert excinfo.value.translation_key == "temperature_not_settable"
    assert sent(aioclient_mock) == []


async def test_set_temperature_while_off_stays_off(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(button="power-off"))
    aioclient_mock.post(AIRCON_URL, json=aircon(temp="24", button="power-off"))

    await call(hass, "set_temperature", temperature=24)

    assert sent(aioclient_mock) == [{"temperature": "24", "button": "power-off"}]
    assert state_of(hass) == "off"


async def test_set_fan_mode_while_off_stays_off(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(button="power-off"))
    aioclient_mock.post(AIRCON_URL, json=aircon(vol="3", button="power-off"))

    await call(hass, "set_fan_mode", fan_mode="3")

    assert sent(aioclient_mock) == [{"air_volume": "3", "button": "power-off"}]


async def test_set_hvac_mode(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    await setup(hass, aioclient_mock, aircon())
    aioclient_mock.post(AIRCON_URL, json=aircon(button="power-off"))

    await call(hass, "set_hvac_mode", hvac_mode="off")
    assert sent(aioclient_mock) == [{"button": "power-off"}]
    assert state_of(hass) == "off"

    aioclient_mock.clear_requests()
    aioclient_mock.post(AIRCON_URL, json=aircon(mode="cool", temp="26"))
    await call(hass, "set_hvac_mode", hvac_mode="cool")
    assert sent(aioclient_mock)[-1] == {"operation_mode": "cool", "button": ""}
    assert state_of(hass) == "cool"


async def test_turn_on_restores_last_mode_only(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(button="power-off"))
    aioclient_mock.post(AIRCON_URL, json=aircon())

    await call(hass, "turn_on")

    assert sent(aioclient_mock) == [{"button": ""}]
    assert state_of(hass) == "heat"


async def test_turn_off(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    await setup(hass, aioclient_mock, aircon())
    aioclient_mock.post(AIRCON_URL, json=aircon(button="power-off"))

    await call(hass, "turn_off")

    assert sent(aioclient_mock) == [{"button": "power-off"}]


async def test_fan_and_swing_commands(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon())
    aioclient_mock.post(AIRCON_URL, json=aircon(vol="3", dir="swing", dirh="2"))

    await call(hass, "set_fan_mode", fan_mode="3")
    await call(hass, "set_swing_mode", swing_mode="swing")
    await call(hass, "set_swing_horizontal_mode", swing_horizontal_mode="2")

    assert sent(aioclient_mock) == [
        {"air_volume": "3"},
        {"air_direction": "swing"},
        {"air_direction_h": "2"},
    ]
    assert attrs(hass)["fan_mode"] == "3"


async def test_fan_options_follow_mode(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon())
    aioclient_mock.post(AIRCON_URL, json=aircon(mode="auto", temp="0", vol="auto"))

    await call(hass, "set_hvac_mode", hvac_mode="auto")

    assert attrs(hass)["fan_modes"] == ["1", "auto"]


async def test_empty_volume_shown_as_auto_and_sent_empty(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    raw = with_mode(aircon(vol="1"), "warm", vol=["", "1"])
    await setup(hass, aioclient_mock, raw)
    assert attrs(hass)["fan_modes"] == ["auto", "1"]
    assert attrs(hass)["fan_mode"] == "1"
    answer = with_mode(aircon(vol=""), "warm", vol=["", "1"])
    aioclient_mock.post(AIRCON_URL, json=answer)

    await call(hass, "set_fan_mode", fan_mode="auto")

    assert sent(aioclient_mock) == [{"air_volume": ""}]
    assert attrs(hass)["fan_mode"] == "auto"


async def test_unknown_api_mode(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    raw = with_mode(aircon(mode="eco", temp="20"), "eco", temp=["20", "21"], vol=["1", "2"])

    await setup(hass, aioclient_mock, raw)

    assert state_of(hass) == STATE_UNKNOWN
    assert "eco" not in attrs(hass)["hvac_modes"]


async def test_settings_mode_missing_from_range(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(mode="mystery", temp="20"))

    assert state_of(hass) == STATE_UNKNOWN
    attributes = attrs(hass)
    assert attributes["temperature"] is None
    assert "fan_modes" not in attributes
    assert "swing_modes" not in attributes


async def test_fahrenheit_unit(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    hass.config.units = US_CUSTOMARY_SYSTEM
    raw = aircon(mode="cool", temp="72", temp_unit="f")
    raw["aircon"]["tempUnit"] = "f"
    for mode in ("cool", "warm"):
        with_mode(raw, mode, temp=[str(value) for value in range(64, 91)])
    devices = copy.deepcopy(load_fixture("devices"))
    devices[0]["newest_events"]["te"]["val"] = 20

    entry = await setup_integration(hass, aioclient_mock, appliances=[raw], devices=devices)
    assert entry is not None

    attributes = attrs(hass)
    assert attributes["temperature"] == 72
    assert attributes["min_temp"] == 64
    assert attributes["max_temp"] == 90
    assert attributes["current_temperature"] == 68


async def test_toggle_twice_during_poll_sends_on_then_off(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = await setup(hass, aioclient_mock, aircon(button="power-off"))
    release = asyncio.Event()
    started = asyncio.Event()

    async def slow_devices(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        started.set()
        await release.wait()
        return AiohttpClientMockResponse(method, url, json=load_fixture("devices"))

    async def answer(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        return AiohttpClientMockResponse(method, url, json=aircon(button=data["button"]))

    aioclient_mock.clear_requests()
    aioclient_mock.get(DEVICES_URL, side_effect=slow_devices)
    aioclient_mock.get(f"{BASE}/1/appliances", json=[aircon(button="power-off")])
    aioclient_mock.post(AIRCON_URL, side_effect=answer)

    poll = hass.async_create_task(entry.runtime_data.async_refresh())
    await started.wait()
    first = hass.async_create_task(call(hass, "toggle"))
    second = hass.async_create_task(call(hass, "toggle"))
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(poll, first, second)

    assert sent(aioclient_mock) == [{"button": ""}, {"button": "power-off"}]


async def test_appliance_device_links_to_remo(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, device_registry: dr.DeviceRegistry
) -> None:
    entry = await setup(hass, aioclient_mock, aircon())

    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, "appliance-ac-1"), entry.entry_id
    )
    remo = device_registry.async_get_device_by_identifier((DOMAIN, "device-1"), entry.entry_id)
    assert device is not None
    assert remo is not None
    assert device.name == "AC appliance 1"
    assert device.manufacturer == "Daikin"
    assert device.model == "Daikin AC 097"
    assert device.via_device_id == remo.id


@pytest.mark.parametrize("device", [None, {"id": "device-unknown", "name": "x"}])
async def test_appliance_without_known_device(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    device_registry: dr.DeviceRegistry,
    device: dict[str, str] | None,
) -> None:
    raw = aircon()
    raw["device"] = device

    entry = await setup(hass, aioclient_mock, raw)

    registered = device_registry.async_get_device_by_identifier(
        (DOMAIN, "appliance-ac-1"), entry.entry_id
    )
    assert registered is not None
    assert registered.via_device_id is None
    assert state_of(hass) == "heat"
    assert attrs(hass)["current_temperature"] is None


async def test_appliance_added_and_removed_without_reload(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, device_registry: dr.DeviceRegistry
) -> None:
    entry = await setup_integration(hass, aioclient_mock, appliances=[])
    assert hass.states.get(ENTITY) is None

    mock_api(aioclient_mock, appliances=[aircon()])
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert state_of(hass) == "heat"

    mock_api(aioclient_mock, appliances=[])
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY) is None
    assert (
        device_registry.async_get_device_by_identifier((DOMAIN, "appliance-ac-1"), entry.entry_id)
        is None
    )


async def test_malformed_appliance_is_kept_unavailable(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, device_registry: dr.DeviceRegistry
) -> None:
    entry = await setup(hass, aioclient_mock, aircon())
    broken = aircon()
    broken["aircon"] = "oops"

    mock_api(aioclient_mock, appliances=[broken])
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert state_of(hass) == STATE_UNAVAILABLE
    assert (
        device_registry.async_get_device_by_identifier((DOMAIN, "appliance-ac-1"), entry.entry_id)
        is not None
    )

    mock_api(aioclient_mock, appliances=[aircon()])
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert state_of(hass) == "heat"


async def test_all_fixture_appliances_set_up(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup_integration(hass, aioclient_mock, appliances=all_appliances())

    assert state_of(hass) == "heat"


async def test_appliance_that_returns_gets_its_entities_back(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = await setup(hass, aioclient_mock, aircon())

    for listed in ([], [aircon()]):
        mock_api(aioclient_mock, appliances=listed)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()

    assert state_of(hass) == "heat"


async def test_parent_link_is_restored_when_the_remo_returns(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, device_registry: dr.DeviceRegistry
) -> None:
    devices = load_fixture("devices")
    entry = await setup(hass, aioclient_mock, aircon())

    for listed in (devices[1:], devices):
        mock_api(aioclient_mock, appliances=[aircon()], devices=listed)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()

    appliance = device_registry.async_get_device_by_identifier(
        (DOMAIN, "appliance-ac-1"), entry.entry_id
    )
    remo = device_registry.async_get_device_by_identifier((DOMAIN, "device-1"), entry.entry_id)
    assert appliance is not None
    assert remo is not None
    assert appliance.via_device_id == remo.id


async def test_renamed_appliance_updates_the_device_name(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, device_registry: dr.DeviceRegistry
) -> None:
    entry = await setup(hass, aioclient_mock, aircon())
    renamed = aircon()
    renamed["nickname"] = "Bedroom AC"

    mock_api(aioclient_mock, appliances=[renamed])
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, "appliance-ac-1"), entry.entry_id
    )
    assert device is not None
    assert device.name == "Bedroom AC"


async def test_step_is_converted_to_the_display_unit(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    hass.config.units = US_CUSTOMARY_SYSTEM

    await setup(hass, aioclient_mock, aircon())

    assert attrs(hass)["target_temp_step"] == pytest.approx(0.9)
