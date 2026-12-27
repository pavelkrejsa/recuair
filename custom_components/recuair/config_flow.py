"""Config flow for Recuair."""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_SCAN_INTERVAL
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .api import RecuairApi
from .const import DOMAIN, MODEL
from .identity import (
    async_get_mac_for_host,
    async_update_entry_host,
    async_update_entry_identity,
    can_adopt_mac,
    is_mac_address,
)

_LOGGER = logging.getLogger(__name__)


def _device_title(device_name: str) -> str:
    """Include the supported model in a device's Home Assistant title."""
    if MODEL.casefold() in device_name.casefold():
        return device_name
    return f"{device_name} {MODEL}"


class RecuairConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Recuair config flow."""

    VERSION = 1

    def _find_existing_entry(
        self,
        host: str,
        unique_id: str,
        device_name: str,
        include_ignore: bool | None = None,
    ) -> ConfigEntry | None:
        """Find the config entry for this device by ID, then name, then host."""
        entries = self._async_current_entries(include_ignore)
        for entry in entries:
            if entry.unique_id == unique_id:
                return entry
        for entry in entries:
            if entry.unique_id is not None and can_adopt_mac(entry, device_name):
                return entry

        # A host can be stale, so it is the weakest match and never outweighs
        # two different MACs.
        normalized_host = host.strip()
        for entry in entries:
            if (
                entry.options.get(CONF_HOST, entry.data.get(CONF_HOST))
                != normalized_host
            ):
                continue
            if is_mac_address(unique_id) and is_mac_address(entry.unique_id):
                continue
            return entry
        return None

    def _async_update_existing_entry(
        self,
        host: str,
        mac_address: str | None,
        device_name: str,
    ) -> bool:
        """Update the entry that covers this device, or return False without one."""
        # The user can ignore one card of a unit and add the other, so an ignored
        # entry counts only when no real entry matches.
        unique_id = mac_address or device_name
        entry = self._find_existing_entry(
            host, unique_id, device_name, include_ignore=False
        ) or self._find_existing_entry(host, unique_id, device_name)
        if entry is None:
            return False
        if mac_address is None:
            async_update_entry_host(self.hass, entry, host)
        elif entry.unique_id == mac_address or can_adopt_mac(entry, device_name):
            async_update_entry_identity(self.hass, entry, mac_address, host)
        return True

    def _async_close_cards_with_old_host(self, unique_id: str, host: str) -> None:
        """Close open discovery cards of this unit that show another host.

        The unit answered at the new host. A card with the old host cannot add the
        unit, and Home Assistant rejects the new card while the old one is open.
        """
        for flow in self._async_in_progress(match_context={"unique_id": unique_id}):
            # Only discovery cards have a host here, so a manual setup continues.
            card_host = flow["context"].get("title_placeholders", {}).get("host")
            if card_host is not None and card_host != host:
                self.hass.config_entries.flow.async_abort(flow["flow_id"])

    async def _async_handle_discovered_device(
        self, host: str, mac_address: str | None, device_name: str
    ) -> ConfigFlowResult:
        """Identify a discovered device by DHCP MAC when available, else device name."""
        unique_id = mac_address or device_name
        if self._async_update_existing_entry(host, mac_address, device_name):
            return self.async_abort(reason="already_configured")

        self._async_close_cards_with_old_host(unique_id, host)
        await self.async_set_unique_id(unique_id)
        self._abort_if_unique_id_configured(updates={CONF_HOST: host})
        device_title = _device_title(device_name)
        self.context["title_placeholders"] = {"name": device_title, "host": host}
        self._discovered_host = host
        self._discovered_mac = mac_address
        self._discovered_device_name = device_name
        self._discovered_device_title = device_title
        return await self.async_step_discovery_confirm()

    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> ConfigFlowResult:
        """Handle device discovery from Home Assistant's DHCP integration."""
        host = discovery_info.ip
        mac_address = format_mac(discovery_info.macaddress)
        existing_entry = next(
            (
                entry
                for entry in self._async_current_entries(include_ignore=False)
                if entry.unique_id == mac_address
            ),
            None,
        )
        if existing_entry is not None:
            async_update_entry_identity(self.hass, existing_entry, mac_address, host)
            return self.async_abort(reason="already_configured")

        session = async_get_clientsession(self.hass)
        device_data = await RecuairApi(host, session).get_data()
        device_name = (device_data or {}).get("device_name")
        if not device_name:
            return self.async_abort(reason="cannot_connect")
        return await self._async_handle_discovered_device(
            host, mac_address, device_name
        )

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        """Handle a Recuair device discovered over mDNS."""
        host = discovery_info.host
        session = async_get_clientsession(self.hass)
        api = RecuairApi(host, session)
        device_data = await api.get_data()
        device_name = (device_data or {}).get("device_name")

        if not device_name:
            return self.async_abort(reason="cannot_connect")

        mac_address = await async_get_mac_for_host(self.hass, host)
        return await self._async_handle_discovered_device(
            host, mac_address, device_name
        )

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm a discovered Recuair device."""
        errors = {}
        if user_input is not None:
            if user_input[CONF_SCAN_INTERVAL] < 60:
                errors["base"] = "min_scan_interval"
            else:
                session = async_get_clientsession(self.hass)
                data = await RecuairApi(self._discovered_host, session).get_data()
                # One unit can have a second discovery card under its name or
                # MAC, and the user can confirm it during the request above.
                # An ignored card must not block the one being confirmed.
                # This card can be old, so never write its host to the entry.
                if self._find_existing_entry(
                    self._discovered_host,
                    self._discovered_mac or self._discovered_device_name,
                    self._discovered_device_name,
                    include_ignore=False,
                ):
                    return self.async_abort(reason="already_configured")
                device_name = (data or {}).get("device_name")
                if device_name == self._discovered_device_name:
                    return self.async_create_entry(
                        title=self._discovered_device_title,
                        data={
                            CONF_HOST: self._discovered_host,
                            CONF_SCAN_INTERVAL: user_input[CONF_SCAN_INTERVAL],
                        },
                    )
                if device_name:
                    # Another unit has this IP now.
                    return self.async_abort(reason="cannot_connect")
                # DHCP discovery does not repeat a closed card, so allow a retry.
                errors["base"] = "cannot_connect"

        return self.async_show_form(
            step_id="discovery_confirm",
            data_schema=vol.Schema({
                vol.Required(CONF_SCAN_INTERVAL, default=60): int,
            }),
            description_placeholders={
                "model": self._discovered_device_title,
                "host": self._discovered_host,
            },
            errors=errors,
        )

    async def async_step_user(self, user_input=None):
        """Handle a flow initialized by the user."""
        errors = {}
        if user_input is not None:
            if user_input.get(CONF_SCAN_INTERVAL, 60) < 60:
                errors["base"] = "min_scan_interval"
            else:
                host = user_input[CONF_HOST].strip()
                session = async_get_clientsession(self.hass)
                api = RecuairApi(host, session)
                try:
                    data = await api.get_data()
                except Exception:
                    _LOGGER.exception("Unexpected exception")
                    errors["base"] = "unknown"
                else:
                    device_name = (data or {}).get("device_name")
                    if not device_name:
                        errors["base"] = "cannot_connect"
                    else:
                        mac_address = await async_get_mac_for_host(self.hass, host)
                        unique_id = mac_address or device_name
                        if self._async_update_existing_entry(
                            host, mac_address, device_name
                        ):
                            return self.async_abort(reason="already_configured")
                        # An open discovery card must not block a manual setup.
                        await self.async_set_unique_id(
                            unique_id, raise_on_progress=False
                        )
                        self._abort_if_unique_id_configured()
                        return self.async_create_entry(
                            title=_device_title(device_name),
                            data={**user_input, CONF_HOST: host},
                        )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(CONF_HOST): str,
                vol.Required(CONF_SCAN_INTERVAL, default=60): int,
            }),
            errors=errors,
        )

    @staticmethod
    def async_get_options_flow(config_entry):
        """Get the options flow for this handler."""
        return RecuairOptionsFlowHandler()


class RecuairOptionsFlowHandler(config_entries.OptionsFlow):
    """Handle Recuair options."""

    async def async_step_init(self, user_input=None):
        """Manage the options."""
        errors = {}

        if user_input is not None:
            if user_input.get(CONF_SCAN_INTERVAL, 60) < 60:
                errors["base"] = "min_scan_interval"
            else:
                try:
                    host = user_input[CONF_HOST].strip()
                    session = async_get_clientsession(self.hass)
                    api = RecuairApi(host, session)
                    data = await api.get_data()
                    if data and data.get("device_name"):
                        return self.async_create_entry(
                            title="", data={**user_input, CONF_HOST: host}
                        )
                    else:
                        errors["base"] = "cannot_connect"
                except Exception:
                    _LOGGER.exception("Unexpected exception")
                    errors["base"] = "unknown"

        current_host = self.config_entry.options.get(
            CONF_HOST, self.config_entry.data.get(CONF_HOST, "")
        )
        current_scan = self.config_entry.options.get(
            CONF_SCAN_INTERVAL, self.config_entry.data.get(CONF_SCAN_INTERVAL, 60)
        )

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Required(CONF_HOST, default=current_host): str,
                vol.Optional(CONF_SCAN_INTERVAL, default=current_scan): int,
            }),
            errors=errors,
        )
