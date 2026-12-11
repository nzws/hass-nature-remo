"""Shared test fixtures."""

import json
from pathlib import Path
from typing import Any

import pytest
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.nature_remo_cloud.const import DOMAIN

FIXTURES = Path(__file__).parent / "fixtures"
BASE = "https://api.nature.global"
USER_URL = f"{BASE}/1/users/me"
DEVICES_URL = f"{BASE}/1/devices"
APPLIANCES_URL = f"{BASE}/1/appliances"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load the integration under test."""


def load_fixture(name: str) -> Any:
    """Return the parsed JSON of a fixture file."""
    return json.loads((FIXTURES / f"{name}.json").read_text())


def all_appliances() -> list[dict[str, Any]]:
    """Return the real appliances plus the hand-built light and TV ones."""
    return [*load_fixture("appliances"), *load_fixture("appliances_light_tv")]


def mock_api(
    mock: AiohttpClientMocker,
    *,
    appliances: list[dict[str, Any]] | None = None,
    devices: list[dict[str, Any]] | None = None,
) -> None:
    """Answer the three read endpoints, replacing earlier answers."""
    mock.clear_requests()
    mock.get(USER_URL, json=load_fixture("user"))
    mock.get(DEVICES_URL, json=load_fixture("devices") if devices is None else devices)
    mock.get(APPLIANCES_URL, json=all_appliances() if appliances is None else appliances)


async def setup_integration(
    hass: HomeAssistant,
    mock: AiohttpClientMocker,
    *,
    appliances: list[dict[str, Any]] | None = None,
    devices: list[dict[str, Any]] | None = None,
) -> MockConfigEntry:
    """Set up a config entry against a mocked API."""
    mock_api(mock, appliances=appliances, devices=devices)
    entry = MockConfigEntry(
        domain=DOMAIN, title="Test User", data={CONF_ACCESS_TOKEN: "token-abc"}, unique_id="user-1"
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
