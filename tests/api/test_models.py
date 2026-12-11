"""Tests for parsing API responses into domain models."""

import copy
from datetime import time
from typing import Any

import pytest

from custom_components.nature_remo_cloud.api.models import (
    AbsoluteTemperatures,
    AirConAppliance,
    ChoiceExtra,
    LightAppliance,
    MalformedAppliance,
    NoTemperature,
    OtherAppliance,
    RelativeTemperatures,
    TimeExtra,
    ToggleExtra,
    TvAppliance,
    UnknownExtra,
    nearest,
    parse_appliance,
    parse_appliances,
    parse_devices,
    parse_user,
)
from tests.conftest import load_fixture


def raw_aircon() -> dict[str, Any]:
    raw: dict[str, Any] = copy.deepcopy(load_fixture("appliances")[0])
    return raw


def aircon(raw: dict[str, Any] | None = None) -> AirConAppliance:
    appliance = parse_appliance(raw if raw is not None else raw_aircon())
    assert isinstance(appliance, AirConAppliance)
    return appliance


def test_real_aircon_modes() -> None:
    modes = aircon().modes

    auto = modes["auto"].temperature
    assert isinstance(auto, RelativeTemperatures)
    assert len(auto.values) == 33
    assert auto.values[0].raw == "-8"
    assert auto.values[-1].raw == "8"

    cool = modes["cool"].temperature
    assert isinstance(cool, AbsoluteTemperatures)
    assert (cool.values[0].raw, cool.values[-1].raw) == ("18", "32")

    warm = modes["warm"].temperature
    assert isinstance(warm, AbsoluteTemperatures)
    assert (warm.values[0].raw, warm.values[-1].raw) == ("14", "30")

    assert isinstance(modes["dry"].temperature, NoTemperature)
    assert isinstance(modes["blow"].temperature, NoTemperature)


def test_temperature_raw_strings_round_trip() -> None:
    raw = raw_aircon()
    cool = aircon(raw).modes["cool"].temperature
    assert isinstance(cool, AbsoluteTemperatures)

    assert [v.raw for v in cool.values] == raw["aircon"]["range"]["modes"]["cool"]["temp"]
    assert nearest(cool.values, 22.2).raw == "22"
    assert nearest(cool.values, 99).raw == "32"


def test_empty_string_volume_is_kept() -> None:
    raw = raw_aircon()
    raw["aircon"]["range"]["modes"]["cool"]["vol"] = ["", "1"]
    modes = aircon(raw).modes

    assert modes["cool"].volumes == ("", "1")
    assert modes["dry"].volumes == ("",)


def test_real_extras() -> None:
    extras = {extra.id: extra for extra in aircon().extras}

    assert list(extras) == ["new_sleep", "hotwind", "humid", "dehumid", "powerful", "autoclean"]
    new_sleep = extras["new_sleep"]
    assert isinstance(new_sleep, TimeExtra)
    assert new_sleep.default_time == time(21, 0)
    for extra_id in ("hotwind", "powerful", "autoclean"):
        assert isinstance(extras[extra_id], ToggleExtra)
    for extra_id in ("humid", "dehumid"):
        choice = extras[extra_id]
        assert isinstance(choice, ChoiceExtra)
        assert len(choice.options) == 6
    humid = extras["humid"]
    assert isinstance(humid, ChoiceExtra)
    assert [o.value for o in humid.options] == ["off", "40%", "45%", "50%", "continuous", "beauty"]
    assert humid.options[0].default is True
    assert {i: e.available for i, e in extras.items()} == {
        "new_sleep": True,
        "hotwind": True,
        "humid": True,
        "dehumid": False,
        "powerful": True,
        "autoclean": False,
    }


def test_unknown_extra_type_is_kept() -> None:
    raw = raw_aircon()
    raw["aircon"]["range"]["extras"][0]["type"] = "slider"

    extra = aircon(raw).extras[0]

    assert isinstance(extra, UnknownExtra)
    assert extra.type == "slider"


@pytest.mark.parametrize(("button", "power_on"), [("power-off", False), ("", True)])
def test_settings_power(button: str, power_on: bool) -> None:
    raw = raw_aircon()
    raw["settings"]["button"] = button

    assert aircon(raw).settings.power_on is power_on


def test_settings_fields() -> None:
    settings = aircon().settings

    assert (settings.mode, settings.temperature, settings.temperature_unit) == ("warm", "22", "c")
    assert (settings.volume, settings.direction, settings.direction_h) == ("auto", "auto", "auto")
    assert settings.extras == {}
    assert settings.updated_at is not None


def test_settings_extras_are_read() -> None:
    raw = raw_aircon()
    raw["settings"]["extra"] = {"powerful": "on"}

    assert aircon(raw).settings.extras == {"powerful": "on"}


def test_aircon_identity() -> None:
    appliance = aircon()

    assert appliance.id == "appliance-ac-1"
    assert appliance.nickname == "AC appliance 1"
    assert appliance.device_id == "device-1"
    assert appliance.manufacturer == "Daikin"
    assert appliance.model_name == "Daikin AC 097"
    assert appliance.temperature_unit == "c"


def test_ir_appliance_signals() -> None:
    appliance = parse_appliance(load_fixture("appliances")[1])

    assert isinstance(appliance, OtherAppliance)
    assert [(s.id, s.name) for s in appliance.signals] == [
        ("signal-1", "Signal 1"),
        ("signal-2", "Signal 2"),
        ("signal-3", "Signal 3"),
    ]


def test_light_and_tv() -> None:
    light, toggle_light, tv = parse_appliances(load_fixture("appliances_light_tv"))

    assert isinstance(light, LightAppliance)
    assert light.power_on is False
    assert light.buttons == ("on", "off", "on-100", "night", "bright-up", "bright-down")
    assert isinstance(toggle_light, LightAppliance)
    assert toggle_light.buttons == ("onoff",)
    assert isinstance(tv, TvAppliance)
    assert tv.buttons == ("power", "vol-up", "vol-down", "ch-up", "ch-down", "mute")
    assert [s.name for s in tv.signals] == ["Subtitles"]


def test_unknown_type_keeps_its_signals() -> None:
    raw = copy.deepcopy(load_fixture("appliances")[1])
    raw["type"] = "EL_SMART_METER"

    appliance = parse_appliance(raw)

    assert isinstance(appliance, OtherAppliance)
    assert appliance.type == "EL_SMART_METER"
    assert len(appliance.signals) == 3


def test_malformed_appliance_keeps_id() -> None:
    raws = copy.deepcopy(load_fixture("appliances"))
    raws[0]["aircon"] = "oops"

    first, second = parse_appliances(raws)

    assert first == MalformedAppliance(id="appliance-ac-1", signal_ids=())
    assert isinstance(second, OtherAppliance)


@pytest.mark.parametrize(
    "junk", ["junk", None, {"nickname": "no id"}, {"id": 5}, {"id": ""}, {"id": "."}, {"id": ".."}]
)
def test_element_without_id_fails_the_whole_list(junk: object) -> None:
    """Dropping it would make a listed appliance look deleted."""
    with pytest.raises(ValueError, match="id"):
        parse_appliances([*load_fixture("appliances"), junk])
    with pytest.raises(ValueError, match="id"):
        parse_devices([*load_fixture("devices"), junk])


def test_null_lists_are_empty() -> None:
    assert parse_appliances(None) == ()
    assert parse_devices(None) == ()


@pytest.mark.parametrize(
    "path", [("settings", "mode"), ("aircon", "range"), ("aircon", "range", "modes", "cool")]
)
def test_wrong_typed_aircon_fields_are_malformed(path: tuple[str, ...]) -> None:
    raw = raw_aircon()
    target: Any = raw
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = 5

    assert parse_appliance(raw) == MalformedAppliance(id="appliance-ac-1", signal_ids=())


def test_wrong_typed_parent_device_id_is_ignored() -> None:
    raw = raw_aircon()
    raw["device"]["id"] = 5

    assert aircon(raw).device_id is None


def test_toggle_extra_default() -> None:
    raw = raw_aircon()
    options = raw["aircon"]["range"]["extras"][1]["options"]
    options[0]["default"] = False
    options[1]["default"] = True

    extras = aircon(raw).extras

    hotwind, powerful = extras[1], extras[4]
    assert isinstance(hotwind, ToggleExtra)
    assert hotwind.default_on is True
    assert isinstance(powerful, ToggleExtra)
    assert powerful.default_on is False


def _add_future_field(value: Any) -> Any:
    if isinstance(value, dict):
        return {**{k: _add_future_field(v) for k, v in value.items()}, "future_field": 1}
    if isinstance(value, list):
        return [_add_future_field(v) for v in value]
    return value


def test_unknown_keys_ignored() -> None:
    for name in ("appliances", "appliances_light_tv"):
        raws = load_fixture(name)
        # range.modes is a map keyed by mode name, so a key added there is a mode, not a field.
        expected = parse_appliances(raws)
        noisy = _add_future_field(raws)
        for raw in noisy:
            if raw.get("aircon"):
                del raw["aircon"]["range"]["modes"]["future_field"]
        assert parse_appliances(noisy) == expected
    devices = load_fixture("devices")
    noisy_devices = _add_future_field(devices)
    for raw in noisy_devices:
        del raw["newest_events"]["future_field"]
    assert parse_devices(noisy_devices) == parse_devices(devices)


def test_devices() -> None:
    lapis, mini = parse_devices(load_fixture("devices"))

    assert (lapis.id, lapis.name) == ("device-1", "Remo 1")
    assert lapis.firmware_version == "Nature-2W3/2.2.0"
    assert lapis.serial_number == "SERIAL0001"
    assert lapis.temperature is not None
    assert lapis.humidity is not None
    assert lapis.illuminance is None
    assert lapis.motion is None
    assert mini.temperature is not None
    assert mini.humidity is None


def test_device_reading_values() -> None:
    raws = copy.deepcopy(load_fixture("devices"))
    raws[0]["newest_events"] = {
        "te": {"val": 21.5, "created_at": "2026-12-11T10:00:00Z"},
        "mo": {"val": 1, "created_at": "2026-12-11T09:30:00Z"},
        "il": {"val": 120, "created_at": "2026-12-11T10:00:00Z"},
    }

    device = parse_devices(raws)[0]

    assert device.temperature is not None
    assert device.temperature.value == 21.5
    assert device.temperature.created_at.isoformat() == "2026-12-11T10:00:00+00:00"
    assert device.illuminance is not None
    assert device.illuminance.value == 120
    assert device.motion is not None
    assert device.motion.created_at.isoformat() == "2026-12-11T09:30:00+00:00"
    assert device.humidity is None


def test_user() -> None:
    user = parse_user(load_fixture("user"))

    assert (user.id, user.nickname) == ("user-1", "Test User")


@pytest.mark.parametrize("raw", [{"message": "x"}, "text"])
def test_non_list_raises(raw: object) -> None:
    with pytest.raises(ValueError, match="list"):
        parse_appliances(raw)
    with pytest.raises(ValueError, match="list"):
        parse_devices(raw)


@pytest.mark.parametrize("raw", [[], {}, {"nickname": "x"}, {"id": 5}])
def test_user_without_id_raises(raw: object) -> None:
    with pytest.raises(ValueError, match="user"):
        parse_user(raw)


def test_naive_timestamp_is_read_as_utc() -> None:
    raws = copy.deepcopy(load_fixture("devices"))
    raws[0]["newest_events"]["mo"] = {"val": 1, "created_at": "2026-12-11T09:30:00"}

    motion = parse_devices(raws)[0].motion

    assert motion is not None
    assert motion.created_at.isoformat() == "2026-12-11T09:30:00+00:00"


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_reading_is_dropped(value: float) -> None:
    raws = copy.deepcopy(load_fixture("devices"))
    raws[0]["newest_events"]["te"]["val"] = value

    assert parse_devices(raws)[0].temperature is None


def test_non_finite_temperature_options_are_ignored() -> None:
    raw = raw_aircon()
    raw["aircon"]["range"]["modes"]["cool"]["temp"] = ["nan", "inf", "-inf", "18", "19"]

    cool = aircon(raw).modes["cool"].temperature

    assert isinstance(cool, AbsoluteTemperatures)
    assert [v.raw for v in cool.values] == ["18", "19"]


def test_duplicate_ids_fail_the_whole_list() -> None:
    """Collapsing them would make one of two listed devices look deleted."""
    appliances = load_fixture("appliances")
    devices = load_fixture("devices")

    with pytest.raises(ValueError, match="duplicate"):
        parse_appliances([*appliances, {**appliances[1], "id": appliances[0]["id"]}])
    with pytest.raises(ValueError, match="duplicate"):
        parse_devices([*devices, {**devices[1], "id": devices[0]["id"]}])


def test_malformed_appliance_keeps_its_signal_ids() -> None:
    """They still take part in the check that no two appliances share a signal."""
    raw = raw_aircon()
    raw["aircon"] = None
    raw["signals"] = [{"id": "s-1", "name": "x", "image": "i"}, {"id": 5}, "junk"]

    assert parse_appliance(raw) == MalformedAppliance(id="appliance-ac-1", signal_ids=("s-1",))


def test_duplicate_extra_ids_make_the_appliance_malformed() -> None:
    """Otherwise a control labelled as one function would send the other."""
    raw = raw_aircon()
    extras = raw["aircon"]["range"]["extras"]
    extras[1]["id"] = extras[4]["id"]

    assert isinstance(parse_appliance(raw), MalformedAppliance)
