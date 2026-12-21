"""Constants for the BBQ Thermometer integration."""

from __future__ import annotations

DOMAIN = "bbq_thermometer"
MANUFACTURER = "Inkbird"
MODEL = "IBT-4XS"

# Home Assistant's own storage file (.storage/bbq_thermometer), shared by all
# thermometers like the Pi's single database: presets are shared.
STORAGE_KEY = DOMAIN
STORAGE_VERSION = 1

# Fired on the event bus for every alert, for YAML automations.
EVENT_ALERT = f"{DOMAIN}_alert"

# How often the cook, alert and trend logic runs (as the Pi's tick loop).
TICK_SECONDS = 1.0

# With several Bluetooth receivers (adapters, ESPHome proxies), readings come
# from one until it has not heard the thermometer for this long.
SOURCE_SWITCH_SECONDS = 10.0

# Probe temperature entities report at most this often, like the Pi's 5 s
# samples, so the recorder doesn't store every 0.1 °C wobble each second.
SENSOR_REPORT_SECONDS = 5.0


def signal_update(entry_id: str) -> str:
    """Dispatcher signal sent after each tick of one thermometer."""
    return f"{DOMAIN}_update_{entry_id}"
