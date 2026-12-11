"""Tests for diagnostics and translations."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.nature_remo_cloud.const import DOMAIN
from custom_components.nature_remo_cloud.diagnostics import async_get_config_entry_diagnostics
from tests.conftest import DEVICES_URL, setup_integration

COMPONENT = Path(__file__).parent.parent / "custom_components" / "nature_remo_cloud"

PRIVATE_VALUES = (
    "token-abc",
    "user-1",
    "Test User",
    "device-1",
    "Remo 1",
    "SERIAL0001",
    "00:00:5e",
    "appliance-ac-1",
    "AC appliance 1",
    "signal-1",
    "Signal 1",
    "Subtitles",
)


async def test_diagnostics_content_and_redaction(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = await setup_integration(hass, aioclient_mock)

    result = await async_get_config_entry_diagnostics(hass, entry)

    text = json.dumps(result)
    for value in PRIVATE_VALUES:
        assert value not in text, value
    assert result["connection_state"] == "OK"
    assert result["skipped_polls"] == 0
    assert result["rate_limit"] == {"remaining": None, "reset_at": None}
    assert [device["firmware_version"] for device in result["devices"]] == [
        "Nature-2W3/2.2.0",
        "Remo-mini/2.0.62-gf5b5d27",
    ]
    assert result["devices"][0]["readings"] == ["temperature", "humidity"]
    aircon = result["appliances"][0]
    assert aircon["type"] == "AirConAppliance"
    assert aircon["model_name"] == "Daikin AC 097"
    assert aircon["settings"]["mode"] == "warm"
    assert [extra["id"] for extra in aircon["extras"]] == [
        "new_sleep",
        "hotwind",
        "humid",
        "dehumid",
        "powerful",
        "autoclean",
    ]
    assert aircon["modes"]["auto"]["temperature"]["kind"] == "RelativeTemperatures"
    assert result["appliances"][1] == {"type": "OtherAppliance", "api_type": "IR", "signals": 3}


def key_tree(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: key_tree(child) for key, child in value.items()}
    return None


def test_translations_have_same_keys() -> None:
    strings = json.loads((COMPONENT / "strings.json").read_text())
    english = json.loads((COMPONENT / "translations" / "en.json").read_text())
    japanese = json.loads((COMPONENT / "translations" / "ja.json").read_text())

    assert english == strings
    assert key_tree(japanese) == key_tree(strings)


def test_japanese_keeps_placeholders() -> None:
    def placeholders(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: placeholders(child) for key, child in value.items()}
        return sorted(re.findall(r"\{(\w+)\}", value))

    strings = json.loads((COMPONENT / "strings.json").read_text())
    japanese = json.loads((COMPONENT / "translations" / "ja.json").read_text())

    assert placeholders(japanese) == placeholders(strings)


def test_every_error_key_is_translated() -> None:
    exceptions = json.loads((COMPONENT / "strings.json").read_text())["exceptions"]
    used: set[str] = set()
    for source in COMPONENT.glob("*.py"):
        text = source.read_text()
        used |= set(re.findall(r'translation_domain=DOMAIN,\s*translation_key="(\w+)"', text))
        used |= set(re.findall(r'_validation_error\(\s*"(\w+)"', text))

    assert used >= {"rate_limited", "cannot_connect", "temperature_not_settable"}
    assert used <= set(exceptions)


@pytest.mark.parametrize("platform", ["switch", "select", "time", "number", "sensor"])
def test_translated_entities_have_icons(platform: str) -> None:
    strings = json.loads((COMPONENT / "strings.json").read_text())
    icons = json.loads((COMPONENT / "icons.json").read_text())

    assert set(icons["entity"][platform]) == set(strings["entity"][platform])


async def test_diagnostics_for_an_entry_that_failed_to_load(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(DEVICES_URL, exc=TimeoutError())
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_ACCESS_TOKEN: "token-abc"}, unique_id="u")
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await async_get_config_entry_diagnostics(hass, entry)

    assert result == {"loaded": False, "state": "setup_retry"}
