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

# Cached cloud data poll. 30 min keeps the charge state reasonably
# fresh without hammering Nissan; waking is rate-limited separately.
DEFAULT_SCAN_INTERVAL = timedelta(minutes=30)
MIN_SCAN_INTERVAL_MINUTES = 5
MAX_SCAN_INTERVAL_MINUTES = 24 * 60

# Wake poller: ask the car to report fresh status at most this often.
# Default once per day (protects the 12V battery); 0 disables waking.
DEFAULT_WAKE_INTERVAL_HOURS = 24
MIN_WAKE_INTERVAL_HOURS = 0
MAX_WAKE_INTERVAL_HOURS = 24 * 7

# Manual Refresh button: bypasses the wake interval above (even 0 =
# never), but presses are debounced to at most one wake per this many
# minutes so repeated taps cannot drain the 12V battery.
MANUAL_REFRESH_DEBOUNCE_MINUTES = 5
# GraphQL vehicles: seconds to wait after a manual wake before
# re-polling cached status once for the fresh reading.
MANUAL_WAKE_SETTLE_SECONDS = 20
# Manual refresh (Janus vehicles): after triggering the wake, poll
# Janus until the car-report timestamp advances past the pre-press
# baseline, up to this long. Refreshing stays on the whole time;
# on timeout the result is reported as stale, not ok.
MANUAL_REFRESH_TIMEOUT_SECONDS = 300
MANUAL_REFRESH_POLL_SECONDS = 20

PLATFORMS = ["sensor", "binary_sensor", "device_tracker", "button"]
