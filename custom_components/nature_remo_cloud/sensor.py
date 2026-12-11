"""Sensors of the Remo units."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.models import RemoDevice, SensorReading
from .coordinator import NatureRemoConfigEntry, NatureRemoCoordinator, Snapshot
from .entity import RemoDeviceEntity, async_add_for_new

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class RemoSensorDescription(SensorEntityDescription):
    """How one Remo reading becomes a sensor."""

    reading: Callable[[RemoDevice], SensorReading | None]
    value: Callable[[SensorReading], float | datetime]


SENSORS = (
    RemoSensorDescription(
        key="temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        reading=lambda device: device.temperature,
        value=lambda reading: reading.value,
    ),
    RemoSensorDescription(
        key="humidity",
        device_class=SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        reading=lambda device: device.humidity,
        value=lambda reading: reading.value,
    ),
    RemoSensorDescription(
        # A relative brightness: Nature does not document a unit, so it is not lux.
        key="illuminance",
        translation_key="illuminance",
        state_class=SensorStateClass.MEASUREMENT,
        reading=lambda device: device.illuminance,
        value=lambda reading: reading.value,
    ),
    # The API reports only when movement was last seen, not whether there is
    # movement now, so this is a timestamp rather than a binary sensor.
    RemoSensorDescription(
        key="last_motion",
        translation_key="last_motion",
        device_class=SensorDeviceClass.TIMESTAMP,
        reading=lambda device: device.motion,
        value=lambda reading: reading.created_at,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NatureRemoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a sensor for every reading a Remo unit reports."""
    coordinator = entry.runtime_data

    def make(snapshot: Snapshot) -> dict[str, Entity]:
        return {
            f"{device.id}_{description.key}": RemoSensor(coordinator, device.id, description)
            for device in snapshot.devices.values()
            for description in SENSORS
            if description.reading(device) is not None
        }

    entry.async_on_unload(async_add_for_new(coordinator, async_add_entities, make))


class RemoSensor(RemoDeviceEntity, SensorEntity):
    """One reading of a Remo unit."""

    entity_description: RemoSensorDescription

    def __init__(
        self,
        coordinator: NatureRemoCoordinator,
        device_id: str,
        description: RemoSensorDescription,
    ) -> None:
        super().__init__(coordinator, device_id, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | datetime | None:
        """Return the newest value, if the unit still reports one."""
        device = self.device
        reading = self.entity_description.reading(device) if device else None
        return self.entity_description.value(reading) if reading else None
