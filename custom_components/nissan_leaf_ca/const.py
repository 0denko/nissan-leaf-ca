"""Constants for the Nissan Leaf Canada integration."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "nissan_leaf_ca"

CONF_VIN = "vin"
CONF_TOKENS = "tokens"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_WAKE_INTERVAL_HOURS = "wake_interval_hours"
CONF_LAST_WAKE_AT = "last_wake_at"
CONF_LAST_JANUS_AT = "last_janus_at"
CONF_JANUS_BATTERY = "janus_battery"

# Cached cloud data only; this integration never wakes the vehicle.
# 30 min keeps the charge state reasonably fresh without hammering Nissan.
DEFAULT_SCAN_INTERVAL = timedelta(minutes=30)
MIN_SCAN_INTERVAL_MINUTES = 5
MAX_SCAN_INTERVAL_MINUTES = 24 * 60

# Wake poller: ask the car to report fresh status at most this often.
# Default once per day (protects the 12V battery); 0 disables waking.
DEFAULT_WAKE_INTERVAL_HOURS = 24
MIN_WAKE_INTERVAL_HOURS = 0
MAX_WAKE_INTERVAL_HOURS = 24 * 7

PLATFORMS = ["sensor", "binary_sensor", "device_tracker"]
