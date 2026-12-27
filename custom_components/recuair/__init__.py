"""The Recuair integration."""
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import RecuairApi
from .const import DOMAIN
from .coordinator import RecuairDataUpdateCoordinator
from .identity import (
    async_get_mac_for_host,
    async_update_entry_identity,
    can_adopt_mac,
    is_mac_address,
    migrate_sensor_entity_ids,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["sensor", "select", "number", "light"]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Recuair from a config entry."""
    hass.data.setdefault(DOMAIN, {})

    # Options override data
    host = entry.options.get(CONF_HOST, entry.data[CONF_HOST])
    session = async_get_clientsession(hass)
    api = RecuairApi(host, session)
    coordinator = RecuairDataUpdateCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()

    # Another device can hold a stale host, so use its DHCP MAC only after the
    # unit has answered there with this entry's name. Never replace a known MAC.
    mac_address = None
    device_name = coordinator.data.get("device_name")
    if is_mac_address(entry.unique_id):
        assert entry.unique_id is not None
        mac_address = entry.unique_id.casefold()
    elif can_adopt_mac(entry, device_name):
        mac_address = await async_get_mac_for_host(hass, host)
    elif device_name:
        _LOGGER.warning(
            "The unit at %s has the name %s, but it was added as %s. If it was "
            "renamed, this entry cannot follow a new IP address of the unit",
            host,
            device_name,
            entry.unique_id,
        )
    if mac_address and entry.unique_id != mac_address:
        async_update_entry_identity(hass, entry, mac_address, host)
    if is_mac_address(entry.unique_id):
        assert entry.unique_id is not None
        migrate_sensor_entity_ids(hass, entry, entry.unique_id.casefold())

    hass.data[DOMAIN][entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Reload integration when options change
    entry.async_on_unload(entry.add_update_listener(update_listener))

    return True


async def update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Handle options update - reload the integration."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)

    return unload_ok
