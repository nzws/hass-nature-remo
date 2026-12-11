"""Climate entity for air conditioners."""

import itertools
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from homeassistant.components.climate import ClimateEntity
from homeassistant.components.climate.const import (
    ATTR_HVAC_MODE,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.unit_conversion import TemperatureConverter, TemperatureDeltaConverter

from .api.client import AirConChange
from .api.models import (
    AbsoluteTemperatures,
    AirConAppliance,
    AirConMode,
    TemperatureValue,
    nearest,
)
from .const import AUTO_LABEL, DOMAIN
from .coordinator import NatureRemoConfigEntry, NatureRemoCoordinator, Snapshot
from .entity import ApplianceEntity, async_add_for_new

PARALLEL_UPDATES = 0

HVAC_MODE_BY_API: Mapping[str, HVACMode] = {
    "cool": HVACMode.COOL,
    "warm": HVACMode.HEAT,
    "dry": HVACMode.DRY,
    "blow": HVACMode.FAN_ONLY,
    "auto": HVACMode.AUTO,
}
API_MODE_BY_HVAC: Mapping[HVACMode, str] = {hvac: api for api, hvac in HVAC_MODE_BY_API.items()}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NatureRemoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a climate entity for every air conditioner."""
    coordinator = entry.runtime_data

    def make(snapshot: Snapshot) -> dict[str, Entity]:
        return {
            f"{appliance.id}_climate": NatureRemoClimate(coordinator, appliance.id)
            for appliance in snapshot.appliances.values()
            if isinstance(appliance, AirConAppliance)
        }

    entry.async_on_unload(async_add_for_new(coordinator, async_add_entities, make))


def option_labels(options: tuple[str, ...]) -> dict[str, str]:
    """Map the label shown for each option to the string the API expects.

    The API uses the empty string for "automatic".
    """
    return {option or AUTO_LABEL: option for option in options}


def keep_off(appliance: AirConAppliance, change: AirConChange) -> AirConChange:
    """Make a change that does not ask for power leave a stopped unit stopped.

    Sent with button=power-off, the API stores the fields and the unit stays off.
    """
    if not appliance.settings.power_on and change.power_on is None:
        return replace(change, power_on=False)
    return change


def _validation_error(key: str, **placeholders: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN, translation_key=key, translation_placeholders=placeholders
    )


def _absolute_ranges(appliance: AirConAppliance) -> list[tuple[TemperatureValue, ...]]:
    return [
        mode.temperature.values
        for mode in appliance.modes.values()
        if isinstance(mode.temperature, AbsoluteTemperatures)
    ]


class NatureRemoClimate(ApplianceEntity[AirConAppliance], ClimateEntity):
    """An air conditioner.

    The target temperature is always an absolute set point. Modes whose
    temperature list is relative or empty report no target.
    """

    _attr_name = None
    _attr_translation_key = "aircon"

    def __init__(self, coordinator: NatureRemoCoordinator, appliance_id: str) -> None:
        super().__init__(coordinator, appliance_id, "climate", AirConAppliance)

    @property
    def _mode(self) -> AirConMode | None:
        appliance = self.appliance
        return appliance.modes.get(appliance.settings.mode) if appliance else None

    @property
    def supported_features(self) -> ClimateEntityFeature:
        """Return the features of the current mode.

        The target temperature feature is declared whenever any mode has set
        points: Home Assistant checks it before a set_temperature call that
        also changes the mode reaches this entity.
        """
        features = ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
        appliance = self.appliance
        if appliance and _absolute_ranges(appliance):
            features |= ClimateEntityFeature.TARGET_TEMPERATURE
        mode = self._mode
        if mode:
            if len(mode.volumes) > 1:
                features |= ClimateEntityFeature.FAN_MODE
            if len(mode.directions) > 1:
                features |= ClimateEntityFeature.SWING_MODE
            if len(mode.directions_h) > 1:
                features |= ClimateEntityFeature.SWING_HORIZONTAL_MODE
        return features

    @property
    def hvac_modes(self) -> list[HVACMode]:
        """Return the modes both the appliance and Home Assistant know."""
        appliance = self.appliance
        if appliance is None:
            return [HVACMode.OFF]
        return [
            HVACMode.OFF,
            *(HVAC_MODE_BY_API[api] for api in appliance.modes if api in HVAC_MODE_BY_API),
        ]

    @property
    def hvac_mode(self) -> HVACMode | None:
        """Return the mode, or None for an API mode Home Assistant has no name for."""
        appliance = self.appliance
        if appliance is None:
            return None
        if not appliance.settings.power_on:
            return HVACMode.OFF
        return HVAC_MODE_BY_API.get(appliance.settings.mode)

    @property
    def native_temperature_unit(self) -> str:
        """Return the unit the appliance works in."""
        appliance = self.appliance
        if appliance and appliance.temperature_unit == "f":
            return UnitOfTemperature.FAHRENHEIT
        return UnitOfTemperature.CELSIUS

    @property
    def native_target_temperature(self) -> float | None:
        """Return the set point, if the current mode has one."""
        appliance = self.appliance
        mode = self._mode
        if appliance is None or mode is None:
            return None
        if not isinstance(mode.temperature, AbsoluteTemperatures):
            return None
        try:
            return float(appliance.settings.temperature)
        except ValueError:
            return None

    @property
    def native_current_temperature(self) -> float | None:
        """Return the room temperature measured by the Remo, in the appliance's unit."""
        appliance = self.appliance
        device = (
            self.coordinator.data.devices.get(appliance.device_id)
            if appliance and appliance.device_id
            else None
        )
        if device is None or device.temperature is None:
            return None
        return TemperatureConverter.convert(
            device.temperature.value, UnitOfTemperature.CELSIUS, self.native_temperature_unit
        )

    @property
    def current_humidity(self) -> float | None:
        """Return the room humidity measured by the Remo."""
        appliance = self.appliance
        device = (
            self.coordinator.data.devices.get(appliance.device_id)
            if appliance and appliance.device_id
            else None
        )
        return device.humidity.value if device and device.humidity else None

    @property
    def min_temp(self) -> float:
        """Return the lowest set point of any mode."""
        ranges = _absolute_ranges(self.appliance) if self.appliance else []
        return min((values[0].value for values in ranges), default=super().min_temp)

    @property
    def max_temp(self) -> float:
        """Return the highest set point of any mode."""
        ranges = _absolute_ranges(self.appliance) if self.appliance else []
        return max((values[-1].value for values in ranges), default=super().max_temp)

    @property
    def target_temperature_step(self) -> float | None:
        """Return the smallest step between two offered set points."""
        ranges = _absolute_ranges(self.appliance) if self.appliance else []
        steps = [
            later.value - earlier.value
            for values in ranges
            for earlier, later in itertools.pairwise(values)
        ]
        if not steps:
            return None
        # Home Assistant converts the range to the display unit but not the step.
        step = TemperatureDeltaConverter.convert(
            min(steps), self.native_temperature_unit, self.hass.config.units.temperature_unit
        )
        return round(step, 2)

    # Home Assistant before 2026.11 reads the unprefixed names.
    if not hasattr(ClimateEntity, "native_target_temperature"):
        temperature_unit = native_temperature_unit
        target_temperature = native_target_temperature
        current_temperature = native_current_temperature

    @property
    def fan_modes(self) -> list[str] | None:
        """Return the fan volumes of the current mode."""
        mode = self._mode
        return list(option_labels(mode.volumes)) if mode else None

    @property
    def fan_mode(self) -> str | None:
        """Return the fan volume."""
        appliance = self.appliance
        return (appliance.settings.volume or AUTO_LABEL) if appliance else None

    @property
    def swing_modes(self) -> list[str] | None:
        """Return the vertical directions of the current mode."""
        mode = self._mode
        return list(option_labels(mode.directions)) if mode else None

    @property
    def swing_mode(self) -> str | None:
        """Return the vertical direction."""
        appliance = self.appliance
        return (appliance.settings.direction or AUTO_LABEL) if appliance else None

    @property
    def swing_horizontal_modes(self) -> list[str] | None:
        """Return the horizontal directions of the current mode."""
        mode = self._mode
        return list(option_labels(mode.directions_h)) if mode else None

    @property
    def swing_horizontal_mode(self) -> str | None:
        """Return the horizontal direction."""
        appliance = self.appliance
        return (appliance.settings.direction_h or AUTO_LABEL) if appliance else None

    async def _update(self, build: Callable[[AirConAppliance], AirConChange]) -> None:
        await self.coordinator.async_update_aircon(self._appliance_id, build)

    async def async_turn_on(self) -> None:
        """Start the unit in its last mode."""
        await self._update(lambda _appliance: AirConChange(power_on=True))

    async def async_turn_off(self) -> None:
        """Stop the unit."""
        await self._update(lambda _appliance: AirConChange(power_on=False))

    async def async_toggle(self) -> None:
        """Start or stop the unit, decided from its state when the command is sent."""
        await self._update(lambda appliance: AirConChange(power_on=not appliance.settings.power_on))

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Change the mode. Any mode other than off also starts the unit."""
        if hvac_mode is HVACMode.OFF:
            await self.async_turn_off()
            return

        def build(appliance: AirConAppliance) -> AirConChange:
            return AirConChange(mode=_api_mode(appliance, hvac_mode), power_on=True)

        await self._update(build)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set the target temperature, optionally together with the mode."""
        temperature: float | None = kwargs.get(ATTR_TEMPERATURE)
        hvac_mode: HVACMode | None = kwargs.get(ATTR_HVAC_MODE)

        def build(appliance: AirConAppliance) -> AirConChange:
            if hvac_mode is HVACMode.OFF:
                change = AirConChange(power_on=False)
                api_mode = appliance.settings.mode
            elif hvac_mode is not None:
                api_mode = _api_mode(appliance, hvac_mode)
                change = AirConChange(mode=api_mode, power_on=True)
            else:
                change = AirConChange()
                api_mode = appliance.settings.mode
            if temperature is None:
                return keep_off(appliance, change)
            destination = appliance.modes.get(api_mode)
            if destination is None or not isinstance(destination.temperature, AbsoluteTemperatures):
                raise _validation_error("temperature_not_settable")
            raw = nearest(destination.temperature.values, temperature).raw
            return keep_off(appliance, replace(change, temperature=raw))

        await self._update(build)

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        """Set the fan volume."""
        await self._update(
            lambda appliance: keep_off(
                appliance,
                AirConChange(volume=_option(appliance, lambda mode: mode.volumes, fan_mode)),
            )
        )

    async def async_set_swing_mode(self, swing_mode: str) -> None:
        """Set the vertical direction."""
        await self._update(
            lambda appliance: keep_off(
                appliance,
                AirConChange(
                    direction=_option(appliance, lambda mode: mode.directions, swing_mode)
                ),
            )
        )

    async def async_set_swing_horizontal_mode(self, swing_horizontal_mode: str) -> None:
        """Set the horizontal direction."""
        await self._update(
            lambda appliance: keep_off(
                appliance,
                AirConChange(
                    direction_h=_option(
                        appliance, lambda mode: mode.directions_h, swing_horizontal_mode
                    )
                ),
            )
        )


def _api_mode(appliance: AirConAppliance, hvac_mode: HVACMode) -> str:
    api_mode = API_MODE_BY_HVAC.get(hvac_mode)
    if api_mode is None or api_mode not in appliance.modes:
        raise _validation_error("mode_not_supported", mode=str(hvac_mode))
    return api_mode


def _option(
    appliance: AirConAppliance, options: Callable[[AirConMode], tuple[str, ...]], label: str
) -> str:
    mode = appliance.modes.get(appliance.settings.mode)
    labels = option_labels(options(mode)) if mode else {}
    if label not in labels:
        raise _validation_error("option_not_available", option=label)
    return labels[label]
