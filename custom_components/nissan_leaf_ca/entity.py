"""Base entity for the Nissan Leaf Canada integration."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import NissanLeafCoordinator


class NissanLeafEntity(CoordinatorEntity[NissanLeafCoordinator]):
    """Base entity tied to one vehicle."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: NissanLeafCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.vin}_{key}"
        vehicle = coordinator.data.vehicle if coordinator.data else None
        name = None
        model = "Leaf"
        if vehicle is not None:
            name = vehicle.nickname
            model = f"{vehicle.year or ''} {vehicle.model or 'Leaf'}".strip()
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.vin)},
            name=name or model,
            manufacturer="Nissan",
            model=model,
        )
