"""The Nature Remo Cloud integration."""

from homeassistant.const import CONF_ACCESS_TOKEN, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .api.budget import RateLimitBudget
from .api.client import NatureRemoClient
from .api.models import ApplianceBase
from .const import DOMAIN, MANUFACTURER
from .coordinator import STORAGE_VERSION, NatureRemoConfigEntry, NatureRemoCoordinator

PLATFORMS: list[Platform] = [
    Platform.BUTTON,
    Platform.CLIMATE,
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]


async def async_setup_entry(hass: HomeAssistant, entry: NatureRemoConfigEntry) -> bool:
    """Set up Nature Remo Cloud from a config entry."""
    client = NatureRemoClient(
        async_get_clientsession(hass),
        entry.data[CONF_ACCESS_TOKEN],
        RateLimitBudget(dt_util.utcnow),
    )
    coordinator = NatureRemoCoordinator(hass, entry, client)
    await coordinator.async_load_memory()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    @callback
    def sync_devices() -> None:
        """Register the Remo units and remove devices the API no longer lists.

        Remo units are registered here rather than by their entities so that an
        appliance can always link to its parent, whichever platform loads first.
        The snapshot only ever comes from a complete, successful poll, and an
        appliance that failed to parse is still listed in it.
        """
        snapshot = coordinator.data
        registry = dr.async_get(hass)
        for device in snapshot.devices.values():
            registry.async_get_or_create(
                config_entry_id=entry.entry_id,
                identifiers={(DOMAIN, device.id)},
                manufacturer=MANUFACTURER,
                name=device.name,
                sw_version=device.firmware_version or None,
                serial_number=device.serial_number or None,
            )
        for appliance in snapshot.appliances.values():
            if not isinstance(appliance, ApplianceBase):
                continue
            registered = registry.async_get_device_by_identifier(
                (DOMAIN, appliance.id), entry.entry_id
            )
            if registered is None:
                continue
            parent = (
                registry.async_get_device_by_identifier(
                    (DOMAIN, appliance.device_id), entry.entry_id
                )
                if appliance.device_id
                else None
            )
            parent_id = parent.id if parent else None
            # A renamed appliance, or a Remo that was removed and came back,
            # is not picked up by the entities: they register their device once.
            if registered.name != appliance.nickname or registered.via_device_id != parent_id:
                registry.async_update_device(
                    registered.id, name=appliance.nickname, via_device_id=parent_id
                )
        listed = snapshot.devices.keys() | snapshot.appliances.keys()
        for entry_device in dr.async_entries_for_config_entry(registry, entry.entry_id):
            ids = {value for domain, value in entry_device.identifiers if domain == DOMAIN}
            if ids and not ids & listed:
                registry.async_remove_device(entry_device.id)

    sync_devices()
    entry.async_on_unload(coordinator.async_add_listener(sync_devices))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: NatureRemoConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: NatureRemoConfigEntry) -> None:
    """Delete what the integration stored for a removed config entry."""
    await Store[dict[str, object]](
        hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
    ).async_remove()
