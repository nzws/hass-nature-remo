"""Diagnostics for a config entry.

Ids, names, serial numbers, MAC addresses and the access token are left out
rather than redacted, so nothing identifying can slip through a new field.
"""

from collections.abc import Mapping
from dataclasses import fields, is_dataclass
from datetime import datetime, time
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from .api.models import (
    AirConAppliance,
    ApplianceBase,
    LightAppliance,
    OtherAppliance,
    RemoDevice,
    TvAppliance,
)
from .coordinator import NatureRemoConfigEntry

READINGS = ("temperature", "humidity", "illuminance", "motion")


def _plain(value: Any) -> Any:
    """Convert model values into JSON-compatible ones."""
    if is_dataclass(value) and not isinstance(value, type):
        return {
            "kind": type(value).__name__,
            **{item.name: _plain(getattr(value, item.name)) for item in fields(value)},
        }
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, tuple | list):
        return [_plain(item) for item in value]
    if isinstance(value, datetime | time):
        return value.isoformat()
    return value


def _device(device: RemoDevice) -> dict[str, Any]:
    return {
        "firmware_version": device.firmware_version,
        "readings": [name for name in READINGS if getattr(device, name) is not None],
    }


def _appliance(appliance: object) -> dict[str, Any]:
    info: dict[str, Any] = {"type": type(appliance).__name__}
    if isinstance(appliance, ApplianceBase):
        info["signals"] = len(appliance.signals)
    if isinstance(appliance, AirConAppliance):
        info |= {
            "manufacturer": appliance.manufacturer,
            "model_name": appliance.model_name,
            "temperature_unit": appliance.temperature_unit,
            "modes": _plain(appliance.modes),
            "extras": _plain(appliance.extras),
            "settings": _plain(appliance.settings),
        }
    elif isinstance(appliance, LightAppliance):
        info |= {"buttons": list(appliance.buttons), "power_on": appliance.power_on}
    elif isinstance(appliance, TvAppliance):
        info["buttons"] = list(appliance.buttons)
    elif isinstance(appliance, OtherAppliance):
        info["api_type"] = appliance.type
    return info


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: NatureRemoConfigEntry
) -> dict[str, Any]:
    """Return the state of the integration without identifying values."""
    if entry.state is not ConfigEntryState.LOADED:
        return {"loaded": False, "state": entry.state.value}
    coordinator = entry.runtime_data
    budget = coordinator.client.budget
    return {
        "connection_state": coordinator.connection_state.name,
        "skipped_polls": coordinator.skipped_polls,
        "rate_limit": {
            "remaining": budget.remaining,
            "reset_at": budget.reset_at.isoformat() if budget.reset_at else None,
        },
        "devices": [_device(device) for device in coordinator.data.devices.values()],
        "appliances": [_appliance(appliance) for appliance in coordinator.data.appliances.values()],
    }
