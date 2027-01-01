# Changelog

All notable changes to this project will be documented in this file.

## [0.2.0] - Unreleased

### Added
- Installation through HACS. The minimum Home Assistant version is 2025.2.0.
- Automatic discovery over mDNS and DHCP. A new IP address of a configured unit is stored when Home Assistant discovers the unit again.
- Brand icons for the integration.

### Changed
- The integration moved from `recuair` to `custom_components/recuair` in the repository.
- Config entries, devices and sensors use the MAC address of the unit as their ID when Home Assistant knows it. Existing entries and sensors are migrated and keep their entity IDs. Duplicate sensor registry entries are removed. Without a MAC address, the ID based on the device name stays in use.
- An entry whose unit was renamed after it was added keeps the ID based on the old name and does not follow a new IP address. A warning in the log shows this. To move the entry to the MAC address, set the old name on the unit and restart Home Assistant. When the entry uses the MAC address, the unit can have any name.

### Fixed
- The setup dialog shows a readable message when a unit is already configured.

## [0.1.4] - 2026-11-25

### Fixed
- Refactored `sensor`, `select`, `number`, and `light` platforms to share a single `RecuairDataUpdateCoordinator` (`recuair/coordinator.py`), reducing polling from 4 concurrent HTTP requests (including 30s control entity polls) to 1 request per `scan_interval` and eliminating ESP32 timeout warnings.
- Added a 15-second `aiohttp.ClientTimeout` to `GET` and `POST` requests in `recuair/api.py`.
- Raised `UpdateFailed` in the coordinator when fetching device data fails.
- Preserved current RGB color when changing light intensity through the `number` entity (falling back to white only if RGB is unavailable).
- Honored `entry.options[CONF_HOST]` when building device `configuration_url`.

### Added
- Unit test suite (`tests/test_coordinator.py`) covering shared coordinator polling, entity synchronization, backwards-compatible `unique_id` preservation, and error handling.
- `.github/CODEOWNERS` for automatic PR review notifications.

## [0.1.2] - 2026-06-21

### Added
- Control entities (`select` for mode, `number` for light intensity, `light` for RGB/brightness control).
- Options flow and configurable scan interval.
