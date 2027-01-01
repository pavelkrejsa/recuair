"""Resolve Recuair MAC addresses from Home Assistant DHCP discovery."""
from __future__ import annotations

from ipaddress import ip_address
import re

from homeassistant.components import dhcp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import format_mac

from .const import DOMAIN

_MAC_PATTERN = re.compile(r"^[0-9a-f]{2}(?::[0-9a-f]{2}){5}$")


def _normalize_host(host: str) -> str:
    """Normalize an IP address or hostname for matching discovery sources."""
    stripped = host.strip()
    try:
        return str(ip_address(stripped.strip("[]")))
    except ValueError:
        return stripped.casefold().rstrip(".")


def is_mac_address(value: str | None) -> bool:
    """Return True when value is a formatted MAC address."""
    return bool(value and _MAC_PATTERN.fullmatch(value.casefold()))


def can_adopt_mac(entry: ConfigEntry, device_name: str | None) -> bool:
    """Return True when an entry without a MAC ID belongs to the named device."""
    if not device_name:
        return False
    return (
        entry.unique_id is None
        or entry.unique_id.casefold() == device_name.casefold()
    )


async def async_get_mac_for_host(hass: HomeAssistant, host: str) -> str | None:
    """Return the MAC reported by Home Assistant DHCP discovery for a host."""
    normalized_host = _normalize_host(host)
    discovered = getattr(dhcp, "async_discovered_service_info", None)
    if discovered is None:
        return None
    try:
        service_infos = discovered(hass)
    except KeyError:
        # The DHCP integration is not set up, so Home Assistant has no records.
        return None
    mac_addresses = {
        mac_address
        for service_info in service_infos
        if _normalize_host(service_info.ip) == normalized_host
        and _MAC_PATTERN.fullmatch(mac_address := format_mac(service_info.macaddress))
    }
    # Home Assistant keeps records of devices that held this IP earlier, so more
    # than one MAC does not identify the unit.
    return mac_addresses.pop() if len(mac_addresses) == 1 else None


def mac_connection(entry: ConfigEntry) -> set[tuple[str, str]]:
    """Return the registered MAC connection when the entry has a MAC ID."""
    if is_mac_address(entry.unique_id):
        assert entry.unique_id is not None
        return {(dr.CONNECTION_NETWORK_MAC, entry.unique_id.casefold())}
    return set()


def sensor_unique_id(entry: ConfigEntry, sensor_key: str) -> str:
    """Return the canonical sensor unique_id for a config entry.

    MAC-identified entries use ``<mac>_<key>``. Entries without a MAC keep the
    legacy ``{('recuair', unique_id)}_<key>`` format so existing installs on
    VLANs or without DHCP discovery never duplicate sensors on upgrade.
    """
    if is_mac_address(entry.unique_id):
        assert entry.unique_id is not None
        return f"{entry.unique_id.casefold()}_{sensor_key}"
    return f"{ {(DOMAIN, entry.unique_id)} }_{sensor_key}"


def _get_device_by_identifier(
    registry: dr.DeviceRegistry,
    identifier: tuple[str, str],
    config_entry_id: str,
) -> dr.DeviceEntry | None:
    """Look up a device by identifier across HA Core versions."""
    if hasattr(registry, "async_get_device_by_identifier"):
        return registry.async_get_device_by_identifier(identifier, config_entry_id)
    return registry.async_get_device(identifiers={identifier})


def _get_device_by_connection(
    registry: dr.DeviceRegistry,
    connection: tuple[str, str],
    config_entry_id: str,
) -> dr.DeviceEntry | None:
    """Look up a device by connection across HA Core versions."""
    if hasattr(registry, "async_get_device_by_connection"):
        return registry.async_get_device_by_connection(connection, config_entry_id)
    return registry.async_get_device(connections={connection})


def migrate_sensor_entity_ids(
    hass: HomeAssistant, entry: ConfigEntry, mac_address: str
) -> None:
    """Keep one sensor registry entry per sensor when IDs move to the device MAC."""
    entity_registry = er.async_get(hass)
    sensor_entries = er.async_entries_for_config_entry(
        entity_registry, entry.entry_id
    )
    normalized_mac = mac_address.casefold()
    mac_prefix = f"{normalized_mac}_"
    entries_by_key: dict[str, list[er.RegistryEntry]] = {}
    for sensor_entry in sensor_entries:
        if sensor_entry.platform != DOMAIN or sensor_entry.domain != "sensor":
            continue
        if "}_" in sensor_entry.unique_id:
            _, sensor_key = sensor_entry.unique_id.rsplit("}_", 1)
        elif sensor_entry.unique_id.casefold().startswith(mac_prefix):
            sensor_key = sensor_entry.unique_id[len(mac_prefix) :]
        else:
            continue
        if sensor_key:
            entries_by_key.setdefault(sensor_key, []).append(sensor_entry)

    for sensor_key, candidates in entries_by_key.items():
        canonical_unique_id = f"{normalized_mac}_{sensor_key}"
        keeper = next(
            (
                candidate
                for candidate in candidates
                if normalized_mac not in candidate.unique_id.casefold()
            ),
            None,
        )
        if keeper is None:
            keeper = next(
                (
                    candidate
                    for candidate in candidates
                    if candidate.unique_id.casefold() == canonical_unique_id
                ),
                candidates[0],
            )

        for candidate in candidates:
            if candidate.entity_id != keeper.entity_id:
                entity_registry.async_remove(candidate.entity_id)

        if keeper.unique_id != canonical_unique_id:
            entity_registry.async_update_entity(
                keeper.entity_id, new_unique_id=canonical_unique_id
            )


def async_update_entry_host(
    hass: HomeAssistant,
    entry: ConfigEntry,
    host: str,
) -> bool:
    """Update the stored host for an existing entry when its IP changes."""
    current_host = entry.options.get(CONF_HOST, entry.data.get(CONF_HOST))
    if current_host == host:
        return False

    updated_data = {**entry.data, CONF_HOST: host}
    updated_options = dict(entry.options)
    if CONF_HOST in updated_options:
        updated_options[CONF_HOST] = host

    hass.config_entries.async_update_entry(
        entry,
        data=updated_data,
        options=updated_options,
    )
    return True


def async_update_entry_identity(
    hass: HomeAssistant,
    entry: ConfigEntry,
    mac_address: str,
    host: str,
) -> bool:
    """Move an existing name-based entry and device registry record to its MAC."""
    normalized_mac = format_mac(mac_address)
    if (
        is_mac_address(entry.unique_id)
        and entry.unique_id.casefold() != normalized_mac
    ):
        return False

    conflicting_entry = next(
        (
            other
            for other in hass.config_entries.async_entries(DOMAIN)
            if other.entry_id != entry.entry_id and other.unique_id == normalized_mac
        ),
        None,
    )
    if conflicting_entry is not None:
        # An ignored card can own this MAC. Follow the unit's new IP anyway.
        return async_update_entry_host(hass, entry, host)

    previous_unique_id = entry.unique_id
    registry = dr.async_get(hass)
    device = None
    previous_identifier = None
    if previous_unique_id is not None:
        previous_identifier = (DOMAIN, previous_unique_id)
        device = _get_device_by_identifier(
            registry, previous_identifier, entry.entry_id
        )
    if device is not None:
        mac_device = _get_device_by_connection(
            registry, (dr.CONNECTION_NETWORK_MAC, normalized_mac), entry.entry_id
        )
        if mac_device is not None and mac_device.id != device.id:
            # Before Home Assistant 2026.8 another integration's device can own
            # this MAC. Keep the current ID then, but follow the unit's new IP.
            return async_update_entry_host(hass, entry, host)
        new_identifiers = set(device.identifiers)
        if previous_identifier is not None and previous_unique_id != normalized_mac:
            new_identifiers.discard(previous_identifier)
            new_identifiers.add((DOMAIN, normalized_mac))
        new_connections = set(device.connections)
        new_connections.add((dr.CONNECTION_NETWORK_MAC, normalized_mac))
        if (
            new_identifiers != device.identifiers
            or new_connections != device.connections
        ):
            registry.async_update_device(
                device.id,
                new_identifiers=new_identifiers,
                new_connections=new_connections,
            )

    updated_data = {**entry.data, CONF_HOST: host}
    updated_options = dict(entry.options)
    if CONF_HOST in updated_options:
        updated_options[CONF_HOST] = host

    hass.config_entries.async_update_entry(
        entry,
        unique_id=normalized_mac,
        data=updated_data,
        options=updated_options,
    )
    if previous_unique_id == normalized_mac:
        # The flow with this MAC can be the one that is adding this entry now.
        return True
    # Home Assistant replaces an entry when the user ignores a discovery card
    # with the same ID, so close the card that still has this MAC.
    flow_manager = hass.config_entries.flow
    for flow in flow_manager.async_progress_by_handler(
        DOMAIN, match_context={"unique_id": normalized_mac}
    ):
        flow_manager.async_abort(flow["flow_id"])
    return True
