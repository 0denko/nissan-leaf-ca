"""Button platform for the Nissan Leaf Canada integration."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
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
    """Set up the manual refresh button for one vehicle."""
    coordinator: NissanLeafCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([NissanLeafRefreshButton(coordinator)])


class NissanLeafRefreshButton(NissanLeafEntity, ButtonEntity):
    """Wake the car now and fetch fresh battery status.

    Bypasses the daily wake rate limit (including a wake interval of
    0 = never); the coordinator debounces presses to one per
    MANUAL_REFRESH_DEBOUNCE_MINUTES so the 12V battery is not hammered.
    """

    _attr_name = "Refresh"
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: NissanLeafCoordinator) -> None:
        super().__init__(coordinator, "refresh")

    @property
    def available(self) -> bool:
        # Always pressable: refreshing is exactly what you want when the
        # other entities are unavailable or stale.
        return True

    async def async_press(self) -> None:
        """Start a fresh wake/Janus fetch in the background.

        Returns immediately so the press registers; watch the
        Refreshing binary sensor / Last manual refresh timestamp.
        """
        self.coordinator.start_manual_refresh()
