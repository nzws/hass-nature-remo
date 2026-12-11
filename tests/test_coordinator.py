"""Tests for the coordinator."""

import asyncio
import copy
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.nature_remo_cloud.api.budget import RateLimitBudget
from custom_components.nature_remo_cloud.api.client import AirConChange, NatureRemoClient
from custom_components.nature_remo_cloud.api.models import AirConAppliance, LightAppliance
from custom_components.nature_remo_cloud.const import DOMAIN
from custom_components.nature_remo_cloud.coordinator import (
    ConnectionState,
    NatureRemoCoordinator,
)
from tests.conftest import load_fixture

BASE = "https://api.nature.global"
DEVICES = f"{BASE}/1/devices"
APPLIANCES = f"{BASE}/1/appliances"
AIRCON = f"{BASE}/2/appliances/appliance-ac-1/aircon_settings"
LIGHT = f"{BASE}/1/appliances/appliance-light-1/light"
SIGNAL = f"{BASE}/1/signals/signal-1/send"


def limit(remaining: int) -> dict[str, str]:
    reset = int((dt_util.utcnow() + timedelta(minutes=5)).timestamp())
    return {"X-Rate-Limit-Remaining": str(remaining), "X-Rate-Limit-Reset": str(reset)}


def all_appliances() -> list[dict[str, Any]]:
    return [*load_fixture("appliances"), *load_fixture("appliances_light_tv")]


def aircon_with(**settings: str) -> dict[str, Any]:
    raw: dict[str, Any] = copy.deepcopy(load_fixture("appliances")[0])
    raw["settings"].update(settings)
    return raw


def mock_poll(mock: AiohttpClientMocker, **kwargs: Any) -> None:
    mock.get(DEVICES, json=load_fixture("devices"), **kwargs)
    mock.get(APPLIANCES, json=all_appliances(), **kwargs)


def calls(mock: AiohttpClientMocker, url: str) -> list[Any]:
    return [call[2] for call in mock.mock_calls if str(call[1]) == url]


def set_temperature(raw: str) -> Callable[[AirConAppliance], AirConChange]:
    return lambda _appliance: AirConChange(temperature=raw)


def toggle(light: LightAppliance) -> str:
    return "off" if light.power_on else "on"


@pytest.fixture
async def coordinator(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> NatureRemoCoordinator:
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_ACCESS_TOKEN: "t"}, unique_id="user-1")
    entry.add_to_hass(hass)
    client = NatureRemoClient(async_get_clientsession(hass), "t", RateLimitBudget(dt_util.utcnow))
    return NatureRemoCoordinator(hass, entry, client)


@pytest.fixture
async def ready(
    coordinator: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> NatureRemoCoordinator:
    """A coordinator that has completed one poll and has a listener."""
    mock_poll(aioclient_mock)
    await coordinator.async_refresh()
    coordinator.async_add_listener(lambda: None)
    aioclient_mock.clear_requests()
    aioclient_mock.mock_calls.clear()
    return coordinator


def aircon_settings(coordinator: NatureRemoCoordinator) -> Any:
    appliance = coordinator.data.appliances["appliance-ac-1"]
    assert isinstance(appliance, AirConAppliance)
    return appliance.settings


async def test_first_refresh_publishes_snapshot(
    coordinator: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_poll(aioclient_mock)

    await coordinator.async_refresh()

    assert set(coordinator.data.devices) == {"device-1", "device-2"}
    assert set(coordinator.data.appliances) == {
        "appliance-ac-1",
        "appliance-ir-1",
        "appliance-light-1",
        "appliance-light-2",
        "appliance-tv-1",
    }
    assert coordinator.connection_state is ConnectionState.OK


async def test_poll_requests_are_sequential(
    coordinator: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    in_flight = 0
    order: list[str] = []

    async def respond(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        nonlocal in_flight
        in_flight += 1
        assert in_flight == 1
        order.append(url.path)
        await asyncio.sleep(0)
        in_flight -= 1
        body = load_fixture("devices") if url.path == "/1/devices" else all_appliances()
        return AiohttpClientMockResponse(method, url, json=body)

    aioclient_mock.get(DEVICES, side_effect=respond)
    aioclient_mock.get(APPLIANCES, side_effect=respond)

    await coordinator.async_refresh()

    assert order == ["/1/devices", "/1/appliances"]


async def test_poll_skipped_below_reserve_keeps_state(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    ready.client.budget.record(9, dt_util.utcnow() + timedelta(minutes=5))
    before = ready.data
    mock_poll(aioclient_mock)

    await ready.async_refresh()

    assert aioclient_mock.mock_calls == []
    assert ready.data is before
    assert ready.connection_state is ConnectionState.OK
    assert ready.skipped_polls == 1


async def test_command_goes_through_when_poll_is_skipped(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    ready.client.budget.record(9, dt_util.utcnow() + timedelta(minutes=5))
    aioclient_mock.post(AIRCON, json=aircon_with(temp="23"))

    await ready.async_update_aircon("appliance-ac-1", set_temperature("23"))

    assert calls(aioclient_mock, AIRCON) == [{"temperature": "23"}]


async def test_command_refused_below_floor(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    ready.client.budget.record(3, dt_util.utcnow() + timedelta(minutes=5))
    aioclient_mock.post(AIRCON, json=aircon_with(temp="23"))

    with pytest.raises(HomeAssistantError) as excinfo:
        await ready.async_update_aircon("appliance-ac-1", set_temperature("23"))

    assert excinfo.value.translation_key == "rate_limited"
    assert excinfo.value.translation_domain == DOMAIN
    assert aioclient_mock.mock_calls == []
    assert ready.connection_state is ConnectionState.OK


async def test_failed_poll_sets_unreachable(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(DEVICES, json=load_fixture("devices"))
    aioclient_mock.get(APPLIANCES, status=500, text="oops")
    before = ready.data

    await ready.async_refresh()

    assert ready.connection_state is ConnectionState.UNREACHABLE
    assert isinstance(ready.last_exception, UpdateFailed)
    assert ready.data is before


async def test_partial_poll_does_not_recover(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(DEVICES, status=500)
    await ready.async_refresh()
    seen: list[ConnectionState] = []
    ready.async_add_listener(lambda: seen.append(ready.connection_state))
    aioclient_mock.clear_requests()
    aioclient_mock.get(DEVICES, json=load_fixture("devices"))
    aioclient_mock.get(APPLIANCES, exc=TimeoutError())

    await ready.async_refresh()

    assert ready.connection_state is ConnectionState.UNREACHABLE
    assert ConnectionState.OK not in seen


async def test_skipped_poll_does_not_recover(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(DEVICES, status=500, headers=limit(4))
    await ready.async_refresh()
    assert ready.connection_state is ConnectionState.UNREACHABLE
    aioclient_mock.clear_requests()
    aioclient_mock.mock_calls.clear()
    mock_poll(aioclient_mock)

    await ready.async_refresh()

    assert aioclient_mock.mock_calls == []
    assert ready.connection_state is ConnectionState.UNREACHABLE


async def test_unreachable_poll_ignores_command_reserve(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(DEVICES, status=500, headers=limit(6))
    await ready.async_refresh()
    aioclient_mock.clear_requests()
    mock_poll(aioclient_mock)

    await ready.async_refresh()

    assert ready.connection_state is ConnectionState.OK


async def test_successful_command_recovers_and_notifies(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(DEVICES, status=500)
    await ready.async_refresh()
    seen: list[ConnectionState] = []
    ready.async_add_listener(lambda: seen.append(ready.connection_state))
    aioclient_mock.post(AIRCON, json=aircon_with(temp="23"))

    await ready.async_update_aircon("appliance-ac-1", set_temperature("23"))

    assert ready.connection_state is ConnectionState.OK
    assert seen[-1] is ConnectionState.OK


async def test_repeated_writes_do_not_postpone_poll(
    hass: HomeAssistant,
    ready: NatureRemoCoordinator,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    mock_poll(aioclient_mock)
    aioclient_mock.post(AIRCON, json=aircon_with(temp="23"))
    await ready.async_refresh()
    aioclient_mock.mock_calls.clear()

    for second in range(10, 181, 10):
        freezer.tick(timedelta(seconds=10))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        if second % 50 == 0:
            await ready.async_update_aircon("appliance-ac-1", set_temperature("23"))

    assert len(calls(aioclient_mock, AIRCON)) == 3
    assert len(calls(aioclient_mock, DEVICES)) == 3


async def test_write_response_replaces_appliance(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(AIRCON, json=aircon_with(temp="24", vol="3"))
    notified: list[str] = []
    ready.async_add_listener(lambda: notified.append(aircon_settings(ready).temperature))

    await ready.async_update_aircon("appliance-ac-1", set_temperature("24"))

    assert aircon_settings(ready).temperature == "24"
    assert aircon_settings(ready).volume == "3"
    assert notified == ["24"]
    assert calls(aioclient_mock, DEVICES) == []


async def test_poll_in_flight_does_not_roll_back_write(
    hass: HomeAssistant, ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    release = asyncio.Event()
    started = asyncio.Event()

    async def slow_appliances(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        started.set()
        await release.wait()
        return AiohttpClientMockResponse(method, url, json=all_appliances())

    aioclient_mock.get(DEVICES, json=load_fixture("devices"))
    aioclient_mock.get(APPLIANCES, side_effect=slow_appliances)
    aioclient_mock.post(AIRCON, json=aircon_with(temp="24"))

    poll = hass.async_create_task(ready.async_refresh())
    await started.wait()
    write = hass.async_create_task(
        ready.async_update_aircon("appliance-ac-1", set_temperature("24"))
    )
    await asyncio.sleep(0)
    assert calls(aioclient_mock, AIRCON) == []
    release.set()
    await poll
    await write

    assert aircon_settings(ready).temperature == "24"


async def test_toggle_intents_resolve_under_lock(
    hass: HomeAssistant, ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    release = asyncio.Event()
    started = asyncio.Event()

    async def slow_devices(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        started.set()
        await release.wait()
        return AiohttpClientMockResponse(method, url, json=load_fixture("devices"))

    aioclient_mock.get(DEVICES, side_effect=slow_devices)
    aioclient_mock.get(APPLIANCES, json=all_appliances())
    aioclient_mock.post(LIGHT, json={})

    poll = hass.async_create_task(ready.async_refresh())
    await started.wait()
    first = hass.async_create_task(ready.async_send_light("appliance-light-1", toggle))
    second = hass.async_create_task(ready.async_send_light("appliance-light-1", toggle))
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(poll, first, second)

    assert calls(aioclient_mock, LIGHT) == [{"button": "on"}, {"button": "off"}]


async def test_light_state_from_response_or_button(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    def power() -> bool | None:
        light = ready.data.appliances["appliance-light-1"]
        assert isinstance(light, LightAppliance)
        return light.power_on

    aioclient_mock.post(LIGHT, json={})
    await ready.async_send_light("appliance-light-1", lambda _light: "on")
    assert power() is True

    await ready.async_send_light("appliance-light-1", lambda _light: "night")
    assert power() is True

    aioclient_mock.clear_requests()
    aioclient_mock.post(LIGHT, json={"power": "off", "brightness": "0", "last_button": "x"})
    await ready.async_send_light("appliance-light-1", lambda _light: "on")
    assert power() is False


async def test_command_4xx_keeps_state_and_raises(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(AIRCON, status=400, json={"message": "bad"})

    with pytest.raises(HomeAssistantError) as excinfo:
        await ready.async_update_aircon("appliance-ac-1", set_temperature("99"))

    assert excinfo.value.translation_key == "request_rejected"
    assert ready.connection_state is ConnectionState.OK
    assert aircon_settings(ready).temperature == "22"


async def test_command_transport_failure_notifies_all(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(SIGNAL, exc=TimeoutError())
    seen: list[ConnectionState] = []
    ready.async_add_listener(lambda: seen.append(ready.connection_state))

    with pytest.raises(HomeAssistantError) as excinfo:
        await ready.async_send_signal("signal-1")

    assert excinfo.value.translation_key == "cannot_connect"
    assert seen == [ConnectionState.UNREACHABLE]


async def test_successful_signal_recovers(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(DEVICES, status=500)
    await ready.async_refresh()
    aioclient_mock.post(SIGNAL, json={})
    aioclient_mock.post(f"{BASE}/1/appliances/appliance-tv-1/tv", json={"input": "t"})

    await ready.async_send_signal("signal-1")
    assert ready.connection_state is ConnectionState.OK

    await ready.async_send_tv("appliance-tv-1", "vol-up")
    assert calls(aioclient_mock, f"{BASE}/1/appliances/appliance-tv-1/tv") == [{"button": "vol-up"}]


async def test_poll_401_fails_auth(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(DEVICES, status=401)

    await ready.async_refresh()

    assert ready.connection_state is ConnectionState.AUTH_FAILED
    assert isinstance(ready.last_exception, ConfigEntryAuthFailed)


async def test_poll_after_auth_failure_sends_nothing(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(DEVICES, status=401)
    await ready.async_refresh()
    aioclient_mock.mock_calls.clear()

    await ready.async_refresh()

    assert aioclient_mock.mock_calls == []
    assert ready.connection_state is ConnectionState.AUTH_FAILED


async def test_command_401_starts_reauth(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(AIRCON, status=401)

    with (
        patch.object(MockConfigEntry, "async_start_reauth") as start_reauth,
        pytest.raises(HomeAssistantError) as excinfo,
    ):
        await ready.async_update_aircon("appliance-ac-1", set_temperature("23"))

    assert excinfo.value.translation_key == "auth_failed"
    assert ready.connection_state is ConnectionState.AUTH_FAILED
    start_reauth.assert_called_once()


async def test_real_429_sets_unreachable(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(AIRCON, status=429, headers=limit(0))

    with pytest.raises(HomeAssistantError) as excinfo:
        await ready.async_update_aircon("appliance-ac-1", set_temperature("23"))

    assert excinfo.value.translation_key == "rate_limited"
    assert ready.connection_state is ConnectionState.UNREACHABLE


@pytest.mark.parametrize("appliance_id", ["missing", "appliance-ir-1"])
async def test_command_on_missing_or_wrong_appliance_raises(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker, appliance_id: str
) -> None:
    with pytest.raises(HomeAssistantError) as excinfo:
        await ready.async_update_aircon(appliance_id, set_temperature("23"))

    assert excinfo.value.translation_key == "appliance_unavailable"
    assert aioclient_mock.mock_calls == []


async def test_validation_error_from_build_sends_nothing(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    def build(_appliance: AirConAppliance) -> AirConChange:
        raise ServiceValidationError("no")

    with pytest.raises(ServiceValidationError):
        await ready.async_update_aircon("appliance-ac-1", build)

    assert aioclient_mock.mock_calls == []
    assert ready.client.budget.remaining is None


async def test_first_refresh_refused_by_budget_fails(
    coordinator: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    coordinator.client.budget.record(3, dt_util.utcnow() + timedelta(minutes=5))
    mock_poll(aioclient_mock)

    await coordinator.async_refresh()

    assert coordinator.data is None
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert aioclient_mock.mock_calls == []


async def test_poll_stops_when_first_response_reports_the_floor(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    """Another client spent the budget between the two requests of a poll."""
    before = ready.data
    aioclient_mock.get(DEVICES, json=load_fixture("devices"), headers=limit(3))
    aioclient_mock.get(APPLIANCES, json=[])

    await ready.async_refresh()

    assert calls(aioclient_mock, APPLIANCES) == []
    assert ready.data is before
    assert ready.connection_state is ConnectionState.OK
    assert ready.skipped_polls == 1


async def test_429_without_headers_stops_polling_for_a_window(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(DEVICES, status=429)
    await ready.async_refresh()
    assert ready.connection_state is ConnectionState.UNREACHABLE
    aioclient_mock.mock_calls.clear()

    await ready.async_refresh()

    assert aioclient_mock.mock_calls == []


async def test_malformed_write_response_keeps_the_snapshot(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(AIRCON, json={"id": "appliance-ac-1"})

    with pytest.raises(HomeAssistantError) as excinfo:
        await ready.async_update_aircon("appliance-ac-1", set_temperature("23"))

    assert excinfo.value.translation_key == "cannot_connect"
    assert aircon_settings(ready).temperature == "22"


async def test_queued_preset_is_checked_against_the_latest_buttons(
    hass: HomeAssistant, ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    """A command that waited for a poll must not press a button the poll removed."""
    release = asyncio.Event()
    started = asyncio.Event()
    appliances = copy.deepcopy(all_appliances())
    for appliance in appliances:
        if appliance["id"] == "appliance-light-1":
            appliance["light"]["buttons"] = [{"name": "onoff", "image": "i", "label": "x"}]
        if appliance["id"] == "appliance-tv-1":
            appliance["tv"]["buttons"] = []

    async def slow_devices(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        started.set()
        await release.wait()
        return AiohttpClientMockResponse(method, url, json=load_fixture("devices"))

    aioclient_mock.get(DEVICES, side_effect=slow_devices)
    aioclient_mock.get(APPLIANCES, json=appliances)
    aioclient_mock.post(LIGHT, json={})
    tv_url = f"{BASE}/1/appliances/appliance-tv-1/tv"
    aioclient_mock.post(tv_url, json={})

    poll = hass.async_create_task(ready.async_refresh())
    await started.wait()
    light = hass.async_create_task(ready.async_send_light("appliance-light-1", lambda _l: "on"))
    tv = hass.async_create_task(ready.async_send_tv("appliance-tv-1", "mute"))
    await asyncio.sleep(0)
    release.set()
    await poll
    for task in (light, tv):
        with pytest.raises(HomeAssistantError) as excinfo:
            await task
        assert excinfo.value.translation_key == "preset_not_available"

    assert calls(aioclient_mock, LIGHT) == []
    assert calls(aioclient_mock, tv_url) == []


async def test_poll_with_an_id_shared_by_a_device_and_an_appliance_fails(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    """One id must identify one thing, or a listed device looks deleted."""
    before = ready.data
    appliances = all_appliances()
    appliances[0]["id"] = "device-2"
    aioclient_mock.get(DEVICES, json=load_fixture("devices"))
    aioclient_mock.get(APPLIANCES, json=appliances)

    await ready.async_refresh()

    assert ready.data is before
    assert isinstance(ready.last_exception, UpdateFailed)
    assert ready.connection_state is ConnectionState.UNREACHABLE


async def test_poll_with_a_signal_id_on_two_appliances_fails(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    """Otherwise a button shown on one appliance would send the other's signal."""
    before = ready.data
    appliances = all_appliances()
    tv = next(a for a in appliances if a["id"] == "appliance-tv-1")
    tv["signals"][0]["id"] = "signal-1"
    aioclient_mock.get(DEVICES, json=load_fixture("devices"))
    aioclient_mock.get(APPLIANCES, json=appliances)

    await ready.async_refresh()

    assert ready.data is before
    assert isinstance(ready.last_exception, UpdateFailed)


async def test_write_response_with_a_colliding_signal_id_is_not_published(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    answer = aircon_with(temp="23")
    answer["signals"] = [{"id": "signal-1", "name": "x", "image": "i"}]
    aioclient_mock.post(AIRCON, json=answer)

    with pytest.raises(HomeAssistantError) as excinfo:
        await ready.async_update_aircon("appliance-ac-1", set_temperature("23"))

    assert excinfo.value.translation_key == "cannot_connect"
    assert aircon_settings(ready).temperature == "22"


async def test_signal_id_shared_with_a_malformed_appliance_fails_the_poll(
    ready: NatureRemoCoordinator, aioclient_mock: AiohttpClientMocker
) -> None:
    before = ready.data
    appliances = all_appliances()
    appliances[0]["aircon"] = None
    appliances[0]["signals"] = [{"id": "signal-1", "name": "x", "image": "i"}]
    aioclient_mock.get(DEVICES, json=load_fixture("devices"))
    aioclient_mock.get(APPLIANCES, json=appliances)

    await ready.async_refresh()

    assert ready.data is before
    assert isinstance(ready.last_exception, UpdateFailed)
