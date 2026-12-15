# Archived: ESP32 + Home Assistant design

This was the original plan: ESP32 Bluetooth proxies feeding the INKBIRD
integration in Home Assistant OS on the NAS. It has been replaced by the
standalone Raspberry Pi gateway in the repository root and is kept here only
for reference. It is not maintained.

Known problems found during the December 2026 review, not fixed here:

1. `homeassistant/grill-link.yaml`: `binary_sensor.grill_link` and
   `sensor.grill_silence` use `last_updated`, which only changes when the value
   changes. A steady probe temperature makes the link look dead and fires a
   false "lost contact" alert after 5 minutes. They also only watch probe 1.
   `last_reported` (Home Assistant 2024.3+) is the attribute that tracks
   every update.
2. `sensor.grill_last_reading` returns the string `'unknown'` for a
   `timestamp` device class, which Home Assistant rejects. It should return
   `none`.
3. `grill_snooze_realert` re-notifies even if the probe has been pulled or has
   cooled below the target.
4. The battery sensor, dashboard row and `grill_battery_low` automation cannot
   work: the IBT-4XS advertisement carries only the four probe temperatures,
   no battery level.
5. The original `scan/scan.py` gave its verdict for the strongest device seen,
   which was often a phone, not the thermometer. Fixed in the current
   `scan/scan.py`.
