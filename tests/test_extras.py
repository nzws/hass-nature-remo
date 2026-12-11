"""Tests for the vendor-specific air conditioner functions."""

import asyncio
import copy
from datetime import time
from typing import Any

import pytest
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from tests.conftest import BASE, DEVICES_URL, load_fixture, setup_integration

AIRCON_URL = f"{BASE}/2/appliances/appliance-ac-1/aircon_settings"
POWERFUL = "switch.ac_appliance_1_powerful"
HOT_AIRFLOW = "switch.ac_appliance_1_hot_airflow"
MOLD_PROOF = "switch.ac_appliance_1_mold_proof"
NIGHT = "switch.ac_appliance_1_night_set_mode"
NIGHT_TIME = "time.ac_appliance_1_night_set_mode_wake_up_time"
HUMIDIFY = "select.ac_appliance_1_humidify"
DEHUMIDIFY = "select.ac_appliance_1_dehumidify"


def aircon(
    extra: dict[str, str] | None = None,
    availability: dict[str, str] | None = None,
    **settings: Any,
) -> dict[str, Any]:
    raw: dict[str, Any] = copy.deepcopy(load_fixture("appliances")[0])
    raw["settings"].update(settings)
    if extra is not None:
        raw["settings"]["extra"] = extra
    for item in raw["aircon"]["range"]["extras"]:
        if availability and item["id"] in availability:
            item["availability"] = availability[item["id"]]
    return raw


async def setup(hass: HomeAssistant, mock: AiohttpClientMocker, raw: dict[str, Any]) -> Any:
    entry = await setup_integration(hass, mock, appliances=[raw])
    mock.mock_calls.clear()
    return entry


def state(hass: HomeAssistant, entity_id: str) -> str:
    found = hass.states.get(entity_id)
    assert found is not None, entity_id
    return found.state


def sent(mock: AiohttpClientMocker) -> list[dict[str, str]]:
    return [call[2] for call in mock.mock_calls if str(call[1]) == AIRCON_URL]


async def call(hass: HomeAssistant, domain: str, service: str, entity_id: str, **data: Any) -> None:
    await hass.services.async_call(domain, service, {"entity_id": entity_id, **data}, blocking=True)


async def test_entities_created_per_extra(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon())

    assert state(hass, POWERFUL) == STATE_OFF
    assert state(hass, HOT_AIRFLOW) == STATE_OFF
    assert state(hass, NIGHT) == STATE_OFF
    assert state(hass, NIGHT_TIME) == "21:00:00"
    assert state(hass, HUMIDIFY) == "Off"
    humidify = hass.states.get(HUMIDIFY)
    assert humidify is not None
    assert humidify.attributes["options"] == [
        "Off",
        "40%",
        "45%",
        "50%",
        "Continuous",
        "Beauty skin",
    ]


async def test_state_from_settings_extras(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(
        hass,
        aioclient_mock,
        aircon(extra={"powerful": "on", "humid": "continuous", "new_sleep": "07:00"}),
    )

    assert state(hass, POWERFUL) == STATE_ON
    assert state(hass, HOT_AIRFLOW) == STATE_OFF
    assert state(hass, HUMIDIFY) == "Continuous"
    assert state(hass, NIGHT) == STATE_ON
    assert state(hass, NIGHT_TIME) == "07:00:00"


async def test_time_extra_reported_off(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(extra={"new_sleep": "off"}))

    assert state(hass, NIGHT) == STATE_OFF
    assert state(hass, NIGHT_TIME) == "21:00:00"


async def test_switch_sends_extra(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    await setup(hass, aioclient_mock, aircon())
    aioclient_mock.post(AIRCON_URL, json=aircon(extra={"powerful": "on"}))

    await call(hass, "switch", "turn_on", POWERFUL)
    assert sent(aioclient_mock) == [{"extra.powerful": "on"}]
    assert state(hass, POWERFUL) == STATE_ON

    aioclient_mock.clear_requests()
    aioclient_mock.post(AIRCON_URL, json=aircon(extra={"powerful": "off"}))
    await call(hass, "switch", "turn_off", POWERFUL)
    assert sent(aioclient_mock)[-1] == {"extra.powerful": "off"}
    assert state(hass, POWERFUL) == STATE_OFF


async def test_select_sends_option_value(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon())
    aioclient_mock.post(AIRCON_URL, json=aircon(extra={"humid": "45%"}))

    await call(hass, "select", "select_option", HUMIDIFY, option="45%")
    assert sent(aioclient_mock) == [{"extra.humid": "45%"}]
    assert state(hass, HUMIDIFY) == "45%"

    aioclient_mock.clear_requests()
    aioclient_mock.post(AIRCON_URL, json=aircon(extra={"humid": "beauty"}))
    await call(hass, "select", "select_option", HUMIDIFY, option="Beauty skin")
    assert sent(aioclient_mock)[-1] == {"extra.humid": "beauty"}


async def test_not_available_extras_are_unavailable(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(availability={"hotwind": "unavailable"}))

    assert state(hass, DEHUMIDIFY) == STATE_UNAVAILABLE
    assert state(hass, MOLD_PROOF) == STATE_UNAVAILABLE
    assert state(hass, HOT_AIRFLOW) == STATE_UNAVAILABLE
    assert state(hass, POWERFUL) == STATE_OFF


async def test_extras_unavailable_while_off(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(button="power-off"))

    for entity_id in (POWERFUL, HUMIDIFY, NIGHT, NIGHT_TIME):
        assert state(hass, entity_id) == STATE_UNAVAILABLE


async def test_availability_follows_write_response(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon())
    aioclient_mock.post(
        AIRCON_URL,
        json=aircon(
            extra={"powerful": "on"},
            availability={"new_sleep": "unavailable", "humid": "unavailable"},
        ),
    )

    await call(hass, "switch", "turn_on", POWERFUL)

    assert state(hass, NIGHT) == STATE_UNAVAILABLE
    assert state(hass, HUMIDIFY) == STATE_UNAVAILABLE
    assert state(hass, POWERFUL) == STATE_ON


async def set_temperature(hass: HomeAssistant, **data: Any) -> None:
    await hass.services.async_call(
        "climate", "set_temperature", {"entity_id": "climate.ac_appliance_1", **data}, blocking=True
    )


async def test_temperature_change_keeps_active_extras(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(extra={"humid": "continuous"}))
    aioclient_mock.post(AIRCON_URL, json=aircon(temp="23", extra={"humid": "continuous"}))

    await set_temperature(hass, temperature=23)

    assert sent(aioclient_mock) == [{"temperature": "23", "extra.humid": "continuous"}]
    assert state(hass, HUMIDIFY) == "Continuous"


async def test_fan_change_keeps_active_extras(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(extra={"humid": "45%", "hotwind": "on"}))
    aioclient_mock.post(AIRCON_URL, json=aircon(vol="3", extra={"humid": "45%", "hotwind": "on"}))

    await hass.services.async_call(
        "climate",
        "set_fan_mode",
        {"entity_id": "climate.ac_appliance_1", "fan_mode": "3"},
        blocking=True,
    )

    assert sent(aioclient_mock) == [
        {"air_volume": "3", "extra.humid": "45%", "extra.hotwind": "on"}
    ]


async def test_turning_one_extra_on_keeps_the_others(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(extra={"humid": "continuous"}))
    aioclient_mock.post(AIRCON_URL, json=aircon(extra={"humid": "continuous", "hotwind": "on"}))

    await call(hass, "switch", "turn_on", HOT_AIRFLOW)

    assert sent(aioclient_mock) == [{"extra.hotwind": "on", "extra.humid": "continuous"}]


async def test_turning_an_extra_off_is_not_overridden(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(extra={"humid": "continuous", "hotwind": "on"}))
    aioclient_mock.post(AIRCON_URL, json=aircon(extra={"humid": "continuous"}))

    await call(hass, "switch", "turn_off", HOT_AIRFLOW)

    assert sent(aioclient_mock) == [{"extra.hotwind": "off", "extra.humid": "continuous"}]


async def test_values_that_are_off_or_not_available_are_not_carried(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(
        hass,
        aioclient_mock,
        aircon(extra={"powerful": "off", "autoclean": "on", "humid": "50%", "mystery": "x"}),
    )
    aioclient_mock.post(AIRCON_URL, json=aircon(temp="23", extra={"humid": "50%"}))

    await set_temperature(hass, temperature=23)

    assert sent(aioclient_mock) == [{"temperature": "23", "extra.humid": "50%"}]


async def test_mode_change_does_not_carry_extras(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(extra={"humid": "continuous"}))
    aioclient_mock.post(AIRCON_URL, json=aircon(mode="cool", temp="26"))

    await set_temperature(hass, temperature=26, hvac_mode="cool")

    assert sent(aioclient_mock) == [{"operation_mode": "cool", "temperature": "26", "button": ""}]


async def test_power_off_does_not_carry_extras(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(extra={"humid": "continuous"}))
    aioclient_mock.post(AIRCON_URL, json=aircon(button="power-off"))

    await hass.services.async_call(
        "climate", "turn_off", {"entity_id": "climate.ac_appliance_1"}, blocking=True
    )

    assert sent(aioclient_mock) == [{"button": "power-off"}]


async def test_same_mode_with_temperature_keeps_extras(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(extra={"humid": "continuous"}))
    aioclient_mock.post(AIRCON_URL, json=aircon(temp="23", extra={"humid": "continuous"}))

    await set_temperature(hass, temperature=23, hvac_mode="heat")

    assert sent(aioclient_mock) == [
        {
            "operation_mode": "warm",
            "temperature": "23",
            "button": "",
            "extra.humid": "continuous",
        }
    ]


async def test_time_extra_switch_sends_time(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon())

    await call(hass, "time", "set_value", NIGHT_TIME, time="06:30:00")
    assert sent(aioclient_mock) == []
    assert state(hass, NIGHT_TIME) == "06:30:00"

    aioclient_mock.post(AIRCON_URL, json=aircon(extra={"new_sleep": "06:30"}))
    await call(hass, "switch", "turn_on", NIGHT)
    assert sent(aioclient_mock) == [{"extra.new_sleep": "06:30"}]
    assert state(hass, NIGHT) == STATE_ON

    aioclient_mock.clear_requests()
    aioclient_mock.post(AIRCON_URL, json=aircon(extra={"new_sleep": "07:15"}))
    await call(hass, "time", "set_value", NIGHT_TIME, time="07:15:00")
    assert sent(aioclient_mock)[-1] == {"extra.new_sleep": "07:15"}
    assert state(hass, NIGHT_TIME) == "07:15:00"

    aioclient_mock.clear_requests()
    aioclient_mock.post(AIRCON_URL, json=aircon(extra={"new_sleep": "off"}))
    await call(hass, "switch", "turn_off", NIGHT)
    assert sent(aioclient_mock)[-1] == {"extra.new_sleep": "off"}
    assert state(hass, NIGHT) == STATE_OFF
    assert state(hass, NIGHT_TIME) == "07:15:00"


async def test_chosen_time_survives_a_restart_with_the_unit_off(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = await setup(hass, aioclient_mock, aircon())
    await call(hass, "time", "set_value", NIGHT_TIME, time="05:45:00")
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    aioclient_mock.clear_requests()
    aioclient_mock.get(DEVICES_URL, json=load_fixture("devices"))
    aioclient_mock.get(f"{BASE}/1/appliances", json=[aircon(button="power-off")])
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, NIGHT_TIME) == STATE_UNAVAILABLE

    aioclient_mock.clear_requests()
    aioclient_mock.get(DEVICES_URL, json=load_fixture("devices"))
    aioclient_mock.get(f"{BASE}/1/appliances", json=[aircon()])
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert state(hass, NIGHT_TIME) == "05:45:00"


async def test_time_set_elsewhere_is_reused_when_switched_on_again(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(extra={"new_sleep": "06:10"}))
    aioclient_mock.post(AIRCON_URL, json=aircon(extra={"new_sleep": "off"}))
    await call(hass, "switch", "turn_off", NIGHT)
    assert state(hass, NIGHT_TIME) == "06:10:00"

    aioclient_mock.clear_requests()
    aioclient_mock.post(AIRCON_URL, json=aircon(extra={"new_sleep": "06:10"}))
    await call(hass, "switch", "turn_on", NIGHT)

    assert sent(aioclient_mock)[-1] == {"extra.new_sleep": "06:10"}


async def test_time_that_failed_to_send_is_not_kept(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(extra={"new_sleep": "07:00"}))
    aioclient_mock.post(AIRCON_URL, status=400, json={"message": "bad"})

    with pytest.raises(HomeAssistantError):
        await call(hass, "time", "set_value", NIGHT_TIME, time="03:00:00")

    assert state(hass, NIGHT_TIME) == "07:00:00"
    aioclient_mock.clear_requests()
    aioclient_mock.post(AIRCON_URL, json=aircon(extra={"new_sleep": "off"}))
    await call(hass, "switch", "turn_off", NIGHT)
    assert state(hass, NIGHT_TIME) == "07:00:00"


async def test_failed_time_change_keeps_a_time_polled_meanwhile(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A poll that learns a newer time while the command waits must not be undone."""
    entry = await setup(hass, aioclient_mock, aircon(extra={"new_sleep": "07:00"}))
    release = asyncio.Event()
    started = asyncio.Event()

    async def slow_devices(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        started.set()
        await release.wait()
        return AiohttpClientMockResponse(method, url, json=load_fixture("devices"))

    aioclient_mock.clear_requests()
    aioclient_mock.get(DEVICES_URL, side_effect=slow_devices)
    aioclient_mock.get(f"{BASE}/1/appliances", json=[aircon(extra={"new_sleep": "09:00"})])
    aioclient_mock.post(AIRCON_URL, status=400, json={"message": "bad"})

    poll = hass.async_create_task(entry.runtime_data.async_refresh())
    await started.wait()
    change = hass.async_create_task(call(hass, "time", "set_value", NIGHT_TIME, time="08:00:00"))
    await asyncio.sleep(0)
    release.set()
    await poll
    with pytest.raises(HomeAssistantError):
        await change

    assert entry.runtime_data.extra_time("appliance-ac-1", "new_sleep") == time(9, 0)


async def test_cancelled_time_change_is_not_kept(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = await setup(hass, aioclient_mock, aircon(extra={"new_sleep": "07:00"}))
    started = asyncio.Event()

    async def hang(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        started.set()
        await asyncio.Event().wait()
        raise AssertionError

    aioclient_mock.post(AIRCON_URL, side_effect=hang)
    change = hass.async_create_task(call(hass, "time", "set_value", NIGHT_TIME, time="08:00:00"))
    await started.wait()
    change.cancel()
    with pytest.raises(asyncio.CancelledError):
        await change

    assert entry.runtime_data.extra_time("appliance-ac-1", "new_sleep") == time(7, 0)


async def test_description_is_exposed(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon())

    powerful = hass.states.get(POWERFUL)
    assert powerful is not None
    assert powerful.attributes["description"].startswith("Quickly change the room temperature")


async def test_toggle_without_reported_value_shows_its_default(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    raw = aircon()
    options = raw["aircon"]["range"]["extras"][4]["options"]
    options[0]["default"] = False
    options[1]["default"] = True

    await setup(hass, aioclient_mock, raw)

    assert state(hass, POWERFUL) == STATE_ON
    assert state(hass, HOT_AIRFLOW) == STATE_OFF


async def test_unknown_extra_type_creates_no_entity(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    raw = aircon()
    raw["aircon"]["range"]["extras"][1]["type"] = "slider"

    await setup(hass, aioclient_mock, raw)

    assert hass.states.get(HOT_AIRFLOW) is None
    assert state(hass, POWERFUL) == STATE_OFF


async def test_unknown_id_uses_api_text(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    raw = aircon()
    raw["aircon"]["range"]["extras"].append(
        {
            "id": "ion",
            "text": "Ion Shower",
            "description": "x",
            "type": "choice",
            "availability": "available",
            "options": [{"value": "off", "text": "Off"}, {"value": "on", "text": "On"}],
        }
    )

    await setup(hass, aioclient_mock, raw)

    assert state(hass, "switch.ac_appliance_1_ion_shower") == STATE_OFF


async def test_switch_toggle_twice_during_poll_sends_on_then_off(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = await setup(hass, aioclient_mock, aircon())
    release = asyncio.Event()
    started = asyncio.Event()

    async def slow_devices(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        started.set()
        await release.wait()
        return AiohttpClientMockResponse(method, url, json=load_fixture("devices"))

    async def answer(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        return AiohttpClientMockResponse(
            method, url, json=aircon(extra={"powerful": data["extra.powerful"]})
        )

    aioclient_mock.clear_requests()
    aioclient_mock.get(DEVICES_URL, side_effect=slow_devices)
    aioclient_mock.get(f"{BASE}/1/appliances", json=[aircon()])
    aioclient_mock.post(AIRCON_URL, side_effect=answer)

    poll = hass.async_create_task(entry.runtime_data.async_refresh())
    await started.wait()
    first = hass.async_create_task(call(hass, "switch", "toggle", POWERFUL))
    second = hass.async_create_task(call(hass, "switch", "toggle", POWERFUL))
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(poll, first, second)

    assert sent(aioclient_mock) == [{"extra.powerful": "on"}, {"extra.powerful": "off"}]


CLIMATE = "climate.ac_appliance_1"
OFF_WITH_DEFAULTS: dict[str, Any] = {"button": "power-off", "extra": {"autoclean": "on"}}


async def climate(hass: HomeAssistant, service: str, **data: Any) -> None:
    await hass.services.async_call(
        "climate", service, {"entity_id": CLIMATE, **data}, blocking=True
    )


async def answer_next(mock: AiohttpClientMocker, raw: dict[str, Any]) -> None:
    mock.clear_requests()
    mock.post(AIRCON_URL, json=raw)


async def test_turning_on_restores_the_choice_that_was_active(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(extra={"humid": "continuous", "hotwind": "on"}))
    await answer_next(aioclient_mock, aircon(**OFF_WITH_DEFAULTS))
    await climate(hass, "turn_off")

    await answer_next(aioclient_mock, aircon(extra={"humid": "continuous"}))
    await climate(hass, "turn_on")

    assert sent(aioclient_mock)[-1] == {"button": "", "extra.humid": "continuous"}
    assert state(hass, HUMIDIFY) == "Continuous"


async def test_choice_turned_off_before_power_off_is_not_restored(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(extra={"humid": "continuous"}))
    await answer_next(aioclient_mock, aircon(extra={"humid": "off"}))
    await call(hass, "select", "select_option", HUMIDIFY, option="Off")
    await answer_next(aioclient_mock, aircon(**OFF_WITH_DEFAULTS))
    await climate(hass, "turn_off")

    await answer_next(aioclient_mock, aircon())
    await climate(hass, "turn_on")

    assert sent(aioclient_mock)[-1] == {"button": ""}


async def test_unit_turned_off_elsewhere_still_restores(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = await setup(hass, aioclient_mock, aircon(extra={"humid": "45%"}))
    aioclient_mock.clear_requests()
    aioclient_mock.get(DEVICES_URL, json=load_fixture("devices"))
    aioclient_mock.get(f"{BASE}/1/appliances", json=[aircon(**OFF_WITH_DEFAULTS)])
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    aioclient_mock.post(AIRCON_URL, json=aircon(extra={"humid": "45%"}))
    await climate(hass, "turn_on")

    assert sent(aioclient_mock)[-1] == {"button": "", "extra.humid": "45%"}


async def test_returning_to_a_mode_restores_its_choice(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(extra={"humid": "continuous"}))
    cool = aircon(
        mode="cool", temp="26", extra={"dehumid": "55%"}, availability={"dehumid": "available"}
    )
    await answer_next(aioclient_mock, cool)
    await climate(hass, "set_hvac_mode", hvac_mode="cool")
    assert sent(aioclient_mock)[-1] == {"operation_mode": "cool", "button": ""}

    await answer_next(aioclient_mock, aircon(extra={"humid": "continuous"}))
    await climate(hass, "set_hvac_mode", hvac_mode="heat")
    assert sent(aioclient_mock)[-1] == {
        "operation_mode": "warm",
        "button": "",
        "extra.humid": "continuous",
    }

    await answer_next(aioclient_mock, cool)
    await climate(hass, "set_hvac_mode", hvac_mode="cool")
    assert sent(aioclient_mock)[-1] == {
        "operation_mode": "cool",
        "button": "",
        "extra.dehumid": "55%",
    }


async def test_on_off_functions_are_not_restored(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(extra={"powerful": "on", "new_sleep": "07:00"}))
    await answer_next(aioclient_mock, aircon(**OFF_WITH_DEFAULTS))
    await climate(hass, "turn_off")

    await answer_next(aioclient_mock, aircon())
    await climate(hass, "turn_on")

    assert sent(aioclient_mock)[-1] == {"button": ""}


async def test_restore_survives_a_restart(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = await setup(hass, aioclient_mock, aircon(extra={"humid": "50%"}))
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    aioclient_mock.clear_requests()
    aioclient_mock.get(DEVICES_URL, json=load_fixture("devices"))
    aioclient_mock.get(f"{BASE}/1/appliances", json=[aircon(**OFF_WITH_DEFAULTS)])
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    aioclient_mock.post(AIRCON_URL, json=aircon(extra={"humid": "50%"}))
    await climate(hass, "turn_on")

    assert sent(aioclient_mock)[-1] == {"button": "", "extra.humid": "50%"}


async def test_rejected_restore_is_retried_without_it(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup(hass, aioclient_mock, aircon(extra={"humid": "continuous"}))
    await answer_next(aioclient_mock, aircon(**OFF_WITH_DEFAULTS))
    await climate(hass, "turn_off")

    async def reject_extras(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        if "extra.humid" in data:
            return AiohttpClientMockResponse(method, url, status=400, json={"message": "no"})
        return AiohttpClientMockResponse(method, url, json=aircon())

    aioclient_mock.clear_requests()
    aioclient_mock.post(AIRCON_URL, side_effect=reject_extras)
    await climate(hass, "turn_on")

    assert sent(aioclient_mock)[-2:] == [
        {"button": "", "extra.humid": "continuous"},
        {"button": ""},
    ]
    found = hass.states.get(CLIMATE)
    assert found is not None
    assert found.state == "heat"
