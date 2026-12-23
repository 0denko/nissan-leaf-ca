"""Device tracker for the Nissan Leaf Canada integration.

Last-reported location from Nissan cloud. It can lag after parking;
that is Nissan-side. Keep this entity out of Matterbridge/Google Home.
"""

from __future__ import annotations

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import NissanLeafCoordinator
from .entity import NissanLeafEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: NissanLeafCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([LeafTracker(coordinator)])


class LeafTracker(NissanLeafEntity, TrackerEntity):
    """GPS tracker for the Leaf."""

    _attr_name = "Location"
    _attr_icon = "mdi:car-electric"

    def __init__(self, coordinator: NissanLeafCoordinator) -> None:
        super().__init__(coordinator, "location")

    @property
    def source_type(self) -> SourceType:
        return SourceType.GPS

    @property
    def latitude(self) -> float | None:
        location = self.coordinator.data.location if self.coordinator.data else None
        return location.latitude if location else None

    @property
    def longitude(self) -> float | None:
        location = self.coordinator.data.location if self.coordinator.data else None
        return location.longitude if location else None

    @property
    def extra_state_attributes(self) -> dict[str, str] | None:
        location = self.coordinator.data.location if self.coordinator.data else None
        if location and location.last_updated_at:
            return {"last_reported": location.last_updated_at.isoformat()}
        return None
