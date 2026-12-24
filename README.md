# Nissan Leaf Canada for Home Assistant

Brand-new custom component for **MyNISSAN Canada** accounts (built 2026-12-23,
targeting HA Core 2024.4). Read-only: it polls cached Nissan cloud data and
no climate/lock/horn/charge commands. A rate-limited wake poller
(`refreshBatteryStatus`, the portal refresh) asks the car to report fresh
status **once per day by default**; set wake interval to 0 in options to disable.
The **Refresh button** on the device wakes the car on demand, bypassing
that limit, debounced to one attempt per 5 minutes.

Requires an active NissanConnect Services subscription on the vehicle;
without it Nissan stops serving remote data.

Battery data: newer vehicles (Ariya, 2026 LEAF) report it through the
CCS GraphQL API. 2018-2025 LEAF (ZE1) does not, so for those the
integration falls back to the NissanConnect EV "Janus" backend
(`icm.infinitiusa.com/NissanLeafJanus/rest`, the official LEAF app /
owners-portal backend, documented by the open-source LeafConnect app).
The Janus charging-status request appears to wake the car, so it runs
at most once per wake interval (default daily) and the last result is
cached in the config entry between fetches.

## Entities

Per vehicle (device = the car):

- `sensor.<car>_battery_level` (%)
- `sensor.<car>_range` (km)
- `sensor.<car>_remaining_charge_time` (min)
- `binary_sensor.<car>_charging`, `binary_sensor.<car>_plugged_in`
- Diagnostic (device page only, off the default dashboard):
  charge-completion estimate (only set while charging),
  `sensor.<car>_odometer` (km), `sensor.<car>_last_communication`,
  `sensor.<car>_active_warnings`, `binary_sensor.<car>_unlocked`,
  `binary_sensor.<car>_door_open` — odometer/door/lock are not served
  by Nissan for 2018-2025 LEAF and would otherwise sit at Unknown
- `binary_sensor.<car>_charger_connection` (diagnostic contact sensor for
  Matter/Google Home bridges: Closed = plugged in, Open = unplugged)
- `button.<car>_refresh` — wake the car now and fetch fresh battery
  status, bypassing the wake interval (even 0 = never). It polls
  until the car's own report timestamp advances past the pre-press
  reading (up to 5 minutes), so a cached Nissan record is not passed
  off as fresh. Presses are debounced to one attempt per 5 minutes.
  Waking uses the 12V battery, so do not automate it aggressively.
- `binary_sensor.<car>_refreshing` — on while a manual refresh runs,
  including while it waits for the car to report.
- `sensor.<car>_last_manual_refresh` — when the last manual refresh
  finished, with a `last_result` attribute: `fresh` (car timestamp
  advanced), `stale` (timed out on old data), `failed`, or `ok`
  (GraphQL vehicles, where no car timestamp is available).
- `device_tracker.<car>_location` — last-reported GPS from Nissan cloud
  (can lag after parking; needs a package that includes location).
  Keep location out of Google Home/Matterbridge.

Options (Settings → Devices & Services → Nissan Leaf Canada → Configure):
- Poll cached cloud data every 30 min by default (5 min – 24 h).
- Wake car for fresh status every 24 h by default (0 = never, max 168 h).
  Fresh data lands minutes after a wake and is picked up by the next poll.

## Install (HACS custom repository)

1. HACS → Integrations → ⋮ → Custom repositories →
   add this repo URL, category **Integration**.
2. Install "Nissan Leaf Canada", restart Home Assistant.
3. Settings → Devices & Services → Add Integration →
   **Nissan Leaf Canada**, sign in with MyNISSAN Canada email/password,
   pick the vehicle if you have more than one.

Manual install: copy `custom_components/nissan_leaf_ca/` into your HA
`config/custom_components/` and restart.

## Notes

- Self-contained client (no pip requirements), so it works on older HA
  (2024.4 / aiohttp 3.9). Protocol details follow the public
  [`pynissan`](https://pypi.org/project/pynissan/) package (MIT).
  Unofficial API: Nissan can change or block it at any time.
- Credentials/tokens are stored in the HA config entry (`.storage`),
  like other cloud integrations. Location history lands in the recorder;
  exclude `device_tracker.*_location` there if you don't want it kept.
- Not affiliated with Nissan.

## Known limitations (verified 2026-12-23)

On a 2019 LEAF (built 2019-11-08, NissanConnect EV + Services), the CCS
GraphQL vehicle is `ConnectedVehicle` (only `BaseConnectedVehicle` /
`BaseVehicle`): location works, but there are **no batteryStatus/doors/
climate fields** and mileage is null. Battery/range/charging/plugged-in
therefore come from the Janus fallback above (verified live: 58%,
186 km, unplugged, matching the owners portal). Doors/lock and odometer
remain Unknown on this generation. Legacy Carwings host
`gdcportalgw.its-mo.com` no longer resolves; RTS telematics returns
door/engine state `UNKNOWN` and an odometer whose unit disagrees with
the portal, so it is not surfaced.
