"""Domain models of the Nature API and the parsers that build them.

Parsing happens once, here. The rest of the integration trusts these types.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, time
from types import MappingProxyType
from typing import Any, cast

from . import generated as wire


@dataclass(frozen=True, slots=True)
class TemperatureValue:
    """A temperature the API offers, with the exact string to send back."""

    value: float
    raw: str


@dataclass(frozen=True, slots=True)
class AbsoluteTemperatures:
    """Set points."""

    values: tuple[TemperatureValue, ...]


@dataclass(frozen=True, slots=True)
class RelativeTemperatures:
    """Offsets around the unit's own target."""

    values: tuple[TemperatureValue, ...]


@dataclass(frozen=True, slots=True)
class NoTemperature:
    """The mode has no settable temperature."""


type TemperatureRange = AbsoluteTemperatures | RelativeTemperatures | NoTemperature


@dataclass(frozen=True, slots=True)
class AirConMode:
    """What one operation mode offers. An empty string option means automatic."""

    temperature: TemperatureRange
    volumes: tuple[str, ...]
    directions: tuple[str, ...]
    directions_h: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ExtraOption:
    """One choice of a vendor-specific function."""

    value: str
    text: str
    default: bool


@dataclass(frozen=True, slots=True)
class ToggleExtra:
    """A vendor-specific function that is either off or on."""

    id: str
    text: str
    description: str
    available: bool
    default_on: bool


@dataclass(frozen=True, slots=True)
class ChoiceExtra:
    """A vendor-specific function with several options."""

    id: str
    text: str
    description: str
    available: bool
    options: tuple[ExtraOption, ...]


@dataclass(frozen=True, slots=True)
class TimeExtra:
    """A vendor-specific function that takes a time of day."""

    id: str
    text: str
    description: str
    available: bool
    default_time: time | None


@dataclass(frozen=True, slots=True)
class UnknownExtra:
    """A vendor-specific function of a type this integration does not know."""

    id: str
    text: str
    description: str
    available: bool
    type: str


type AirConExtra = ToggleExtra | ChoiceExtra | TimeExtra | UnknownExtra


@dataclass(frozen=True, slots=True)
class AirConSettings:
    """The last settings sent to an air conditioner."""

    mode: str
    temperature: str
    temperature_unit: str
    volume: str
    direction: str
    direction_h: str
    power_on: bool
    extras: Mapping[str, str]
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class Signal:
    """A learned infrared signal."""

    id: str
    name: str
    image: str


@dataclass(frozen=True, slots=True)
class ApplianceBase:
    """Fields every supported appliance has."""

    id: str
    nickname: str
    device_id: str | None
    signals: tuple[Signal, ...]


@dataclass(frozen=True, slots=True)
class AirConAppliance(ApplianceBase):
    """An air conditioner."""

    manufacturer: str | None
    model_name: str | None
    temperature_unit: str
    modes: Mapping[str, AirConMode]
    extras: tuple[AirConExtra, ...]
    settings: AirConSettings


@dataclass(frozen=True, slots=True)
class LightAppliance(ApplianceBase):
    """A light with preset buttons."""

    buttons: tuple[str, ...]
    power_on: bool | None


@dataclass(frozen=True, slots=True)
class TvAppliance(ApplianceBase):
    """A TV with preset buttons."""

    buttons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class OtherAppliance(ApplianceBase):
    """An appliance of any other type. Only its learned signals are used."""

    type: str


@dataclass(frozen=True, slots=True)
class MalformedAppliance:
    """An appliance the API returned in a shape that could not be parsed.

    Its signal ids are kept, as far as they can be read, so that they still
    count when checking that no two appliances share a signal.
    """

    id: str
    signal_ids: tuple[str, ...]


type Appliance = (
    AirConAppliance | LightAppliance | TvAppliance | OtherAppliance | MalformedAppliance
)


@dataclass(frozen=True, slots=True)
class SensorReading:
    """The newest value of one Remo sensor."""

    value: float
    created_at: datetime


@dataclass(frozen=True, slots=True)
class RemoDevice:
    """A Nature Remo unit."""

    id: str
    name: str
    firmware_version: str
    serial_number: str
    mac_address: str
    temperature: SensorReading | None
    humidity: SensorReading | None
    illuminance: SensorReading | None
    motion: SensorReading | None


@dataclass(frozen=True, slots=True)
class User:
    """The account a token belongs to."""

    id: str
    nickname: str


def nearest(values: tuple[TemperatureValue, ...], target: float) -> TemperatureValue:
    """Return the offered value closest to target."""
    return min(values, key=lambda candidate: abs(candidate.value - target))


def parse_user(raw: object) -> User:
    """Parse the response of GET /1/users/me."""
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
        raise ValueError("expected a user object with an id")
    return User(id=raw["id"], nickname=_text(raw.get("nickname")))


def _elements(raw: object, what: str) -> list[dict[str, Any]]:
    """Return the objects of a list response.

    The API sends null for an empty list. An element without an id, or two
    elements with the same id, fail the whole response: dropping or merging
    them would make something the API still lists look deleted, and its
    device would be removed.
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"expected a list of {what}")
    for element in raw:
        if not isinstance(element, dict) or not _is_id(element.get("id")):
            raise ValueError(f"an element in the list of {what} has no id")
    if len({element["id"] for element in raw}) != len(raw):
        raise ValueError(f"duplicate ids in the list of {what}")
    return raw


def parse_devices(raw: object) -> tuple[RemoDevice, ...]:
    """Parse the response of GET /1/devices."""
    return tuple(
        _device(cast(wire.DeviceResponse, element)) for element in _elements(raw, "devices")
    )


def parse_appliances(raw: object) -> tuple[Appliance, ...]:
    """Parse the response of GET /1/appliances.

    Every element is represented, as MalformedAppliance when it cannot be parsed.
    """
    return tuple(parse_appliance(element) for element in _elements(raw, "appliances"))


def parse_appliance(raw: object) -> Appliance:
    """Parse one appliance object."""
    if not isinstance(raw, dict) or not _is_id(raw.get("id")):
        raise ValueError("expected an appliance object with an id")
    appliance_id: str = raw["id"]
    try:
        return _appliance(cast(wire.ApplianceResponse, raw))
    except KeyError, TypeError, ValueError, AttributeError:
        return MalformedAppliance(
            id=appliance_id, signal_ids=tuple(signal.id for signal in _signals(raw.get("signals")))
        )


def _is_id(value: object) -> bool:
    """Return whether a value can identify something and be put in a request path."""
    return isinstance(value, str) and value not in ("", ".", "..")


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _strings(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str))


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    # Home Assistant rejects a timestamp without a zone. The API speaks UTC.
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _reading(events: Mapping[str, Any], key: str) -> SensorReading | None:
    event = events.get(key)
    if not isinstance(event, dict):
        return None
    value = event.get("val")
    created_at = _timestamp(event.get("created_at"))
    if isinstance(value, bool) or not isinstance(value, int | float) or created_at is None:
        return None
    if not math.isfinite(value):
        return None
    return SensorReading(value=float(value), created_at=created_at)


def _device(raw: wire.DeviceResponse) -> RemoDevice:
    events = raw.get("newest_events")
    if not isinstance(events, dict):
        events = {}
    return RemoDevice(
        id=raw["id"],
        name=_text(raw.get("name")),
        firmware_version=_text(raw.get("firmware_version")),
        serial_number=_text(raw.get("serial_number")),
        mac_address=_text(raw.get("mac_address")),
        temperature=_reading(events, "te"),
        humidity=_reading(events, "hu"),
        illuminance=_reading(events, "il"),
        motion=_reading(events, "mo"),
    )


def _signals(raw: object) -> tuple[Signal, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(
        Signal(id=item["id"], name=_text(item.get("name")), image=_text(item.get("image")))
        for item in raw
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    )


def _button_names(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(
        item["name"] for item in raw if isinstance(item, dict) and isinstance(item.get("name"), str)
    )


def _temperature_range(raw: object) -> TemperatureRange:
    values: list[TemperatureValue] = []
    for item in _strings(raw):
        try:
            number = float(item)
        except ValueError:
            continue
        if math.isfinite(number):
            values.append(TemperatureValue(value=number, raw=item))
    if not values:
        return NoTemperature()
    ordered = tuple(sorted(values, key=lambda candidate: candidate.value))
    if any(candidate.value == 0 for candidate in ordered):
        return RelativeTemperatures(ordered)
    return AbsoluteTemperatures(ordered)


def _mode(raw: wire.RangeResponseMode) -> AirConMode:
    return AirConMode(
        temperature=_temperature_range(raw.get("temp")),
        volumes=_strings(raw.get("vol")),
        directions=_strings(raw.get("dir")),
        directions_h=_strings(raw.get("dirh")),
    )


def _extra(raw: wire.AirConExtraResponse) -> AirConExtra:
    extra_id = raw["id"]
    text = _text(raw.get("text"))
    description = _text(raw.get("description"))
    available = raw.get("availability") == "available"
    kind = _text(raw.get("type"))
    if kind == "time":
        default_time: time | None
        try:
            default_time = time.fromisoformat(_text(raw.get("defaultTime")))
        except ValueError:
            default_time = None
        return TimeExtra(extra_id, text, description, available, default_time)
    if kind == "choice":
        raw_options = raw.get("options")
        options = tuple(
            ExtraOption(
                value=option["value"],
                text=_text(option.get("text")),
                default=option.get("default") is True,
            )
            for option in (raw_options if isinstance(raw_options, list) else [])
            if isinstance(option, dict) and isinstance(option.get("value"), str)
        )
        if {option.value for option in options} == {"off", "on"}:
            default_on = any(option.default and option.value == "on" for option in options)
            return ToggleExtra(extra_id, text, description, available, default_on)
        return ChoiceExtra(extra_id, text, description, available, options)
    return UnknownExtra(extra_id, text, description, available, kind)


def _extras(raw: object) -> tuple[AirConExtra, ...]:
    extras = tuple(
        _extra(cast(wire.AirConExtraResponse, extra))
        for extra in (raw if isinstance(raw, list) else [])
        if isinstance(extra, dict) and isinstance(extra.get("id"), str)
    )
    # Two functions with one id could not be told apart when a command is sent.
    if len({extra.id for extra in extras}) != len(extras):
        raise ValueError("two extras share an id")
    return extras


def _settings(raw: wire.AirconSettingsResponse) -> AirConSettings:
    raw_extras = raw.get("extra")
    extras = (
        {key: value for key, value in raw_extras.items() if isinstance(value, str)}
        if isinstance(raw_extras, dict)
        else {}
    )
    mode = raw["mode"]
    if not isinstance(mode, str):
        raise TypeError("settings without a mode")
    return AirConSettings(
        mode=mode,
        temperature=_text(raw.get("temp")),
        temperature_unit=_text(raw.get("temp_unit")),
        volume=_text(raw.get("vol")),
        direction=_text(raw.get("dir")),
        direction_h=_text(raw.get("dirh")),
        power_on=raw.get("button") != "power-off",
        extras=MappingProxyType(extras),
        updated_at=_timestamp(raw.get("updated_at")),
    )


def _appliance(raw: wire.ApplianceResponse) -> Appliance:
    appliance_id = raw["id"]
    nickname = _text(raw.get("nickname"))
    kind = raw["type"]
    device = raw.get("device")
    device_id = device.get("id") if isinstance(device, dict) else None
    if not isinstance(device_id, str):
        device_id = None
    signals = _signals(raw.get("signals"))

    if kind == "AC":
        aircon = raw["aircon"]
        settings = raw["settings"]
        if not isinstance(aircon, dict) or not isinstance(settings, dict):
            raise TypeError("air conditioner without range or settings")
        air_range = aircon["range"]
        modes = air_range["modes"] or {}
        raw_extras = air_range.get("extras") or []
        model = raw.get("model")
        return AirConAppliance(
            id=appliance_id,
            nickname=nickname,
            device_id=device_id,
            signals=signals,
            manufacturer=(_text(model.get("manufacturer")) or None)
            if isinstance(model, dict)
            else None,
            model_name=(_text(model.get("name")) or None) if isinstance(model, dict) else None,
            temperature_unit=_text(aircon.get("tempUnit")),
            modes=MappingProxyType({name: _mode(mode) for name, mode in modes.items()}),
            extras=_extras(raw_extras),
            settings=_settings(settings),
        )
    if kind == "LIGHT":
        light = raw["light"]
        if not isinstance(light, dict):
            raise TypeError("light without buttons")
        state = light.get("state")
        power = state.get("power") if isinstance(state, dict) else None
        return LightAppliance(
            id=appliance_id,
            nickname=nickname,
            device_id=device_id,
            signals=signals,
            buttons=_button_names(light.get("buttons")),
            power_on={"on": True, "off": False}.get(power) if isinstance(power, str) else None,
        )
    if kind == "TV":
        tv = raw["tv"]
        if not isinstance(tv, dict):
            raise TypeError("TV without buttons")
        return TvAppliance(
            id=appliance_id,
            nickname=nickname,
            device_id=device_id,
            signals=signals,
            buttons=_button_names(tv.get("buttons")),
        )
    return OtherAppliance(
        id=appliance_id, nickname=nickname, device_id=device_id, signals=signals, type=_text(kind)
    )
