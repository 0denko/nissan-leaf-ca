"""Nissan Leaf Canada integration.

Brand-new custom component (2026-12-23) for MyNISSAN Canada accounts,
built for HA Core 2024.4: read-only charge/location entities from
Nissan cloud data. Waking is rate-limited (daily default) with a
manual Refresh button; no climate/lock/charge commands.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN, PLATFORMS
from .coordinator import NissanLeafCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Nissan Leaf Canada from a config entry."""
    coordinator = NissanLeafCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    # Reload only when options change. The coordinator also writes entry
    # data (refreshed tokens, persisted Janus battery, wake timestamps);
    # reloading on those writes made every entity flash unavailable
    # roughly hourly, and stick unavailable if Nissan was unreachable
    # during the reload's first refresh.
    options = dict(entry.options)

    async def _async_options_listener(
        hass: HomeAssistant, updated_entry: ConfigEntry
    ) -> None:
        nonlocal options
        if dict(updated_entry.options) == options:
            return
        options = dict(updated_entry.options)
        await hass.config_entries.async_reload(updated_entry.entry_id)

    entry.async_on_unload(entry.add_update_listener(_async_options_listener))
    entry.async_on_unload(coordinator.async_cancel_manual_refresh)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok
