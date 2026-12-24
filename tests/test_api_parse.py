"""Parser tests for api.py (aiohttp only, no Home Assistant)."""

import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).parent.parent / "custom_components" / "nissan_leaf_ca")
)

from api import _parse_status  # noqa: E402


def test_parse_status():
    status = _parse_status(
        {
            "batteryStatus": {
                "level": 59,
                "isPluggedIn": False,
                "isCharging": False,
                "remainingChargeTime": None,
                "remainingMileage": {"value": 182, "unit": "km"},
            },
            "mileage": {
                "total": 33123,
                "unit": "km",
                "recordedTime": "2026-12-22T20:58:00Z",
            },
            "doorsStatus": {
                "doorFrontLeft": {"ajar": "closed"},
                "doorFrontRight": {"ajar": "closed"},
                "doorRearLeft": {"ajar": "closed"},
                "doorRearRight": {"ajar": "closed"},
                "engineHood": {"ajar": "closed"},
                "hatch": {"ajar": "closed"},
                "overallLock": {"lock": "locked"},
            },
            "mils": [{"active": False, "detailedMessage": None}],
        }
    )
    assert status.battery.level == 59
    assert status.battery.range_value == 182.0
    assert status.odometer_value == 33123.0
    assert status.doors.is_locked is True
    assert status.doors.any_open is False
    assert status.warning_count == 0


def test_parse_status_empty():
    status = _parse_status({})
    assert status.battery is None
    assert status.doors is None
    assert status.odometer_value is None


def test_parse_janus_battery():
    from api import _parse_janus_battery

    battery = _parse_janus_battery(
        {
            "batteryRecords": {
                "operationResult": "OK",
                "lastUpdatedDateAndTime": "2026-12-23T17:20:14Z",
                "pluginState": "NOT_CONNECTED",
                "cruisingRangeAcOn": 169.0,
                "cruisingRangeAcOff": 186.0,
                "timeRequired": {"hourRequiredToFull": 24, "minutesRequiredToFull": 0},
                "timeRequired200": {"hourRequiredToFull": 8, "minutesRequiredToFull": 30},
                "batteryStatus": {
                    "batteryChargingStatus": "OTHER",
                    "batteryCapacity": 100,
                    "batteryRemainingAmount": 58,
                    "soc": {"value": 58},
                },
            }
        }
    )
    assert battery.level == 58
    assert battery.is_plugged_in is False
    assert battery.is_charging is False
    assert battery.range_value == 186.0
    assert battery.range_unit == "km"
    assert battery.remaining_charge_time == 510
    assert battery.recorded_at.isoformat() == "2026-12-23T17:20:14+00:00"
    from api import battery_from_dict, battery_to_dict

    assert battery_from_dict(battery_to_dict(battery)).recorded_at == battery.recorded_at
    assert _parse_janus_battery({}) is None
