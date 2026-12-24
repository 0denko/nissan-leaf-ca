"""Minimal read-only MyNISSAN Canada client.

Written for this integration because the community ``pynissan`` package
requires aiohttp>=3.12 while HA 2024.4 pins aiohttp 3.9.5. Protocol
details (endpoints, OAuth scope, GraphQL operations) follow the public
pynissan package (MIT, (c) Vadim Belov). Cached-data queries plus the rate-limited
refreshBatteryStatus wake (portal refresh) are implemented; no
climate/lock/horn/charge commands exist in this file.

2018-2025 LEAF (ZE1) battery data is not in the CCS GraphQL schema
(the vehicle is ``ConnectedVehicle`` with no batteryStatus field); it
comes from the NissanConnect EV "Janus" backend the official LEAF app
and owners portal use (``icm.infinitiusa.com/NissanLeafJanus/rest``,
documented by the open-source LeafConnect app, MIT). The Janus
charging-status request appears to wake the car, so callers must
rate-limit it like the wake poller (default once per day).
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from aiohttp import ClientError, ClientSession, ClientTimeout, CookieJar

_TOKEN_URL = "https://services.nissanusa.com/token"
_GRAPHQL_URL = "https://api-ccs.na.nissancloud.com/iotmw-hades-ccs/graphql"
_ACCOUNT_NAMESPACE = "NISNCIVCS"  # Canada
_CLIENT_ID = "v9no_nW7GqHYsfAKkki6_N5AFVIa"
_CLIENT_SECRET = "Ynn56ncVx0yVffnDHIIMTWVYiuAa"  # mobile-app credential, as in pynissan
_APP_PACKAGE = "ca.nissan.nissanconnectservices"
_APP_VERSION = "9.9.91"
_USER_AGENT = "okhttp/5.2.1"
# Janus (NissanConnect EV) backend for 2018-2025 LEAF battery data.
# API-Key is a public constant baked into the official Android client,
# documented in LeafConnect's docs/API.md; it identifies the client,
# it does not authenticate a user.
_JANUS_BASE_URL = "https://icm.infinitiusa.com/NissanLeafJanus/rest"
_JANUS_API_KEY = "RbypnRCTrt6LVkm78s/67Xl5yPVXhFnZStRjyUvT03PsKi540xhfl+Xxn/aGZsaq"


class NissanError(Exception):
    """Base error."""


class AuthenticationError(NissanError):
    """Sign-in or token refresh failed."""


class NissanApiError(NissanError):
    """Nissan API returned an error or malformed data."""


@dataclass(frozen=True)
class Tokens:
    access_token: str
    refresh_token: str
    id_token: str | None


@dataclass(frozen=True)
class Vehicle:
    vin: str
    year: str | None
    model: str | None
    nickname: str | None


@dataclass(frozen=True)
class BatteryStatus:
    level: int | None
    is_plugged_in: bool | None
    is_charging: bool | None
    remaining_charge_time: int | None  # minutes
    range_value: float | None
    range_unit: str | None
    # When the car reported this reading (Janus lastUpdatedDateAndTime).
    recorded_at: datetime | None = None

    def estimate_charge_completion(self, observed_at: datetime) -> datetime | None:
        if not self.is_charging or self.remaining_charge_time is None:
            return None
        if self.remaining_charge_time < 0:
            return None
        return observed_at + timedelta(minutes=self.remaining_charge_time)


@dataclass(frozen=True)
class DoorsStatus:
    is_locked: bool | None
    any_open: bool | None


@dataclass(frozen=True)
class VehicleStatus:
    battery: BatteryStatus | None
    doors: DoorsStatus | None
    odometer_value: float | None
    odometer_unit: str | None
    odometer_recorded_at: datetime | None
    warning_messages: tuple[str, ...]

    @property
    def warning_count(self) -> int:
        return len(self.warning_messages)


@dataclass(frozen=True)
class VehicleLocation:
    latitude: float | None
    longitude: float | None
    last_updated_at: datetime | None


_VEHICLES_QUERY = (
    "query VehiclesStaticData { vehicles { vin year model nickname } }"
)
_STATUS_QUERY = """query VehicleDynamicData($vin: String!, $unit: DistanceUnit) {
  vehicle(vin: $vin) {
    __typename
    ... on BaseElectricVehicle {
      batteryStatus {
        level isPluggedIn isCharging remainingChargeTime
        remainingMileage(unit: $unit) { unit value }
      }
    }
    ... on BaseAVKVehicle {
      doorsStatus {
        doorFrontLeft { ajar } doorFrontRight { ajar }
        doorRearLeft { ajar } doorRearRight { ajar }
        engineHood { ajar } hatch { ajar }
        overallLock { lock }
      }
      mils { active detailedMessage }
    }
    ... on BaseConnectedVehicle {
      mileage { total recordedTime unit }
      location { latitude longitude lastUpdatedAt }
    }
  }
}"""
_LOCATION_QUERY = """query VehicleLocation($vin: String!) {
  vehicle(vin: $vin) {
    ... on BaseConnectedVehicle {
      location { latitude longitude lastUpdatedAt }
    }
  }
}"""


class NissanCanadaClient:
    """Read-only cached-data client for one MyNISSAN Canada account."""

    def __init__(
        self,
        session: ClientSession,
        *,
        tokens: Tokens | None = None,
        token_listener: Callable[[Tokens], Awaitable[None] | None] | None = None,
        email: str | None = None,
        password: str | None = None,
    ) -> None:
        self._session = session
        self._tokens = tokens
        self._token_listener = token_listener
        self._device_id = str(uuid4())
        # Only used for the Janus battery endpoint, which authenticates
        # with userid/password instead of the CCS OAuth tokens.
        self._email = email
        self._password = password

    async def async_authenticate(self, email: str, password: str) -> Tokens:
        return await self._async_request_tokens(
            {
                "username": f"{_ACCOUNT_NAMESPACE}/{email.strip().lower()}",
                "password": password,
                "scope": f"openid device_{self._device_id}+internal_login",
                "grant_type": "password",
            }
        )

    async def async_get_vehicles(self) -> list[Vehicle]:
        data = await self._async_graphql("VehiclesStaticData", _VEHICLES_QUERY, {})
        vehicles = data.get("vehicles")
        if not isinstance(vehicles, list):
            raise NissanApiError("Vehicle list missing in Nissan response")
        result = []
        for item in vehicles:
            if isinstance(item, Mapping) and item.get("vin"):
                result.append(
                    Vehicle(
                        vin=str(item["vin"]),
                        year=_as_str(item.get("year")),
                        model=_as_str(item.get("model")),
                        nickname=_as_str(item.get("nickname")),
                    )
                )
        return result

    async def async_get_vehicle_status(self, vin: str) -> VehicleStatus:
        data = await self._async_graphql(
            "VehicleDynamicData", _STATUS_QUERY, {"vin": vin, "unit": "KILOMETER"}
        )
        vehicle = data.get("vehicle")
        if not isinstance(vehicle, Mapping):
            raise NissanApiError("Vehicle status missing in Nissan response")
        return _parse_status(vehicle)

    async def async_get_vehicle_location(self, vin: str) -> VehicleLocation:
        data = await self._async_graphql(
            "VehicleLocation", _LOCATION_QUERY, {"vin": vin}
        )
        vehicle = data.get("vehicle")
        location = vehicle.get("location") if isinstance(vehicle, Mapping) else None
        if not isinstance(location, Mapping):
            return VehicleLocation(None, None, None)
        return VehicleLocation(
            latitude=_as_float(location.get("latitude")),
            longitude=_as_float(location.get("longitude")),
            last_updated_at=_as_datetime(location.get("lastUpdatedAt")),
        )

    async def async_refresh_battery_status(self, vin: str) -> bool:
        """Ask the car to report fresh battery status (wakes telematics).

        This is the portal/app refresh: it wakes the car, so callers must
        rate-limit it (integration default: once per day). Returns the
        server-reported success flag; fresh data arrives minutes later
        and is picked up by a subsequent cached-data poll.
        """
        data = await self._async_graphql(
            "RefreshBatteryStatus",
            "mutation RefreshBatteryStatus($vin: String!) { "
            "refreshBatteryStatus(vin: $vin) { __typename success } }",
            {"vin": vin},
        )
        result = data.get("refreshBatteryStatus")
        return bool(result.get("success")) if isinstance(result, Mapping) else False

    async def async_get_janus_battery_status(self, vin: str) -> BatteryStatus | None:
        """Battery status from the Janus backend (2018-2025 LEAF).

        Logs in with the account email/password, then reads
        ``/battery/vehicles/{vin}/getChargingStatusRequest``. That
        request is slow (tens of seconds) and appears to wake the car,
        so callers must rate-limit it (integration default: daily).
        Returns None when Janus has no battery records for the vehicle.
        """
        if not self._email or not self._password:
            raise AuthenticationError("Janus battery needs account credentials")
        headers = {
            "Content-Type": "application/json",
            "APP-Check": "Android CA",
            "API-Key": _JANUS_API_KEY,
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
        }
        # Own session: Janus sets sticky-routing cookies that must be
        # kept between login and the battery request, and they should
        # not pollute HA's shared session.
        async with ClientSession(cookie_jar=CookieJar()) as session:
            try:
                async with session.post(
                    f"{_JANUS_BASE_URL}/auth/authenticationForAAS",
                    json={
                        "authenticate": {
                            "userid": self._email,
                            "password": self._password,
                            "brand-s": "N",
                            "language-s": "EN",
                            "country": "CA",
                        }
                    },
                    headers=headers,
                    timeout=ClientTimeout(total=60),
                ) as response:
                    login = await response.json(content_type=None)
                    if response.status in (401, 403):
                        raise AuthenticationError("Janus sign-in failed")
                    if not 200 <= response.status < 300 or not isinstance(
                        login, Mapping
                    ):
                        raise NissanApiError(
                            f"Janus sign-in failed (HTTP {response.status})"
                        )
                token = login.get("authToken")
                if not isinstance(token, str) or not token:
                    raise AuthenticationError("Janus sign-in returned no token")
                async with session.get(
                    f"{_JANUS_BASE_URL}/battery/vehicles/{vin}"
                    "/getChargingStatusRequest",
                    headers={**headers, "Authorization": token},
                    timeout=ClientTimeout(total=150),
                ) as response:
                    payload = await response.json(content_type=None)
                    if response.status in (401, 403):
                        raise AuthenticationError("Janus battery request rejected")
                    if not 200 <= response.status < 300 or not isinstance(
                        payload, Mapping
                    ):
                        raise NissanApiError(
                            f"Janus battery request failed (HTTP {response.status})"
                        )
            except (TimeoutError, ClientError) as err:
                raise NissanApiError("Unable to reach the Janus service") from err
            except (TypeError, ValueError) as err:
                raise NissanApiError("Janus returned non-JSON") from err
        return _parse_janus_battery(payload)

    # -- transport -----------------------------------------------------

    async def _async_request_tokens(self, form: Mapping[str, str]) -> Tokens:
        basic = base64.b64encode(f"{_CLIENT_ID}:{_CLIENT_SECRET}".encode()).decode()
        status, payload = await self._async_post(
            _TOKEN_URL, data=form, headers={"Authorization": f"Basic {basic}"}
        )
        if not 200 <= status < 300:
            raise AuthenticationError(
                _error_message(payload, "MyNISSAN authentication failed")
            )
        access = payload.get("access_token")
        refresh = payload.get("refresh_token")
        if not isinstance(access, str) or not isinstance(refresh, str):
            raise NissanApiError("Token response missing reusable tokens")
        id_token = payload.get("id_token")
        self._tokens = Tokens(
            access_token=access,
            refresh_token=refresh,
            id_token=id_token if isinstance(id_token, str) else None,
        )
        if self._token_listener is not None:
            result = self._token_listener(self._tokens)
            if result is not None:
                await result
        return self._tokens

    async def _async_refresh(self) -> Tokens:
        if self._tokens is None:
            raise AuthenticationError("Not authenticated")
        return await self._async_request_tokens(
            {"refresh_token": self._tokens.refresh_token, "grant_type": "refresh_token"}
        )

    async def _async_graphql(
        self, operation: str, query: str, variables: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        if self._tokens is None:
            raise AuthenticationError("Not authenticated")
        if _jwt_expired(self._tokens.access_token):
            await self._async_refresh()
        status, payload = await self._async_graphql_once(operation, query, variables)
        if status in (401, 403):
            await self._async_refresh()
            status, payload = await self._async_graphql_once(operation, query, variables)
        if not 200 <= status < 300:
            raise NissanApiError(_error_message(payload, "Nissan API request failed"))
        data = payload.get("data")
        errors = payload.get("errors")
        if isinstance(errors, list) and errors and not (
            isinstance(data, Mapping) and any(v is not None for v in data.values())
        ):
            messages = [
                str(e.get("message", "Unknown GraphQL error"))
                for e in errors
                if isinstance(e, Mapping)
            ]
            raise NissanApiError("; ".join(messages) or "Unknown GraphQL error")
        if not isinstance(data, Mapping):
            raise NissanApiError("GraphQL response missing data")
        return data

    async def _async_graphql_once(
        self, operation: str, query: str, variables: Mapping[str, Any]
    ) -> tuple[int, Mapping[str, Any]]:
        assert self._tokens is not None
        headers = {
            "Authorization": f"Bearer {self._tokens.access_token}",
            "Brand": "Nissan",
            "Country": "CA",
            "Accept-Language": "en-CA",
            "x-correlation-id": str(uuid4()),
            "apollographql-client-name": f"{_APP_PACKAGE}:android",
            "apollographql-client-version": _APP_VERSION,
        }
        if self._tokens.id_token:
            headers["id-token"] = self._tokens.id_token
        return await self._async_post(
            _GRAPHQL_URL,
            json={"operationName": operation, "query": query, "variables": dict(variables)},
            headers=headers,
        )

    async def _async_post(
        self,
        url: str,
        *,
        data: Mapping[str, str] | None = None,
        json: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> tuple[int, Mapping[str, Any]]:
        body = json
        request_headers = {"User-Agent": _USER_AGENT, **(headers or {})}
        try:
            async with self._session.post(
                url,
                data=data,
                json=body,
                headers=request_headers,
                timeout=ClientTimeout(total=30),
            ) as response:
                status = response.status
                try:
                    payload = await response.json(content_type=None)
                except (TypeError, ValueError) as err:
                    raise NissanApiError(
                        f"Nissan returned non-JSON (HTTP {status})"
                    ) from err
        except (TimeoutError, ClientError) as err:
            raise NissanApiError("Unable to reach the Nissan service") from err
        if not isinstance(payload, Mapping):
            raise NissanApiError("Nissan returned a non-object JSON response")
        return status, payload


def _parse_janus_battery(payload: Mapping[str, Any]) -> BatteryStatus | None:
    """Parse a Janus getChargingStatusRequest response.

    Shape (verified live 2026-12-23 on a 2019 LEAF, Canada):
    batteryRecords.{pluginState, cruisingRangeAcOn/Off (km),
    timeRequired{,200,200_6kW}.{hour,minutes}RequiredToFull,
    batteryStatus.{batteryChargingStatus, batteryRemainingAmount,
    soc.value}}.
    """
    records = payload.get("batteryRecords")
    if not isinstance(records, Mapping):
        return None
    raw = records.get("batteryStatus")
    raw = raw if isinstance(raw, Mapping) else {}
    soc = raw.get("soc")
    soc = soc if isinstance(soc, Mapping) else {}
    level = _as_int(soc.get("value"))
    if level is None:
        level = _as_int(raw.get("batteryRemainingAmount"))

    plugin = str(records.get("pluginState") or "").upper()
    is_plugged_in = None if not plugin else plugin != "NOT_CONNECTED"
    charging_state = str(raw.get("batteryChargingStatus") or "").upper()
    is_charging = (
        None
        if not charging_state
        else "CHARGING" in charging_state and "NOT_CHARGING" not in charging_state
    )

    remaining = None
    # L2 (200V) estimate; trickle/6kW variants are in the payload too.
    time_required = records.get("timeRequired200")
    if isinstance(time_required, Mapping):
        hours = _as_int(time_required.get("hourRequiredToFull"))
        minutes = _as_int(time_required.get("minutesRequiredToFull"))
        if hours is not None or minutes is not None:
            remaining = (hours or 0) * 60 + (minutes or 0)

    return BatteryStatus(
        level=level,
        is_plugged_in=is_plugged_in,
        is_charging=is_charging,
        remaining_charge_time=remaining,
        range_value=_as_float(records.get("cruisingRangeAcOff")),
        range_unit="km",
        recorded_at=_as_datetime(
            records.get("lastUpdatedDateAndTime")
            or raw.get("lastUpdatedDateAndTime")
        ),
    )


def battery_to_dict(battery: BatteryStatus) -> dict[str, Any]:
    """Serialize a BatteryStatus for persisting in the config entry."""
    return {
        "level": battery.level,
        "is_plugged_in": battery.is_plugged_in,
        "is_charging": battery.is_charging,
        "remaining_charge_time": battery.remaining_charge_time,
        "range_value": battery.range_value,
        "range_unit": battery.range_unit,
        "recorded_at": (
            battery.recorded_at.isoformat() if battery.recorded_at else None
        ),
    }


def battery_from_dict(data: Mapping[str, Any]) -> BatteryStatus:
    return BatteryStatus(
        level=_as_int(data.get("level")),
        is_plugged_in=_as_bool(data.get("is_plugged_in")),
        is_charging=_as_bool(data.get("is_charging")),
        remaining_charge_time=_as_int(data.get("remaining_charge_time")),
        range_value=_as_float(data.get("range_value")),
        range_unit=_as_str(data.get("range_unit")),
        recorded_at=_as_datetime(data.get("recorded_at")),
    )


def _parse_status(vehicle: Mapping[str, Any]) -> VehicleStatus:
    battery = None
    raw_battery = vehicle.get("batteryStatus")
    if isinstance(raw_battery, Mapping):
        remaining = raw_battery.get("remainingMileage")
        remaining = remaining if isinstance(remaining, Mapping) else {}
        battery = BatteryStatus(
            level=_as_int(raw_battery.get("level")),
            is_plugged_in=_as_bool(raw_battery.get("isPluggedIn")),
            is_charging=_as_bool(raw_battery.get("isCharging")),
            remaining_charge_time=_as_int(raw_battery.get("remainingChargeTime")),
            range_value=_as_float(remaining.get("value")),
            range_unit=_as_str(remaining.get("unit")),
        )

    doors = None
    raw_doors = vehicle.get("doorsStatus")
    if isinstance(raw_doors, Mapping):
        ajar_states = []
        for key in (
            "doorFrontLeft", "doorFrontRight", "doorRearLeft",
            "doorRearRight", "engineHood", "hatch",
        ):
            part = raw_doors.get(key)
            ajar_states.append(
                _ajar_is_open(part.get("ajar")) if isinstance(part, Mapping) else None
            )
        any_open: bool | None
        if any(state is True for state in ajar_states):
            any_open = True
        elif all(state is None for state in ajar_states):
            any_open = None
        else:
            any_open = False
        overall = raw_doors.get("overallLock")
        lock_value = overall.get("lock") if isinstance(overall, Mapping) else None
        doors = DoorsStatus(is_locked=_lock_is_locked(lock_value), any_open=any_open)

    mileage = vehicle.get("mileage")
    mileage = mileage if isinstance(mileage, Mapping) else {}

    warnings: list[str] = []
    mils = vehicle.get("mils")
    if isinstance(mils, list):
        for item in mils:
            if isinstance(item, Mapping) and item.get("active") is True:
                message = item.get("detailedMessage")
                warnings.append(str(message) if message else "Active warning")

    return VehicleStatus(
        battery=battery,
        doors=doors,
        odometer_value=_as_float(mileage.get("total")),
        odometer_unit=_as_str(mileage.get("unit")),
        odometer_recorded_at=_as_datetime(mileage.get("recordedTime")),
        warning_messages=tuple(warnings),
    )


def _ajar_is_open(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"open", "ajar", "true", "on"}:
            return True
        if lowered in {"closed", "close", "false", "off"}:
            return False
    return None


def _lock_is_locked(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"locked", "lock", "true"}:
            return True
        if lowered in {"unlocked", "unlock", "false"}:
            return False
    return None


def _as_str(value: Any) -> str | None:
    return str(value) if value is not None and str(value) != "" else None


def _as_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _as_bool(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _as_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _error_message(payload: Mapping[str, Any], fallback: str) -> str:
    for key in ("error_description", "message", "error"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
    return fallback


def _jwt_expired(token: str, leeway: int = 30) -> bool:
    try:
        encoded = token.split(".")[1]
        encoded += "=" * (-len(encoded) % 4)
        payload = json.loads(base64.urlsafe_b64decode(encoded))
        exp = payload.get("exp")
    except (IndexError, ValueError, TypeError, json.JSONDecodeError):
        return False
    return isinstance(exp, (int, float)) and exp <= time.time() + leeway
