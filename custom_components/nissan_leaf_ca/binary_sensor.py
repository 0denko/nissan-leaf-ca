"""Binary sensors for the Nissan Leaf Canada integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import LeafData, NissanLeafCoordinator
from .entity import NissanLeafEntity


@dataclass(frozen=True, kw_only=True)
class LeafBinaryDescription(BinarySensorEntityDescription):
    value_fn: Callable[[LeafData], bool | None]


def _battery(data: LeafData) -> Any:
    return data.status.battery


BINARY_SENSORS: tuple[LeafBinaryDescription, ...] = (
    LeafBinaryDescription(
        key="charging",
        name="Charging",
        device_class=BinarySensorDeviceClass.BATTERY_CHARGING,
        value_fn=lambda d: _battery(d).is_charging if _battery(d) else None,
    ),
    LeafBinaryDescription(
        key="plugged_in",
        name="Plugged in",
        device_class=BinarySensorDeviceClass.PLUG,
        value_fn=lambda d: _battery(d).is_plugged_in if _battery(d) else None,
    ),
    LeafBinaryDescription(
        # Contact-sensor view of plugged_in for Matter/Google Home bridges,
        # which cannot label a plug: on = Open = unplugged,
        # off = Closed = plugged in.
        key="charger_connection",
        name="Charger connection",
        device_class=BinarySensorDeviceClass.DOOR,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: (
            None
            if not _battery(d) or _battery(d).is_plugged_in is None
            else not _battery(d).is_plugged_in
        ),
    ),
    # Door/lock are diagnostic: Nissan does not serve them for
    # 2018-2025 LEAF (permanently Unknown there), so they stay off the
    # default dashboard; newer vehicles still get them on the device page.
    LeafBinaryDescription(
        # HA lock device class: on = unlocked, off = locked.
        key="unlocked",
        entity_category=EntityCategory.DIAGNOSTIC,
        name="Unlocked",
        device_class=BinarySensorDeviceClass.LOCK,
        value_fn=lambda d: (
            None
            if not d.status.doors or d.status.doors.is_locked is None
            else not d.status.doors.is_locked
        ),
    ),
    LeafBinaryDescription(
        key="door_open",
        entity_category=EntityCategory.DIAGNOSTIC,
        name="Door open",
        device_class=BinarySensorDeviceClass.DOOR,
        value_fn=lambda d: d.status.doors.any_open if d.status.doors else None,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: NissanLeafCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [LeafBinarySensor(coordinator, desc) for desc in BINARY_SENSORS]
        + [LeafRefreshingBinarySensor(coordinator)]
    )


class LeafBinarySensor(NissanLeafEntity, BinarySensorEntity):
    entity_description: LeafBinaryDescription

    def __init__(
        self, coordinator: NissanLeafCoordinator, description: LeafBinaryDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        if self.coordinator.data is None:
            return None
        return self.entity_description.value_fn(self.coordinator.data)


class LeafRefreshingBinarySensor(NissanLeafEntity, BinarySensorEntity):
    """On while a manual Refresh fetch is running."""

    _attr_name = "Refreshing"
    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: NissanLeafCoordinator) -> None:
        super().__init__(coordinator, "refreshing")

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.manual_refreshing
