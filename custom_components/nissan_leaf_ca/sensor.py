"""Sensors for the Nissan Leaf Canada integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfLength, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import LeafData, NissanLeafCoordinator
from .entity import NissanLeafEntity
from .util import to_km


@dataclass(frozen=True, kw_only=True)
class LeafSensorDescription(SensorEntityDescription):
    """Sensor description with a value extractor."""

    value_fn: Callable[[LeafData], Any]


def _battery(data: LeafData) -> Any:
    return data.status.battery


SENSORS: tuple[LeafSensorDescription, ...] = (
    # Primary entities first. Diagnostic ones below (charge completion is
    # only set while charging; odometer/warnings are not served for
    # 2018-2025 LEAF) stay off the default dashboard but remain on the
    # device page and usable in automations.
    LeafSensorDescription(
        key="battery_level",
        name="Battery level",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: _battery(d).level if _battery(d) else None,
    ),
    LeafSensorDescription(
        key="range",
        name="Range",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: (
            to_km(_battery(d).range_value, _battery(d).range_unit)
            if _battery(d)
            else None
        ),
    ),
    LeafSensorDescription(
        key="remaining_charge_time",
        name="Remaining charge time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        value_fn=lambda d: _battery(d).remaining_charge_time if _battery(d) else None,
    ),
    LeafSensorDescription(
        key="charge_completion",
        entity_category=EntityCategory.DIAGNOSTIC,
        name="Charge completion estimate",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d: (
            _battery(d).estimate_charge_completion(datetime.now(timezone.utc))
            if _battery(d)
            else None
        ),
    ),
    LeafSensorDescription(
        key="odometer",
        entity_category=EntityCategory.DIAGNOSTIC,
        name="Odometer",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda d: to_km(d.status.odometer_value, d.status.odometer_unit),
    ),
    LeafSensorDescription(
        key="last_communication",
        entity_category=EntityCategory.DIAGNOSTIC,
        name="Last communication",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d: max(
            (
                t
                for t in (
                    d.location.last_updated_at if d.location else None,
                    _battery(d).recorded_at if _battery(d) else None,
                    d.status.odometer_recorded_at,
                )
                if t is not None
            ),
            default=None,
        ),
    ),
    LeafSensorDescription(
        key="active_warnings",
        entity_category=EntityCategory.DIAGNOSTIC,
        name="Active warnings",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.status.warning_count,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: NissanLeafCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [LeafSensor(coordinator, desc) for desc in SENSORS]
        + [LeafLastManualRefreshSensor(coordinator)]
    )


class LeafSensor(NissanLeafEntity, SensorEntity):
    """One Leaf sensor."""

    entity_description: LeafSensorDescription

    def __init__(
        self, coordinator: NissanLeafCoordinator, description: LeafSensorDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        if self.coordinator.data is None:
            return None
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.key == "active_warnings" and self.coordinator.data:
            messages = self.coordinator.data.status.warning_messages
            return {"messages": list(messages)} if messages else None
        return None


class LeafLastManualRefreshSensor(NissanLeafEntity, SensorEntity):
    """When the Refresh button last finished, and whether it worked."""

    _attr_name = "Last manual refresh"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: NissanLeafCoordinator) -> None:
        super().__init__(coordinator, "last_manual_refresh")

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> datetime | None:
        return self.coordinator.last_manual_refresh_completed_at

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "refreshing": self.coordinator.manual_refreshing,
            # fresh = car timestamp advanced, stale = timed out on
            # old data, failed = fetch error, ok = GraphQL vehicle.
            "last_result": self.coordinator.last_manual_refresh_result,
        }
