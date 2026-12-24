"""Data update coordinator for the Nissan Leaf Canada integration.

Read-only by design: no climate/lock/horn/charge command exists.
Cached cloud data is polled on an interval; waking the car for fresh
battery status is rate-limited (daily by default), except for the
manual Refresh button, which bypasses that limit with a debounce.
"""

from __future__ import annotations

import asyncio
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
    MANUAL_REFRESH_DEBOUNCE_MINUTES,
    MANUAL_REFRESH_POLL_SECONDS,
    MANUAL_REFRESH_TIMEOUT_SECONDS,
    MANUAL_WAKE_SETTLE_SECONDS,
)
from .util import battery_is_fresh, manual_refresh_allowed

_LOGGER = logging.getLogger(__name__)


@dataclass
class LeafData:
    """One poll of cached Nissan cloud data."""

    vehicle: Any  # api.Vehicle
    status: Any  # api.VehicleStatus
    location: Any | None  # api.VehicleLocation | None
    # Manual refresh outcome: "fresh" (car timestamp advanced),
    # "stale" (timed out on old data), "ok" (GraphQL vehicle), None
    # for scheduled polls.
    manual_result: str | None = None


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
        self._fetch_lock = asyncio.Lock()
        self._last_manual_refresh_at: datetime | None = None
        # Visible manual-refresh feedback for the button/entities.
        self.manual_refreshing = False
        self.last_manual_refresh_completed_at: datetime | None = None
        self.last_manual_refresh_ok: bool | None = None
        self.last_manual_refresh_result: str | None = None
        self._manual_task: asyncio.Task | None = None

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

    def start_manual_refresh(self) -> bool:
        """Start a manual refresh in the background (Refresh button).

        Bypasses the wake-interval rate limit, including wake interval
        0 = never. Debounced to one attempt per
        MANUAL_REFRESH_DEBOUNCE_MINUTES; extra presses are ignored.
        Returns immediately so the button press registers in the UI;
        progress is visible on the Refreshing binary sensor and the
        Last manual refresh timestamp. The Nissan wake/Janus fetch
        itself typically takes tens of seconds.
        """
        now = datetime.now(timezone.utc)
        debounce = timedelta(minutes=MANUAL_REFRESH_DEBOUNCE_MINUTES)
        if not manual_refresh_allowed(self._last_manual_refresh_at, now, debounce):
            _LOGGER.info(
                "Manual refresh ignored: last attempt under %s min ago",
                MANUAL_REFRESH_DEBOUNCE_MINUTES,
            )
            return False
        # Stamp before fetching so presses during the (slow) fetch and
        # after a failure are debounced too.
        self._last_manual_refresh_at = now
        self.manual_refreshing = True
        self.async_update_listeners()
        self._manual_task = self.hass.async_create_task(
            self._async_run_manual_refresh()
        )
        return True

    async def _async_run_manual_refresh(self) -> bool:
        try:
            data = await self._async_update_data(force=True)
        except (UpdateFailed, ConfigEntryAuthFailed) as err:
            _LOGGER.warning("Manual refresh failed: %s", err)
            self.last_manual_refresh_ok = False
            self.last_manual_refresh_result = "failed"
            return False
        else:
            self.async_set_updated_data(data)
            result = data.manual_result or "ok"
            self.last_manual_refresh_result = result
            self.last_manual_refresh_ok = result in ("fresh", "ok")
            _LOGGER.info("Manual refresh complete: %s", result)
            return self.last_manual_refresh_ok
        finally:
            self.manual_refreshing = False
            self.last_manual_refresh_completed_at = datetime.now(timezone.utc)
            self.async_update_listeners()

    async def async_manual_refresh(self) -> bool:
        """Start a manual refresh and wait for it (for callers/tests)."""
        if not self.start_manual_refresh():
            return False
        assert self._manual_task is not None
        return await self._manual_task

    def async_cancel_manual_refresh(self) -> None:
        """Cancel a running manual refresh (config entry unload)."""
        if self._manual_task is not None and not self._manual_task.done():
            self._manual_task.cancel()

    async def _async_update_data(self, force: bool = False) -> LeafData:
        # Serialize scheduled polls and manual refreshes so a press
        # cannot race a poll into duplicate Janus/wake requests.
        async with self._fetch_lock:
            return await self._async_update_data_locked(force)

    async def _async_update_data_locked(self, force: bool) -> LeafData:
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
            return await self._async_fetch(force=force)
        except AuthenticationError:
            # Saved tokens may have expired/revoked: one re-auth, one retry.
            _LOGGER.debug("Nissan tokens rejected, re-authenticating once")
            try:
                await self._async_authenticate()
                return await self._async_fetch(force=force)
            except AuthenticationError as err:
                raise ConfigEntryAuthFailed("MyNISSAN sign-in failed") from err
            except NissanError as err:
                return self._cached_fallback_or_raise(err)
        except NissanError as err:
            return self._cached_fallback_or_raise(err)

    def _cached_fallback_or_raise(self, err: Exception) -> LeafData:
        """Serve persisted Janus battery when Nissan is unreachable.

        A network outage should not blank every entity: the last Janus
        result is already persisted in the config entry. Only raise
        UpdateFailed when there is no cached battery to show.
        """
        from .api import Vehicle, VehicleStatus, battery_from_dict

        cached_raw = self.entry.data.get(CONF_JANUS_BATTERY)
        cached = battery_from_dict(cached_raw) if isinstance(cached_raw, dict) else None
        if cached is None or cached.level is None:
            raise UpdateFailed(f"MyNISSAN error: {err}") from err
        _LOGGER.warning(
            "MyNISSAN unreachable (%s); serving persisted battery data", err
        )
        vehicle = self._vehicle or Vehicle(
            vin=self.vin, year=None, model=None, nickname=self.entry.title
        )
        status = VehicleStatus(
            battery=cached,
            doors=None,
            odometer_value=None,
            odometer_unit=None,
            odometer_recorded_at=None,
            warning_messages=(),
        )
        return LeafData(vehicle=vehicle, status=status, location=None)

    async def _async_fetch(self, force: bool = False) -> LeafData:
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
        manual_result: str | None = None
        if status.battery is None or status.battery.level is None:
            # 2018-2025 LEAF: no battery in CCS GraphQL; Janus has it.
            if force:
                status, manual_result = await self._async_manual_janus_refresh(status)
            else:
                status = await self._async_merge_janus_battery(status)
        elif force:
            # GraphQL vehicle: wake now, give the car a moment to
            # report, then re-poll cached status once.
            await self._async_wake_now()
            await asyncio.sleep(MANUAL_WAKE_SETTLE_SECONDS)
            status = await self._client.async_get_vehicle_status(self.vin)
            if status.battery is None or status.battery.level is None:
                status, manual_result = await self._async_manual_janus_refresh(status)
            else:
                manual_result = "ok"
        else:
            await self._async_maybe_wake()

        location = None
        try:
            location = await self._client.async_get_vehicle_location(self.vin)
        except NissanError as err:
            # Location needs a package that includes it; charge data must
            # keep working without it.
            _LOGGER.debug("Vehicle location unavailable: %s", err)

        return LeafData(
            vehicle=self._vehicle,
            status=status,
            location=location,
            manual_result=manual_result,
        )

    def _cached_janus_battery(self) -> Any:
        from .api import battery_from_dict

        cached_raw = self.entry.data.get(CONF_JANUS_BATTERY)
        if isinstance(cached_raw, dict):
            return battery_from_dict(cached_raw)
        return None

    def _persist_janus_battery(self, battery: Any) -> None:
        from .api import battery_to_dict

        data = {
            **self.entry.data,
            CONF_JANUS_BATTERY: battery_to_dict(battery),
            CONF_LAST_JANUS_AT: datetime.now(timezone.utc).isoformat(),
        }
        self.hass.config_entries.async_update_entry(self.entry, data=data)

    async def _async_manual_janus_refresh(self, status: Any) -> tuple[Any, str]:
        """Wake the car, then poll Janus until its timestamp advances.

        A single Janus fetch can return the pre-wake cached record, so
        freshness is judged by the car-report timestamp
        (lastUpdatedDateAndTime), not by values changing. Refreshing
        stays on for the whole wait; on timeout the latest data is
        returned with result "stale" instead of pretending success.
        """
        from dataclasses import replace

        started = datetime.now(timezone.utc)
        cached = self._cached_janus_battery()
        baseline = cached.recorded_at if cached is not None else None
        if baseline is None:
            # Pre-v0.3.6 cache has no car timestamp; the fetch time is
            # an upper bound on the baseline, still safe to compare.
            last_raw = self.entry.data.get(CONF_LAST_JANUS_AT)
            if last_raw:
                try:
                    baseline = datetime.fromisoformat(str(last_raw))
                except ValueError:
                    baseline = None
        _LOGGER.info(
            "Manual refresh: waking car (battery baseline %s)", baseline
        )
        try:
            await self._async_wake_now()
        except Exception as err:  # Janus fetch below may still wake it
            _LOGGER.warning("Manual refresh wake failed: %s", err)

        loop = asyncio.get_running_loop()
        deadline = loop.time() + MANUAL_REFRESH_TIMEOUT_SECONDS
        latest = cached
        attempt = 0
        while True:
            attempt += 1
            try:
                battery = await self._client.async_get_janus_battery_status(self.vin)
            except Exception as err:
                _LOGGER.warning(
                    "Manual refresh Janus attempt %s failed: %s", attempt, err
                )
                battery = None
                if loop.time() >= deadline:
                    if latest is None or latest.level is None:
                        raise UpdateFailed(
                            f"Manual refresh Janus fetch failed: {err}"
                        ) from err
                    return replace(status, battery=latest), "stale"
            if battery is not None and battery.level is not None:
                latest = battery
                self._persist_janus_battery(battery)
                _LOGGER.info(
                    "Manual refresh attempt %s: battery %s%% recorded %s",
                    attempt,
                    battery.level,
                    battery.recorded_at,
                )
                if battery_is_fresh(battery.recorded_at, baseline, started):
                    return replace(status, battery=battery), "fresh"
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            await asyncio.sleep(min(MANUAL_REFRESH_POLL_SECONDS, remaining))
        if latest is None or latest.level is None:
            raise UpdateFailed("Manual refresh returned no battery data")
        _LOGGER.warning(
            "Manual refresh timed out after %ss; car timestamp did not "
            "advance past %s (latest %s)",
            MANUAL_REFRESH_TIMEOUT_SECONDS,
            baseline,
            latest.recorded_at,
        )
        return replace(status, battery=latest), "stale"

    async def _async_merge_janus_battery(self, status: Any) -> Any:
        """Fill battery from Janus, rate-limited to the wake interval.

        Scheduled polls only; the manual Refresh button goes through
        _async_manual_janus_refresh and bypasses this limit. The Janus
        charging-status request appears to wake the car, so it runs at
        most once per wake interval (default daily, 0 = never);
        between fetches the last result is persisted in the config
        entry and reused, including across HA restarts.
        """
        from dataclasses import replace

        cached = self._cached_janus_battery()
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
                self._persist_janus_battery(battery)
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
            await self._async_wake_now()
        except Exception as err:  # wake is best-effort; cached poll continues
            _LOGGER.debug("Battery refresh wake failed: %s", err)

    async def _async_wake_now(self) -> None:
        """Wake the car now and stamp it so the poller does not re-wake."""
        ok = await self._client.async_refresh_battery_status(self.vin)
        _LOGGER.debug("Battery refresh wake sent (success=%s)", ok)
        data = {
            **self.entry.data,
            CONF_LAST_WAKE_AT: datetime.now(timezone.utc).isoformat(),
        }
        self.hass.config_entries.async_update_entry(self.entry, data=data)
