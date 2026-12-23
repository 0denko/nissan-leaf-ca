"""Config flow for the Nissan Leaf Canada integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_SCAN_INTERVAL,
    CONF_TOKENS,
    CONF_WAKE_INTERVAL_HOURS,
    DEFAULT_WAKE_INTERVAL_HOURS,
    MAX_WAKE_INTERVAL_HOURS,
    MIN_WAKE_INTERVAL_HOURS,
    CONF_VIN,
    DOMAIN,
    MAX_SCAN_INTERVAL_MINUTES,
    MIN_SCAN_INTERVAL_MINUTES,
)

_LOGGER = logging.getLogger(__name__)


class NissanLeafConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Nissan Leaf Canada."""

    VERSION = 1

    def __init__(self) -> None:
        self._email: str = ""
        self._password: str = ""
        self._tokens: dict[str, Any] = {}
        self._vehicles: list[Any] = []

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._email = user_input[CONF_EMAIL].strip()
            self._password = user_input[CONF_PASSWORD]
            try:
                self._vehicles = await self._async_validate()
            except _InvalidAuth:
                errors["base"] = "invalid_auth"
            except _CannotConnect:
                errors["base"] = "cannot_connect"
            else:
                if not self._vehicles:
                    errors["base"] = "no_vehicles"
                elif len(self._vehicles) == 1:
                    return await self._async_create(self._vehicles[0])
                return await self.async_step_vehicle()

        schema = vol.Schema(
            {
                vol.Required(CONF_EMAIL): str,
                vol.Required(CONF_PASSWORD): str,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_vehicle(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        if user_input is not None:
            vehicle = next(v for v in self._vehicles if v.vin == user_input[CONF_VIN])
            return await self._async_create(vehicle)

        options = {
            v.vin: v.nickname or f"{v.year or ''} {v.model or 'Nissan'}".strip()
            for v in self._vehicles
        }
        schema = vol.Schema({vol.Required(CONF_VIN): vol.In(options)})
        return self.async_show_form(step_id="vehicle", data_schema=schema)

    async def _async_validate(self) -> list[Any]:
        from .api import AuthenticationError, NissanApiError, NissanCanadaClient

        captured: dict[str, Any] = {}

        def _capture(tokens: Any) -> None:
            captured.update(
                access_token=tokens.access_token,
                refresh_token=tokens.refresh_token,
                id_token=tokens.id_token,
            )

        client = NissanCanadaClient(
            async_get_clientsession(self.hass),
            token_listener=_capture,
        )
        try:
            await client.async_authenticate(self._email, self._password)
            vehicles = await client.async_get_vehicles()
        except AuthenticationError as err:
            raise _InvalidAuth from err
        except NissanApiError as err:
            _LOGGER.debug("MyNISSAN validation failed: %s", err)
            raise _CannotConnect from err
        self._tokens = captured
        return list(vehicles)

    async def _async_create(self, vehicle: Any) -> FlowResult:
        await self.async_set_unique_id(vehicle.vin)
        self._abort_if_unique_id_configured()
        title = vehicle.nickname or f"{vehicle.year or ''} {vehicle.model or 'Leaf'}".strip()
        return self.async_create_entry(
            title=title,
            data={
                CONF_EMAIL: self._email,
                CONF_PASSWORD: self._password,
                CONF_VIN: vehicle.vin,
                CONF_TOKENS: self._tokens,
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return NissanLeafOptionsFlow(config_entry)


class NissanLeafOptionsFlow(config_entries.OptionsFlow):
    """Options: how often to poll cached cloud data."""

    def __init__(self, entry: config_entries.ConfigEntry) -> None:
        self._entry = entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        current = self._entry.options.get(CONF_SCAN_INTERVAL, 30)
        wake = self._entry.options.get(
            CONF_WAKE_INTERVAL_HOURS, DEFAULT_WAKE_INTERVAL_HOURS
        )
        schema = vol.Schema(
            {
                vol.Required(CONF_SCAN_INTERVAL, default=current): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=MIN_SCAN_INTERVAL_MINUTES, max=MAX_SCAN_INTERVAL_MINUTES),
                ),
                vol.Required(CONF_WAKE_INTERVAL_HOURS, default=wake): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=MIN_WAKE_INTERVAL_HOURS, max=MAX_WAKE_INTERVAL_HOURS),
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)


class _InvalidAuth(Exception):
    """MyNISSAN rejected the credentials."""


class _CannotConnect(Exception):
    """MyNISSAN could not be reached or returned an error."""
