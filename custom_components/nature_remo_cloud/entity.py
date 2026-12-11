"""Base entities and helpers shared by all platforms."""

from collections.abc import Callable, Mapping

from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api.models import AirConAppliance, ApplianceBase, RemoDevice
from .const import DOMAIN
from .coordinator import ConnectionState, NatureRemoCoordinator, Snapshot


class NatureRemoEntity(CoordinatorEntity[NatureRemoCoordinator]):
    """An entity whose availability follows the coordinator's connection state.

    The coordinator's own last_update_success is not used: it cannot tell a
    skipped poll from a recovered one and is not updated by commands.
    """

    _attr_has_entity_name = True

    @property
    def available(self) -> bool:
        """Return whether the API is reachable and the subject is known."""
        return self.coordinator.connection_state is ConnectionState.OK and self._present

    @property
    def _present(self) -> bool:
        raise NotImplementedError


class RemoDeviceEntity(NatureRemoEntity):
    """An entity that belongs to a Remo unit."""

    def __init__(self, coordinator: NatureRemoCoordinator, device_id: str, key: str) -> None:
        super().__init__(coordinator)
        self._device_id = device_id
        self._attr_unique_id = f"{device_id}_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, device_id)})

    @property
    def device(self) -> RemoDevice | None:
        """Return the Remo unit as of the latest snapshot."""
        return self.coordinator.data.devices.get(self._device_id)

    @property
    def _present(self) -> bool:
        return self.device is not None


class ApplianceEntity[T: ApplianceBase](NatureRemoEntity):
    """An entity that belongs to an appliance of one kind."""

    def __init__(
        self, coordinator: NatureRemoCoordinator, appliance_id: str, key: str, kind: type[T]
    ) -> None:
        super().__init__(coordinator)
        self._appliance_id = appliance_id
        self._kind = kind
        self._attr_unique_id = f"{appliance_id}_{key}"
        appliance = coordinator.data.appliances[appliance_id]
        parent = (
            dr.async_get(coordinator.hass).async_get_device_by_identifier(
                (DOMAIN, appliance.device_id), coordinator.config_entry.entry_id
            )
            if isinstance(appliance, ApplianceBase) and appliance.device_id
            else None
        )
        name = appliance.nickname if isinstance(appliance, ApplianceBase) else None
        manufacturer = appliance.manufacturer if isinstance(appliance, AirConAppliance) else None
        model = appliance.model_name if isinstance(appliance, AirConAppliance) else None
        # Built in one call: Home Assistant 2026.12 deprecates assigning fields afterwards.
        if parent is not None:
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, appliance_id)},
                name=name,
                manufacturer=manufacturer,
                model=model,
                via_device_id=parent.id,
            )
        else:
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, appliance_id)},
                name=name,
                manufacturer=manufacturer,
                model=model,
            )

    @property
    def appliance(self) -> T | None:
        """Return the appliance as of the latest snapshot, if it is of this kind."""
        appliance = self.coordinator.data.appliances.get(self._appliance_id)
        return appliance if isinstance(appliance, self._kind) else None

    @property
    def _present(self) -> bool:
        return self.appliance is not None


def async_add_for_new(
    coordinator: NatureRemoCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
    make: Callable[[Snapshot], Mapping[str, Entity]],
) -> CALLBACK_TYPE:
    """Add entities now and whenever a later snapshot calls for new ones.

    make returns every entity that should exist, keyed by unique id. Only
    those not added before are added.
    """
    known: dict[str, Entity] = {}
    registry = er.async_get(coordinator.hass)

    @callback
    def add_missing() -> None:
        # An entity whose device was removed is gone from the registry. Forget
        # it, so it is created again if the device comes back.
        for unique_id, entity in list(known.items()):
            if entity.entity_id is not None and registry.async_get(entity.entity_id) is None:
                del known[unique_id]
        new = {
            unique_id: entity
            for unique_id, entity in make(coordinator.data).items()
            if unique_id not in known
        }
        known.update(new)
        if new:
            async_add_entities(new.values())

    add_missing()
    return coordinator.async_add_listener(add_missing)
