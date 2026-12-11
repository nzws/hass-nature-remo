"""Tests for integration setup."""

import copy
import json
from pathlib import Path
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.nature_remo_cloud.const import DOMAIN
from tests.conftest import DEVICES_URL, load_fixture, mock_api, setup_integration

MANIFEST = (
    Path(__file__).parent.parent / "custom_components" / "nature_remo_cloud" / "manifest.json"
)


def test_manifest_domain_matches_const() -> None:
    manifest = json.loads(MANIFEST.read_text())

    assert manifest["domain"] == DOMAIN == "nature_remo_cloud"
    assert manifest["config_flow"] is True
    assert manifest["requirements"] == []
    assert manifest["iot_class"] == "cloud_polling"
    assert manifest["integration_type"] == "hub"


async def test_setup_and_unload(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    entry = await setup_integration(hass, aioclient_mock)

    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.data.devices.keys() == {"device-1", "device-2"}

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert hass.config_entries.async_loaded_entries(DOMAIN) == []


async def test_setup_sends_no_writes(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup_integration(hass, aioclient_mock)

    assert {call[0] for call in aioclient_mock.mock_calls} == {"GET"}


async def test_setup_auth_failure_starts_reauth(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_api(aioclient_mock)
    aioclient_mock.clear_requests()
    aioclient_mock.get(DEVICES_URL, status=401)
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_ACCESS_TOKEN: "bad"}, unique_id="user-1")
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert [flow["context"]["source"] for flow in hass.config_entries.flow.async_progress()] == [
        "reauth"
    ]


async def test_setup_unreachable_retries(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(DEVICES_URL, exc=TimeoutError())
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_ACCESS_TOKEN: "t"}, unique_id="user-1")
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_removing_the_entry_deletes_stored_functions(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, hass_storage: dict[str, Any]
) -> None:
    appliances = copy.deepcopy(load_fixture("appliances"))
    appliances[0]["settings"]["extra"] = {"humid": "continuous"}
    entry = await setup_integration(hass, aioclient_mock, appliances=appliances)
    key = f"{DOMAIN}.{entry.entry_id}"
    assert hass_storage[key]["data"] == {
        "choices": {"appliance-ac-1": {"warm": {"humid": "continuous"}}},
        "times": {},
    }

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert key not in hass_storage
