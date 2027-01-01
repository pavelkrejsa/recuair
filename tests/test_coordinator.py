"""Unit tests for the Recuair shared coordinator, discovery, and entity platforms."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
import importlib
import sys
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch


def _install_stubs() -> None:
    """Install lightweight Home Assistant, aiohttp, bs4, and voluptuous stubs when absent."""
    if "aiohttp" not in sys.modules:
        aiohttp_mod = types.ModuleType("aiohttp")

        class ClientError(Exception):
            pass

        class ClientTimeout:
            def __init__(self, total=None):
                self.total = total

        class ClientSession:
            pass

        aiohttp_mod.ClientError = ClientError
        aiohttp_mod.ClientTimeout = ClientTimeout
        aiohttp_mod.ClientSession = ClientSession
        sys.modules["aiohttp"] = aiohttp_mod

    if "bs4" not in sys.modules:
        bs4_mod = types.ModuleType("bs4")

        class BeautifulSoup:
            def __init__(self, html, parser):
                self.html = html

        bs4_mod.BeautifulSoup = BeautifulSoup
        sys.modules["bs4"] = bs4_mod

    if "voluptuous" not in sys.modules:
        vol_mod = types.ModuleType("voluptuous")

        class Schema:
            def __init__(self, schema):
                self.schema = schema

        class Required:
            def __init__(self, key, default=None):
                self.key = key
                self.default = default

        class Optional:
            def __init__(self, key, default=None):
                self.key = key
                self.default = default

        vol_mod.Schema = Schema
        vol_mod.Required = Required
        vol_mod.Optional = Optional
        sys.modules["voluptuous"] = vol_mod

    if "homeassistant" in sys.modules:
        return

    def _pkg(name: str) -> types.ModuleType:
        mod = types.ModuleType(name)
        mod.__path__ = []
        sys.modules[name] = mod
        return mod

    _pkg("homeassistant")
    _pkg("homeassistant.components")
    _pkg("homeassistant.helpers")
    _pkg("homeassistant.helpers.service_info")
    _pkg("homeassistant.util")

    const_mod = types.ModuleType("homeassistant.const")
    const_mod.CONF_HOST = "host"
    const_mod.CONF_SCAN_INTERVAL = "scan_interval"
    sys.modules["homeassistant.const"] = const_mod

    core_mod = types.ModuleType("homeassistant.core")

    class HomeAssistant:
        def __init__(self):
            self.data = {}
            self.created_tasks = []
            self.config_entries = types.SimpleNamespace(
                async_forward_entry_setups=AsyncMock(return_value=None),
                async_unload_platforms=AsyncMock(return_value=True),
                async_reload=AsyncMock(return_value=None),
                async_entries=lambda domain=None: [],
                async_update_entry=self._update_entry,
                flow=types.SimpleNamespace(
                    async_progress_by_handler=Mock(return_value=[]),
                    async_abort=Mock(),
                ),
            )

        def _update_entry(self, entry, *, unique_id=None, data=None, options=None):
            before = (entry.unique_id, entry.data, entry.options)
            if unique_id is not None:
                entry.unique_id = unique_id
            if data is not None:
                entry.data = data
            if options is not None:
                entry.options = options
            if (entry.unique_id, entry.data, entry.options) != before:
                for listener in entry.update_listeners:
                    self.async_create_task(listener(self, entry))

        def async_create_task(self, coro):
            self.created_tasks.append(coro)
            coro.close()
            return coro

    core_mod.HomeAssistant = HomeAssistant
    sys.modules["homeassistant.core"] = core_mod

    ce_mod = types.ModuleType("homeassistant.config_entries")

    class ConfigEntryState(Enum):
        NOT_LOADED = "not_loaded"
        LOADED = "loaded"

    class ConfigEntry:
        def __init__(
            self,
            entry_id="entry_1",
            unique_id="recuair_bedroom",
            title="Bedroom",
            data=None,
            options=None,
            state=ConfigEntryState.NOT_LOADED,
        ):
            self.entry_id = entry_id
            self.unique_id = unique_id
            self.title = title
            self.data = data or {}
            self.options = options or {}
            self.state = state
            self.source = "user"
            self._unloaders = []
            self.update_listeners = []

        def async_on_unload(self, func):
            self._unloaders.append(func)

        def add_update_listener(self, listener):
            self.update_listeners.append(listener)
            return lambda: self.update_listeners.remove(listener)

    class ConfigFlow:
        def __init_subclass__(cls, domain=None, **kwargs):
            super().__init_subclass__(**kwargs)
            cls.domain = domain

        def __init__(self):
            self.hass = None
            self.context = {}
            self._unique_id = None
            self._entries = []

        def _async_current_entries(self, include_ignore=None):
            return [
                entry
                for entry in self._entries
                if include_ignore is not False or entry.source != "ignore"
            ]

        def _async_in_progress(self, match_context=None):
            return self.hass.config_entries.flow.async_progress_by_handler(
                self.domain, match_context=match_context
            )

        async def async_set_unique_id(self, unique_id, *, raise_on_progress=True):
            if raise_on_progress and self._async_in_progress(
                match_context={"unique_id": unique_id}
            ):
                raise RuntimeError("already_in_progress")
            self._unique_id = unique_id
            self.context["unique_id"] = unique_id

        def _abort_if_unique_id_configured(self, updates=None):
            return None

        def async_abort(self, *, reason):
            return {"type": "abort", "reason": reason}

        def async_create_entry(self, *, title, data):
            return {
                "type": "create_entry",
                "title": title,
                "data": data,
                "unique_id": self._unique_id,
            }

        def async_show_form(
            self, *, step_id, data_schema, description_placeholders=None, errors=None
        ):
            return {
                "type": "form",
                "step_id": step_id,
                "data_schema": data_schema,
                "description_placeholders": description_placeholders or {},
                "errors": errors or {},
            }

    class OptionsFlow:
        def __init__(self):
            self.hass = None
            self.config_entry = None

        def async_create_entry(self, *, title, data):
            return {"type": "create_entry", "title": title, "data": data}

        def async_show_form(self, *, step_id, data_schema, errors=None):
            return {
                "type": "form",
                "step_id": step_id,
                "data_schema": data_schema,
                "errors": errors or {},
            }

    ce_mod.ConfigEntry = ConfigEntry
    ce_mod.ConfigEntryState = ConfigEntryState
    ce_mod.ConfigFlow = ConfigFlow
    ce_mod.ConfigFlowResult = dict
    ce_mod.OptionsFlow = OptionsFlow
    sys.modules["homeassistant.config_entries"] = ce_mod

    exc_mod = types.ModuleType("homeassistant.exceptions")

    class HomeAssistantError(Exception):
        pass

    exc_mod.HomeAssistantError = HomeAssistantError
    sys.modules["homeassistant.exceptions"] = exc_mod

    aio_helper = types.ModuleType("homeassistant.helpers.aiohttp_client")
    aio_helper.async_get_clientsession = lambda hass: object()
    aio_helper.async_create_clientsession = lambda hass: object()
    sys.modules["homeassistant.helpers.aiohttp_client"] = aio_helper

    dhcp_mod = types.ModuleType("homeassistant.components.dhcp")
    dhcp_mod.async_discovered_service_info = lambda hass: []
    sys.modules["homeassistant.components.dhcp"] = dhcp_mod

    dhcp_si_mod = types.ModuleType("homeassistant.helpers.service_info.dhcp")

    @dataclass
    class DhcpServiceInfo:
        ip: str
        hostname: str
        macaddress: str

    dhcp_si_mod.DhcpServiceInfo = DhcpServiceInfo
    sys.modules["homeassistant.helpers.service_info.dhcp"] = dhcp_si_mod

    zc_si_mod = types.ModuleType("homeassistant.helpers.service_info.zeroconf")

    @dataclass
    class ZeroconfServiceInfo:
        host: str
        hostname: str = ""
        name: str = ""

    zc_si_mod.ZeroconfServiceInfo = ZeroconfServiceInfo
    sys.modules["homeassistant.helpers.service_info.zeroconf"] = zc_si_mod

    dr_mod = types.ModuleType("homeassistant.helpers.device_registry")
    dr_mod.CONNECTION_NETWORK_MAC = "mac"

    def format_mac(mac: str) -> str:
        clean = mac.replace(":", "").replace("-", "").lower()
        if len(clean) == 12:
            return ":".join(clean[i : i + 2] for i in range(0, 12, 2))
        return mac.lower()

    class DeviceEntry:
        def __init__(self, id, identifiers=None, connections=None):
            self.id = id
            self.identifiers = set(identifiers or ())
            self.connections = set(connections or ())

    class DeviceRegistry:
        def __init__(self, devices=None):
            self.devices = list(devices or ())

        def async_get_device(self, *, identifiers=None, connections=None):
            for device in self.devices:
                if identifiers and device.identifiers & identifiers:
                    return device
                if connections and device.connections & connections:
                    return device
            return None

        def async_update_device(self, device_id, *, new_identifiers=None, new_connections=None):
            for device in self.devices:
                if device.id == device_id:
                    if new_identifiers is not None:
                        device.identifiers = set(new_identifiers)
                    if new_connections is not None:
                        device.connections = set(new_connections)
                    return device
            return None

    dr_mod.DeviceEntry = DeviceEntry
    dr_mod.DeviceRegistry = DeviceRegistry
    dr_mod.format_mac = format_mac
    dr_mod.async_get = lambda hass: DeviceRegistry()
    sys.modules["homeassistant.helpers.device_registry"] = dr_mod

    er_mod = types.ModuleType("homeassistant.helpers.entity_registry")

    class RegistryEntry:
        def __init__(self, entity_id, unique_id, platform="recuair", domain="sensor"):
            self.entity_id = entity_id
            self.unique_id = unique_id
            self.platform = platform
            self.domain = domain

    class EntityRegistry:
        def __init__(self, entries=None):
            self.entries = list(entries or ())
            self.removed = []

        def async_remove(self, entity_id):
            self.removed.append(entity_id)
            self.entries = [e for e in self.entries if e.entity_id != entity_id]

        def async_update_entity(self, entity_id, *, new_unique_id=None):
            for entry in self.entries:
                if entry.entity_id == entity_id and new_unique_id is not None:
                    entry.unique_id = new_unique_id
                    return entry
            return None

    er_mod.RegistryEntry = RegistryEntry
    er_mod.EntityRegistry = EntityRegistry
    er_mod.async_get = lambda hass: EntityRegistry()
    er_mod.async_entries_for_config_entry = lambda registry, entry_id: list(
        registry.entries
    )
    sys.modules["homeassistant.helpers.entity_registry"] = er_mod

    entity_mod = types.ModuleType("homeassistant.helpers.entity")

    class DeviceInfo(dict):
        pass

    entity_mod.DeviceInfo = DeviceInfo
    sys.modules["homeassistant.helpers.entity"] = entity_mod

    ep_mod = types.ModuleType("homeassistant.helpers.entity_platform")
    ep_mod.AddEntitiesCallback = object
    sys.modules["homeassistant.helpers.entity_platform"] = ep_mod

    uc_mod = types.ModuleType("homeassistant.helpers.update_coordinator")

    class UpdateFailed(Exception):
        pass

    class DataUpdateCoordinator:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, hass, logger, *, name, update_interval=None, update_method=None):
            self.hass = hass
            self.logger = logger
            self.name = name
            self.update_interval = update_interval
            self._update_method = update_method
            self.data = None
            self.update_notifications = 0

        async def _async_update_data(self):
            if self._update_method is not None:
                return await self._update_method()
            raise NotImplementedError

        async def async_config_entry_first_refresh(self):
            self.data = await self._async_update_data()

        def async_set_updated_data(self, data):
            self.data = data
            self.update_notifications += 1

    class CoordinatorEntity:
        _attr_should_poll = False

        def __class_getitem__(cls, item):
            return cls

        def __init__(self, coordinator):
            self.coordinator = coordinator

        @property
        def should_poll(self) -> bool:
            return self._attr_should_poll

    uc_mod.DataUpdateCoordinator = DataUpdateCoordinator
    uc_mod.CoordinatorEntity = CoordinatorEntity
    uc_mod.UpdateFailed = UpdateFailed
    sys.modules["homeassistant.helpers.update_coordinator"] = uc_mod

    dt_mod = types.ModuleType("homeassistant.util.dt")
    dt_mod.utcnow = lambda: datetime(2026, 11, 25, 10, 0, 0, tzinfo=timezone.utc)
    sys.modules["homeassistant.util.dt"] = dt_mod

    color_mod = types.ModuleType("homeassistant.util.color")
    color_mod.color_hs_to_RGB = lambda h, s: (10, 20, 30)
    sys.modules["homeassistant.util.color"] = color_mod

    sensor_mod = types.ModuleType("homeassistant.components.sensor")

    class SensorDeviceClass(str, Enum):
        CO2 = "carbon_dioxide"
        TEMPERATURE = "temperature"
        HUMIDITY = "humidity"
        TIMESTAMP = "timestamp"

    @dataclass(frozen=True)
    class SensorEntityDescription:
        key: str
        name: str | None = None
        device_class: SensorDeviceClass | None = None
        native_unit_of_measurement: str | None = None
        icon: str | None = None
        entity_registry_enabled_default: bool = True

    class SensorEntity:
        pass

    sensor_mod.SensorDeviceClass = SensorDeviceClass
    sensor_mod.SensorEntityDescription = SensorEntityDescription
    sensor_mod.SensorEntity = SensorEntity
    sys.modules["homeassistant.components.sensor"] = sensor_mod

    select_mod = types.ModuleType("homeassistant.components.select")

    class SelectEntity:
        pass

    select_mod.SelectEntity = SelectEntity
    sys.modules["homeassistant.components.select"] = select_mod

    number_mod = types.ModuleType("homeassistant.components.number")

    class NumberMode(str, Enum):
        SLIDER = "slider"

    class NumberEntity:
        pass

    number_mod.NumberEntity = NumberEntity
    number_mod.NumberMode = NumberMode
    sys.modules["homeassistant.components.number"] = number_mod

    light_mod = types.ModuleType("homeassistant.components.light")

    class ColorMode(str, Enum):
        RGB = "rgb"

    class LightEntity:
        pass

    light_mod.ATTR_BRIGHTNESS = "brightness"
    light_mod.ATTR_HS_COLOR = "hs_color"
    light_mod.ATTR_RGB_COLOR = "rgb_color"
    light_mod.ColorMode = ColorMode
    light_mod.LightEntity = LightEntity
    sys.modules["homeassistant.components.light"] = light_mod


_install_stubs()

from homeassistant.components import dhcp  # noqa: E402
from homeassistant.config_entries import ConfigEntry, ConfigEntryState  # noqa: E402
from homeassistant.const import CONF_HOST, CONF_SCAN_INTERVAL  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.exceptions import HomeAssistantError  # noqa: E402
from homeassistant.helpers import device_registry as dr  # noqa: E402
from homeassistant.helpers import entity_registry as er  # noqa: E402
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo  # noqa: E402
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo  # noqa: E402
from homeassistant.helpers.update_coordinator import UpdateFailed  # noqa: E402

recuair_init = importlib.import_module("custom_components.recuair")
recuair_api = importlib.import_module("custom_components.recuair.api")
recuair_config_flow = importlib.import_module("custom_components.recuair.config_flow")
recuair_coord = importlib.import_module("custom_components.recuair.coordinator")
recuair_identity = importlib.import_module("custom_components.recuair.identity")
recuair_light = importlib.import_module("custom_components.recuair.light")
recuair_number = importlib.import_module("custom_components.recuair.number")
recuair_select = importlib.import_module("custom_components.recuair.select")
recuair_sensor = importlib.import_module("custom_components.recuair.sensor")


def _sample_payload() -> dict:
    return {
        "device_name": "Bedroom",
        "room_temperature": 22,
        "humidity": 48,
        "outside_temperature": 5,
        "co2": 650,
        "filter_status": 80,
        "ventilation_intensity": 40,
        "mode": "Mode: AUTO",
        "light_intensity": 3,
        "light_rgb": (100, 150, 200),
        "firmware_version": "1.2.3",
    }


class TestRecuairCoordinatorAndEntities(unittest.IsolatedAsyncioTestCase):
    """Verify shared coordinator polling and entity synchronization."""

    def setUp(self) -> None:
        self.hass = HomeAssistant()
        self.entry = ConfigEntry(
            entry_id="entry_bedroom",
            unique_id="Bedroom",
            title="Bedroom",
            data={CONF_HOST: "192.168.2.11", CONF_SCAN_INTERVAL: 60},
            options={CONF_HOST: "192.168.2.11", CONF_SCAN_INTERVAL: 90},
        )
        self.api = types.SimpleNamespace(
            get_data=AsyncMock(return_value=_sample_payload()),
            async_set_mode=AsyncMock(return_value=None),
            async_set_light=AsyncMock(return_value=None),
            async_light_off=AsyncMock(return_value=None),
        )

    async def test_shared_coordinator_fetches_once_for_all_platforms(self) -> None:
        coordinator = recuair_coord.RecuairDataUpdateCoordinator(
            self.hass, self.entry, self.api
        )
        self.assertEqual(coordinator.update_interval, timedelta(seconds=90))
        self.assertEqual(
            coordinator.device_info["configuration_url"], "http://192.168.2.11"
        )

        await coordinator.async_config_entry_first_refresh()
        self.hass.data.setdefault("recuair", {})[self.entry.entry_id] = coordinator

        added = []
        await recuair_sensor.async_setup_entry(self.hass, self.entry, added.extend)
        await recuair_select.async_setup_entry(self.hass, self.entry, added.extend)
        await recuair_number.async_setup_entry(self.hass, self.entry, added.extend)
        await recuair_light.async_setup_entry(self.hass, self.entry, added.extend)

        # Exactly one HTTP fetch across all 4 platforms
        self.assertEqual(self.api.get_data.await_count, 1)
        self.assertIn("last_successful_update", coordinator.data)

        # No entity enables independent polling
        for entity in added:
            self.assertFalse(entity.should_poll)

    async def test_coordinator_raises_update_failed_when_api_returns_none(self) -> None:
        self.api.get_data = AsyncMock(return_value=None)
        coordinator = recuair_coord.RecuairDataUpdateCoordinator(
            self.hass, self.entry, self.api
        )
        with self.assertRaises(UpdateFailed):
            await coordinator.async_config_entry_first_refresh()

    async def test_unique_ids_preserved_for_backwards_compatibility(self) -> None:
        coordinator = recuair_coord.RecuairDataUpdateCoordinator(
            self.hass, self.entry, self.api
        )
        await coordinator.async_config_entry_first_refresh()
        self.hass.data.setdefault("recuair", {})[self.entry.entry_id] = coordinator

        sensors, selects, numbers, lights = [], [], [], []
        await recuair_sensor.async_setup_entry(self.hass, self.entry, sensors.extend)
        await recuair_select.async_setup_entry(self.hass, self.entry, selects.extend)
        await recuair_number.async_setup_entry(self.hass, self.entry, numbers.extend)
        await recuair_light.async_setup_entry(self.hass, self.entry, lights.extend)

        expected_sensor_uid = f"{coordinator.device_info['identifiers']}_co2"
        self.assertIn(expected_sensor_uid, [s._attr_unique_id for s in sensors])
        self.assertEqual(selects[0]._attr_unique_id, "entry_bedroom_mode")
        self.assertEqual(
            numbers[0]._attr_unique_id, "entry_bedroom_light_intensity_control"
        )
        self.assertEqual(lights[0]._attr_unique_id, "entry_bedroom_light")

    async def test_select_updates_shared_state_and_wraps_api_error(self) -> None:
        coordinator = recuair_coord.RecuairDataUpdateCoordinator(
            self.hass, self.entry, self.api
        )
        await coordinator.async_config_entry_first_refresh()

        select_entity = recuair_select.RecuairModeSelect(coordinator, self.entry)
        mode_sensor = recuair_sensor.RecuairSensor(
            coordinator,
            next(d for d in recuair_sensor.SENSOR_TYPES if d.key == "mode"),
        )
        self.assertEqual(select_entity.current_option, "auto")

        await select_entity.async_select_option("bypass")
        self.api.async_set_mode.assert_awaited_once_with("bypass")
        self.assertEqual(select_entity.current_option, "bypass")
        self.assertEqual(mode_sensor.native_value, "bypass")

        self.api.async_set_mode = AsyncMock(side_effect=recuair_api.RecuairApiError("boom"))
        with self.assertRaises(HomeAssistantError):
            await select_entity.async_select_option("off")

    async def test_write_timeout_is_reported_as_api_error(self) -> None:
        def post(*_args, **_kwargs):
            raise TimeoutError

        api = recuair_api.RecuairApi(
            "192.0.2.10", types.SimpleNamespace(post=post)
        )
        with self.assertRaisesRegex(recuair_api.RecuairApiError, "TimeoutError"):
            await api.async_set_mode("auto")

    async def test_read_does_not_follow_or_parse_a_redirect(self) -> None:
        response = AsyncMock(status=302)
        session = Mock()
        session.get.return_value.__aenter__ = AsyncMock(return_value=response)
        session.get.return_value.__aexit__ = AsyncMock(return_value=False)

        with self.assertLogs(recuair_api._LOGGER, "ERROR"):
            data = await recuair_api.RecuairApi("192.0.2.10", session).get_data()

        self.assertIsNone(data)
        self.assertIs(session.get.call_args.kwargs["allow_redirects"], False)
        response.text.assert_not_called()

    async def test_number_preserves_rgb_and_syncs_light(self) -> None:
        coordinator = recuair_coord.RecuairDataUpdateCoordinator(
            self.hass, self.entry, self.api
        )
        await coordinator.async_config_entry_first_refresh()

        number_entity = recuair_number.RecuairLightIntensityNumber(coordinator, self.entry)
        light_entity = recuair_light.RecuairLight(coordinator, self.entry)

        self.assertEqual(number_entity.native_value, 3)
        self.assertEqual(light_entity.rgb_color, (100, 150, 200))

        await number_entity.async_set_native_value(5)
        self.api.async_set_light.assert_awaited_once_with(
            intensity=5, red=100, green=150, blue=200
        )
        self.assertEqual(number_entity.native_value, 5)
        self.assertTrue(light_entity.is_on)
        self.assertEqual(light_entity.brightness, 255)
        self.assertEqual(light_entity.rgb_color, (100, 150, 200))

    async def test_light_turn_on_and_off_syncs_number(self) -> None:
        coordinator = recuair_coord.RecuairDataUpdateCoordinator(
            self.hass, self.entry, self.api
        )
        await coordinator.async_config_entry_first_refresh()

        light_entity = recuair_light.RecuairLight(coordinator, self.entry)
        number_entity = recuair_number.RecuairLightIntensityNumber(coordinator, self.entry)

        await light_entity.async_turn_on(brightness=102, rgb_color=(10, 20, 30))
        self.api.async_set_light.assert_awaited_once_with(
            intensity=2, red=10, green=20, blue=30
        )
        self.assertEqual(number_entity.native_value, 2)
        self.assertEqual(light_entity.rgb_color, (10, 20, 30))

        await light_entity.async_turn_off()
        self.api.async_light_off.assert_awaited_once()
        self.assertFalse(light_entity.is_on)
        self.assertEqual(number_entity.native_value, 0)

    def test_normalize_mode(self) -> None:
        self.assertEqual(recuair_select._normalize_mode("AUTO"), "auto")
        self.assertEqual(recuair_select._normalize_mode("Speed 3"), "3")
        self.assertEqual(recuair_select._normalize_mode("Holiday mode"), "holiday")
        self.assertIsNone(recuair_select._normalize_mode("unknown"))


class TestRecuairDiscoveryAndIdentity(unittest.IsolatedAsyncioTestCase):
    """Verify best-effort DHCP MAC discovery, fallback, and sensor migration."""

    def setUp(self) -> None:
        self.hass = HomeAssistant()

    async def test_user_setup_falls_back_to_device_name_when_dhcp_mac_unavailable(
        self,
    ) -> None:
        flow = recuair_config_flow.RecuairConfigFlow()
        flow.hass = self.hass
        with (
            patch.object(
                recuair_config_flow.RecuairApi,
                "get_data",
                AsyncMock(return_value=_sample_payload()),
            ),
            patch.object(
                recuair_config_flow,
                "async_get_mac_for_host",
                AsyncMock(return_value=None),
            ),
        ):
            result = await flow.async_step_user(
                {CONF_HOST: "recuair-bedroom.home.arpa", CONF_SCAN_INTERVAL: 60}
            )

        self.assertEqual(result["type"], "create_entry")
        self.assertEqual(result["unique_id"], "Bedroom")
        self.assertEqual(result["title"], "Bedroom DC40")
        self.assertEqual(result["data"][CONF_HOST], "recuair-bedroom.home.arpa")

    async def test_user_setup_uses_mac_when_dhcp_discovers_it(self) -> None:
        flow = recuair_config_flow.RecuairConfigFlow()
        flow.hass = self.hass
        with (
            patch.object(
                recuair_config_flow.RecuairApi,
                "get_data",
                AsyncMock(return_value=_sample_payload()),
            ),
            patch.object(
                recuair_config_flow,
                "async_get_mac_for_host",
                AsyncMock(return_value="aa:bb:cc:dd:ee:ff"),
            ),
        ):
            result = await flow.async_step_user(
                {CONF_HOST: "192.0.2.50", CONF_SCAN_INTERVAL: 60}
            )

        self.assertEqual(result["type"], "create_entry")
        self.assertEqual(result["unique_id"], "aa:bb:cc:dd:ee:ff")

    async def test_zeroconf_falls_back_to_device_name_without_dhcp_mac(self) -> None:
        flow = recuair_config_flow.RecuairConfigFlow()
        flow.hass = self.hass
        with (
            patch.object(
                recuair_config_flow.RecuairApi,
                "get_data",
                AsyncMock(return_value=_sample_payload()),
            ),
            patch.object(
                recuair_config_flow,
                "async_get_mac_for_host",
                AsyncMock(return_value=None),
            ),
        ):
            result = await flow.async_step_zeroconf(
                ZeroconfServiceInfo(host="198.51.100.20", name="dc40._http._tcp.local.")
            )

        self.assertEqual(result["type"], "form")
        self.assertEqual(result["step_id"], "discovery_confirm")
        self.assertEqual(flow._unique_id, "Bedroom")

    async def test_none_unique_id_does_not_raise_in_config_flow_or_identity(
        self,
    ) -> None:
        legacy_entry = ConfigEntry(
            entry_id="entry_legacy",
            unique_id=None,
            title="Legacy",
            data={CONF_HOST: "198.51.100.99", CONF_SCAN_INTERVAL: 60},
        )
        self.assertEqual(recuair_identity.mac_connection(legacy_entry), set())
        self.assertEqual(
            recuair_identity.sensor_unique_id(legacy_entry, "co2"),
            "{('recuair', None)}_co2",
        )

        flow = recuair_config_flow.RecuairConfigFlow()
        flow.hass = self.hass
        flow._entries = [legacy_entry]
        with (
            patch.object(
                recuair_config_flow.RecuairApi,
                "get_data",
                AsyncMock(return_value=_sample_payload()),
            ),
            patch.object(
                recuair_config_flow,
                "async_get_mac_for_host",
                AsyncMock(return_value=None),
            ),
        ):
            result = await flow.async_step_user(
                {CONF_HOST: "198.51.100.100", CONF_SCAN_INTERVAL: 60}
            )
        self.assertEqual(result["type"], "create_entry")

    async def test_dhcp_migrates_legacy_entry_and_device_using_fallback_lookup(
        self,
    ) -> None:
        existing_entry = ConfigEntry(
            entry_id="entry_bedroom",
            unique_id="Bedroom",
            title="Bedroom",
            data={CONF_HOST: "192.0.2.10", CONF_SCAN_INTERVAL: 60},
            state=ConfigEntryState.LOADED,
        )
        device = dr.DeviceEntry(
            id="dev_1",
            identifiers={("recuair", "Bedroom")},
            connections=set(),
        )
        registry = dr.DeviceRegistry([device])
        existing_entry.add_update_listener(recuair_init.update_listener)
        self.hass.config_entries.async_entries = lambda domain=None: [existing_entry]

        flow = recuair_config_flow.RecuairConfigFlow()
        flow.hass = self.hass
        flow._entries = [existing_entry]
        with (
            patch.object(
                recuair_config_flow.RecuairApi,
                "get_data",
                AsyncMock(return_value=_sample_payload()),
            ),
            patch.object(dr, "async_get", return_value=registry),
        ):
            result = await flow.async_step_dhcp(
                DhcpServiceInfo(
                    ip="192.0.2.55",
                    hostname="dc40-bedroom",
                    macaddress="AA:BB:CC:DD:EE:FF",
                )
            )

        self.assertEqual(result["type"], "abort")
        self.assertEqual(result["reason"], "already_configured")
        self.assertEqual(existing_entry.unique_id, "aa:bb:cc:dd:ee:ff")
        self.assertEqual(existing_entry.data[CONF_HOST], "192.0.2.55")
        self.assertEqual(device.identifiers, {("recuair", "aa:bb:cc:dd:ee:ff")})
        self.assertEqual(
            device.connections, {(dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:dd:ee:ff")}
        )
        self.assertEqual(len(self.hass.created_tasks), 1)

    async def test_migrate_sensor_entity_ids_keeps_entity_and_removes_duplicates(
        self,
    ) -> None:
        entry = ConfigEntry(
            entry_id="entry_bedroom",
            unique_id="aa:bb:cc:dd:ee:ff",
            title="Bedroom",
            data={CONF_HOST: "192.0.2.55", CONF_SCAN_INTERVAL: 60},
        )
        legacy_co2 = er.RegistryEntry("sensor.bedroom_co2", "{('recuair', 'Bedroom')}_co2")
        dup_co2 = er.RegistryEntry("sensor.bedroom_co2_2", "aa:bb:cc:dd:ee:ff_co2")
        legacy_hum = er.RegistryEntry(
            "sensor.bedroom_humidity", "{('recuair', 'Bedroom')}_humidity"
        )
        registry = er.EntityRegistry([legacy_co2, dup_co2, legacy_hum])

        with patch.object(er, "async_get", return_value=registry):
            recuair_identity.migrate_sensor_entity_ids(
                self.hass, entry, "aa:bb:cc:dd:ee:ff"
            )

        by_entity_id = {e.entity_id: e.unique_id for e in registry.entries}
        self.assertEqual(
            by_entity_id,
            {
                "sensor.bedroom_co2": "aa:bb:cc:dd:ee:ff_co2",
                "sensor.bedroom_humidity": "aa:bb:cc:dd:ee:ff_humidity",
            },
        )
        self.assertEqual(registry.removed, ["sensor.bedroom_co2_2"])
        self.assertEqual(
            recuair_identity.sensor_unique_id(entry, "co2"),
            "aa:bb:cc:dd:ee:ff_co2",
        )

    async def test_dhcp_already_configured_mac_updates_host_without_http_fetch(
        self,
    ) -> None:
        existing_entry = ConfigEntry(
            entry_id="entry_bedroom",
            unique_id="aa:bb:cc:dd:ee:ff",
            title="Bedroom DC40",
            data={CONF_HOST: "192.0.2.10", CONF_SCAN_INTERVAL: 60},
            state=ConfigEntryState.LOADED,
        )
        existing_entry.add_update_listener(recuair_init.update_listener)
        self.hass.config_entries.async_entries = lambda domain=None: [existing_entry]
        self.hass.config_entries.flow.async_progress_by_handler.return_value = [
            {"flow_id": "adding_this_entry"}
        ]

        flow = recuair_config_flow.RecuairConfigFlow()
        flow.hass = self.hass
        flow._entries = [existing_entry]
        get_data_mock = AsyncMock(return_value=_sample_payload())
        with patch.object(recuair_config_flow.RecuairApi, "get_data", get_data_mock):
            result = await flow.async_step_dhcp(
                DhcpServiceInfo(
                    ip="192.0.2.77",
                    hostname="dc40-bedroom",
                    macaddress="AA:BB:CC:DD:EE:FF",
                )
            )

        self.assertEqual(result["type"], "abort")
        self.assertEqual(result["reason"], "already_configured")
        get_data_mock.assert_not_awaited()
        self.assertEqual(existing_entry.data[CONF_HOST], "192.0.2.77")
        self.assertEqual(len(self.hass.created_tasks), 1)
        # The flow that is adding this entry can still be in progress.
        self.hass.config_entries.flow.async_abort.assert_not_called()

    async def test_host_is_updated_when_another_device_owns_the_mac(self) -> None:
        entry = ConfigEntry(
            unique_id="Bedroom",
            data={CONF_HOST: "192.0.2.10", CONF_SCAN_INTERVAL: 60},
        )
        router_connection = (dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:dd:ee:ff")
        registry = dr.DeviceRegistry(
            [
                dr.DeviceEntry("dev_1", {("recuair", "Bedroom")}),
                dr.DeviceEntry("dev_2", {("router", "client")}, {router_connection}),
            ]
        )
        with patch.object(dr, "async_get", return_value=registry):
            await self._discover_over_dhcp(
                [entry], "Bedroom", "192.0.2.55", "aa:bb:cc:dd:ee:ff"
            )
        self.assertEqual(entry.unique_id, "Bedroom")
        self.assertEqual(entry.data[CONF_HOST], "192.0.2.55")

    async def test_host_is_updated_when_the_mac_card_was_ignored(self) -> None:
        mac_address = "aa:bb:cc:dd:ee:ff"
        ignored = ConfigEntry(entry_id="entry_ignored", unique_id=mac_address)
        ignored.source = "ignore"
        entry = ConfigEntry(
            unique_id="Bedroom",
            data={CONF_HOST: "192.0.2.10", CONF_SCAN_INTERVAL: 60},
        )
        _, result = await self._discover_over_dhcp(
            [ignored, entry], "Bedroom", "192.0.2.55", mac_address
        )
        self.assertEqual(result["type"], "abort")
        self.assertEqual(entry.data[CONF_HOST], "192.0.2.55")
        self.assertEqual(ignored.unique_id, mac_address)

    async def _discover_over_dhcp(self, entries, device_name, host, mac_address):
        """Run DHCP discovery of one unit against the given entries."""
        self.hass.config_entries.async_entries = lambda domain=None: entries
        flow = recuair_config_flow.RecuairConfigFlow()
        flow.hass = self.hass
        flow._entries = entries
        payload = {**_sample_payload(), "device_name": device_name}
        with patch.object(
            recuair_config_flow.RecuairApi, "get_data", AsyncMock(return_value=payload)
        ):
            result = await flow.async_step_dhcp(
                DhcpServiceInfo(ip=host, hostname="dc40", macaddress=mac_address)
            )
        return flow, result

    async def test_new_unit_on_stale_host_does_not_take_over_entry(self) -> None:
        cases = (
            ("aa:bb:cc:dd:ee:ff", {}, "form"),
            ("aa:bb:cc:dd:ee:ff", {CONF_HOST: "192.0.2.20"}, "form"),
            ("Bedroom", {}, "abort"),
        )
        for unique_id, options, expected_type in cases:
            entry = ConfigEntry(
                unique_id=unique_id,
                data={CONF_HOST: "192.0.2.10", CONF_SCAN_INTERVAL: 60},
                options=dict(options),
            )
            with self.subTest(unique_id=unique_id, options=options):
                _, result = await self._discover_over_dhcp(
                    [entry], "Living", "192.0.2.10", "11:22:33:44:55:66"
                )
                self.assertEqual(result["type"], expected_type)
                self.assertEqual(entry.unique_id, unique_id)
                self.assertEqual(entry.data[CONF_HOST], "192.0.2.10")
                self.assertEqual(entry.options, options)

    async def test_name_match_wins_over_stale_host_of_another_entry(self) -> None:
        stale = ConfigEntry(
            entry_id="entry_stale",
            unique_id="Bedroom",
            data={CONF_HOST: "192.0.2.10", CONF_SCAN_INTERVAL: 60},
        )
        moved = ConfigEntry(
            entry_id="entry_moved",
            unique_id="Living",
            data={CONF_HOST: "192.0.2.11", CONF_SCAN_INTERVAL: 60},
        )
        await self._discover_over_dhcp(
            [stale, moved], "Living", "192.0.2.10", "11:22:33:44:55:66"
        )
        self.assertEqual(stale.unique_id, "Bedroom")
        self.assertEqual(moved.unique_id, "11:22:33:44:55:66")
        self.assertEqual(moved.data[CONF_HOST], "192.0.2.10")

    async def test_leftover_discovery_card_does_not_break_the_configured_unit(
        self,
    ) -> None:
        mac_address = "aa:bb:cc:dd:ee:ff"
        for source, unique_id, answer, expected_type, expected_reason in (
            ("zeroconf", "Bedroom", "Bedroom", "abort", "already_configured"),
            ("zeroconf", mac_address, None, "abort", "already_configured"),
            ("ignore", "Bedroom", "Bedroom", "create_entry", None),
            ("ignore", "Bedroom", "Living", "abort", "cannot_connect"),
            ("ignore", "Bedroom", None, "form", None),
        ):
            with self.subTest(source=source, unique_id=unique_id, answer=answer):
                flow, result = await self._discover_over_dhcp(
                    [], "Bedroom", "192.0.2.10", mac_address
                )
                self.assertEqual(result["type"], "form")

                # The other card of the unit is handled during the request.
                entry = ConfigEntry(
                    unique_id=unique_id, data={CONF_HOST: "192.0.2.55"}
                )
                entry.source = source

                async def get_data(_api, flow=flow, entry=entry, name=answer):
                    flow._entries = [entry]
                    return {**_sample_payload(), "device_name": name} if name else None

                with patch.object(
                    recuair_config_flow.RecuairApi, "get_data", get_data
                ):
                    result = await flow.async_step_discovery_confirm(
                        {CONF_SCAN_INTERVAL: 60}
                    )
                self.assertEqual(result["type"], expected_type)
                self.assertEqual(result.get("reason"), expected_reason)
                self.assertEqual(entry.unique_id, unique_id)
                self.assertEqual(entry.data[CONF_HOST], "192.0.2.55")

    async def test_moved_unit_replaces_only_its_card_with_the_old_host(self) -> None:
        bedroom_mac = "aa:bb:cc:dd:ee:ff"
        cards = {}
        flows = self.hass.config_entries.flow
        flows.async_progress_by_handler.side_effect = lambda _handler, match_context: [
            {"flow_id": flow_id, "context": context}
            for flow_id, context in cards.items()
            if match_context.items() <= context.items()
        ]
        flows.async_abort.side_effect = cards.pop
        for flow_id, name, host, mac_address in (
            ("bedroom", "Bedroom", "192.0.2.10", bedroom_mac),
            ("living", "Living", "192.0.2.20", "11:22:33:44:55:66"),
        ):
            flow, _ = await self._discover_over_dhcp([], name, host, mac_address)
            cards[flow_id] = flow.context

        with self.assertRaisesRegex(RuntimeError, "already_in_progress"):
            await self._discover_over_dhcp([], "Bedroom", "192.0.2.10", bedroom_mac)
        self.assertEqual(set(cards), {"bedroom", "living"})

        _, result = await self._discover_over_dhcp(
            [], "Bedroom", "192.0.2.55", bedroom_mac
        )
        self.assertEqual(result["type"], "form")
        self.assertEqual(set(cards), {"living"})

    async def test_mac_lookup_ignores_host_with_several_dhcp_records(self) -> None:
        unit = DhcpServiceInfo("192.0.2.23", "dc40", "aabbccddeeff")
        phone = DhcpServiceInfo("192.0.2.23", "phone", "112233445566")
        other = DhcpServiceInfo("192.0.2.40", "tablet", "223344556677")
        for records, expected in (
            ([other, unit, unit], "aa:bb:cc:dd:ee:ff"),
            ([phone, unit], None),
        ):
            with (
                self.subTest(expected=expected),
                patch.object(
                    dhcp, "async_discovered_service_info", return_value=records
                ),
            ):
                self.assertEqual(
                    await recuair_identity.async_get_mac_for_host(
                        self.hass, "192.0.2.23"
                    ),
                    expected,
                )

    async def test_mac_lookup_without_dhcp_integration_returns_none(self) -> None:
        with patch.object(
            dhcp, "async_discovered_service_info", side_effect=KeyError("dhcp")
        ):
            self.assertIsNone(
                await recuair_identity.async_get_mac_for_host(self.hass, "192.0.2.23")
            )

    async def test_setup_ignores_mac_of_another_device_on_stale_host(self) -> None:
        for unique_id in ("aa:bb:cc:dd:ee:ff", "Bedroom"):
            entry = ConfigEntry(
                unique_id=unique_id,
                data={CONF_HOST: "192.0.2.10", CONF_SCAN_INTERVAL: 60},
            )
            with (
                self.subTest(unique_id=unique_id),
                patch.object(
                    recuair_init.RecuairApi, "get_data", AsyncMock(return_value=None)
                ),
                patch.object(
                    recuair_init,
                    "async_get_mac_for_host",
                    AsyncMock(return_value="11:22:33:44:55:66"),
                ),
            ):
                with self.assertRaises(UpdateFailed):
                    await recuair_init.async_setup_entry(self.hass, entry)
                self.assertEqual(entry.unique_id, unique_id)

    async def test_setup_moves_named_entry_to_mac_after_unit_answers(self) -> None:
        entry = ConfigEntry(
            unique_id="Bedroom",
            data={CONF_HOST: "192.0.2.10", CONF_SCAN_INTERVAL: 60},
        )
        entities = er.EntityRegistry(
            [er.RegistryEntry("sensor.bedroom_co2", "{('recuair', 'Bedroom')}_co2")]
        )
        with (
            patch.object(
                recuair_init.RecuairApi,
                "get_data",
                AsyncMock(return_value=_sample_payload()),
            ),
            patch.object(
                recuair_init,
                "async_get_mac_for_host",
                AsyncMock(return_value="aa:bb:cc:dd:ee:ff"),
            ),
            patch.object(er, "async_get", return_value=entities),
        ):
            flows = self.hass.config_entries.flow
            flows.async_progress_by_handler.return_value = [{"flow_id": "mac_card"}]
            self.assertTrue(await recuair_init.async_setup_entry(self.hass, entry))

        # Ignoring an open card with the new ID would delete this entry.
        flows.async_progress_by_handler.assert_called_once_with(
            "recuair", match_context={"unique_id": "aa:bb:cc:dd:ee:ff"}
        )
        flows.async_abort.assert_called_once_with("mac_card")
        self.assertEqual(entry.unique_id, "aa:bb:cc:dd:ee:ff")
        self.assertEqual(entities.entries[0].unique_id, "aa:bb:cc:dd:ee:ff_co2")
        coordinator = self.hass.data["recuair"][entry.entry_id]
        self.assertEqual(
            coordinator.device_info["identifiers"], {("recuair", "aa:bb:cc:dd:ee:ff")}
        )


if __name__ == "__main__":
    unittest.main()
