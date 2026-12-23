"""Data update coordinator for the Nissan Leaf Canada integration.

Read-only by design: api.py implements cached-data queries only,
so no climate/lock/horn/charge command can be sent.
Only cached cloud data is polled; the vehicle is never woken.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_JANUS_BATTERY,
    CONF_LAST_JANUS_AT,
    CONF_LAST_WAKE_AT,
    CONF_SCAN_INTERVAL,
    CONF_TOKENS,
    CONF_VIN,
    CONF_WAKE_INTERVAL_HOURS,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_WAKE_INTERVAL_HOURS,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


@dataclass
class LeafData:
    """One poll of cached Nissan cloud data."""

    vehicle: Any  # api.Vehicle
    status: Any  # api.VehicleStatus
    location: Any | None  # api.VehicleLocation | None


class NissanLeafCoordinator(DataUpdateCoordinator[LeafData]):
    """Poll cached MyNISSAN Canada data for one vehicle."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        minutes = entry.options.get(CONF_SCAN_INTERVAL)
        interval = timedelta(minutes=minutes) if minutes else DEFAULT_SCAN_INTERVAL
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=interval)
        self.entry = entry
        self.vin: str = entry.data[CONF_VIN]
        self._client: Any = None
        self._vehicle: Any = None

    def _make_client(self) -> Any:
        from .api import NissanCanadaClient, Tokens

        saved = self.entry.data.get(CONF_TOKENS) or {}
        tokens = None
        if saved.get("access_token") and saved.get("refresh_token"):
            tokens = Tokens(
                access_token=saved["access_token"],
                refresh_token=saved["refresh_token"],
                id_token=saved.get("id_token"),
            )

        async def _save_tokens(new_tokens: Any) -> None:
            data = {
                **self.entry.data,
                CONF_TOKENS: {
                    "access_token": new_tokens.access_token,
                    "refresh_token": new_tokens.refresh_token,
                    "id_token": new_tokens.id_token,
                },
            }
            self.hass.config_entries.async_update_entry(self.entry, data=data)

        return NissanCanadaClient(
            async_get_clientsession(self.hass),
            tokens=tokens,
            token_listener=_save_tokens,
            email=self.entry.data.get(CONF_EMAIL),
            password=self.entry.data.get(CONF_PASSWORD),
            # api.py implements cached-data queries only; no commands exist.
        )

    async def _async_authenticate(self) -> None:
        await self._client.async_authenticate(
            self.entry.data[CONF_EMAIL], self.entry.data[CONF_PASSWORD]
        )

    async def _async_update_data(self) -> LeafData:
        from .api import AuthenticationError, NissanError

        if self._client is None:
            self._client = self._make_client()
            if not (self.entry.data.get(CONF_TOKENS) or {}).get("access_token"):
                try:
                    await self._async_authenticate()
                except AuthenticationError as err:
                    raise ConfigEntryAuthFailed("MyNISSAN sign-in failed") from err
                except NissanError as err:
                    raise UpdateFailed(f"MyNISSAN sign-in error: {err}") from err

        try:
            return await self._async_fetch()
        except AuthenticationError:
            # Saved tokens may have expired/revoked: one re-auth, one retry.
            _LOGGER.debug("Nissan tokens rejected, re-authenticating once")
            try:
                await self._async_authenticate()
                return await self._async_fetch()
            except AuthenticationError as err:
                raise ConfigEntryAuthFailed("MyNISSAN sign-in failed") from err
            except NissanError as err:
                raise UpdateFailed(f"MyNISSAN error: {err}") from err
        except NissanError as err:
            raise UpdateFailed(f"MyNISSAN error: {err}") from err

    async def _async_fetch(self) -> LeafData:
        from .api import NissanError

        if self._vehicle is None:
            vehicles = await self._client.async_get_vehicles()
            self._vehicle = next(
                (v for v in vehicles if v.vin == self.vin),
                vehicles[0] if vehicles else None,
            )
            if self._vehicle is None:
                raise UpdateFailed("No vehicles on this MyNISSAN account")
            self.vin = self._vehicle.vin

        status = await self._client.async_get_vehicle_status(self.vin)
        if status.battery is None or status.battery.level is None:
            # 2018-2025 LEAF: no battery in CCS GraphQL; Janus has it.
            status = await self._async_merge_janus_battery(status)
        else:
            await self._async_maybe_wake()

        location = None
        try:
            location = await self._client.async_get_vehicle_location(self.vin)
        except NissanError as err:
            # Location needs a package that includes it; charge data must
            # keep working without it.
            _LOGGER.debug("Vehicle location unavailable: %s", err)

        return LeafData(vehicle=self._vehicle, status=status, location=location)


    async def _async_merge_janus_battery(self, status: Any) -> Any:
        """Fill battery from Janus, rate-limited to the wake interval.

        The Janus charging-status request appears to wake the car, so
        it runs at most once per wake interval (default daily, 0 =
        never); between fetches the last result is persisted in the
        config entry and reused, including across HA restarts.
        """
        from dataclasses import replace

        from .api import battery_from_dict, battery_to_dict

        cached_raw = self.entry.data.get(CONF_JANUS_BATTERY)
        cached = battery_from_dict(cached_raw) if isinstance(cached_raw, dict) else None
        hours = self.entry.options.get(
            CONF_WAKE_INTERVAL_HOURS, DEFAULT_WAKE_INTERVAL_HOURS
        )
        due = bool(hours)
        if due:
            last_raw = self.entry.data.get(CONF_LAST_JANUS_AT)
            if last_raw:
                try:
                    last = datetime.fromisoformat(str(last_raw))
                except ValueError:
                    last = None
                if last is not None and datetime.now(timezone.utc) - last < timedelta(
                    hours=float(hours)
                ):
                    due = False
        if due:
            try:
                battery = await self._client.async_get_janus_battery_status(self.vin)
            except Exception as err:  # Janus is best-effort; GraphQL data stands
                _LOGGER.warning("Janus battery fetch failed: %s", err)
                battery = None
            if battery is not None and battery.level is not None:
                cached = battery
                data = {
                    **self.entry.data,
                    CONF_JANUS_BATTERY: battery_to_dict(battery),
                    CONF_LAST_JANUS_AT: datetime.now(timezone.utc).isoformat(),
                }
                self.hass.config_entries.async_update_entry(self.entry, data=data)
        if cached is not None:
            return replace(status, battery=cached)
        return status

    async def _async_maybe_wake(self) -> None:
        """Wake the car at most once per configured interval (default daily)."""
        hours = self.entry.options.get(
            CONF_WAKE_INTERVAL_HOURS, DEFAULT_WAKE_INTERVAL_HOURS
        )
        if not hours:
            return
        last_raw = self.entry.data.get(CONF_LAST_WAKE_AT)
        now = datetime.now(timezone.utc)
        if last_raw:
            try:
                last = datetime.fromisoformat(str(last_raw))
            except ValueError:
                last = None
            if last is not None and now - last < timedelta(hours=float(hours)):
                return
        try:
            ok = await self._client.async_refresh_battery_status(self.vin)
        except Exception as err:  # wake is best-effort; cached poll continues
            _LOGGER.debug("Battery refresh wake failed: %s", err)
            return
        _LOGGER.debug("Battery refresh wake sent (success=%s)", ok)
        data = {**self.entry.data, CONF_LAST_WAKE_AT: now.isoformat()}
        self.hass.config_entries.async_update_entry(self.entry, data=data)
