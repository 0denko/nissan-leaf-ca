"""Pure helpers for the Nissan Leaf Canada integration (unit-testable)."""

from __future__ import annotations

from datetime import datetime, timedelta

MILES_TO_KM = 1.609344


def manual_refresh_allowed(
    last: datetime | None, now: datetime, debounce: timedelta
) -> bool:
    """Return True if a manual refresh may run now (debounce elapsed)."""
    return last is None or now - last >= debounce


def battery_is_fresh(
    recorded_at: datetime | None,
    baseline: datetime | None,
    started_at: datetime,
) -> bool:
    """Return True if a battery reading is newer than the baseline.

    ``baseline`` is the car-report timestamp known before the wake.
    Without one, a reading counts as fresh only if the car reported
    around/after the press (small slack for clock/report lag).
    """
    if recorded_at is None:
        return False
    if baseline is not None:
        return recorded_at > baseline
    return recorded_at >= started_at - timedelta(minutes=3)


def to_km(value: float | int | None, unit: str | None) -> float | None:
    """Convert a Nissan distance reading to kilometres.

    Nissan reports a unit string alongside the value ("km", "mi", ...).
    Unknown/missing units are assumed to already be kilometres, which is
    what Canadian accounts report.
    """
    if value is None:
        return None
    if unit and unit.strip().lower() in {"mi", "mile", "miles", "mph"}:
        return round(value * MILES_TO_KM, 1)
    return float(value)


def any_door_open(doors: object | None) -> bool | None:
    """Return True if any reported opening is open, None if unknown."""
    if doors is None:
        return None
    states: list[bool | None] = []
    for attr in ("front_left", "front_right", "rear_left", "rear_right"):
        door = getattr(doors, attr, None)
        states.append(getattr(door, "is_open", None) if door is not None else None)
    for attr in ("is_trunk_open", "is_hood_open"):
        states.append(getattr(doors, attr, None))
    if any(state is True for state in states):
        return True
    if all(state is None for state in states):
        return None
    return False
