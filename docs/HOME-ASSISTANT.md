# Home Assistant

No Raspberry Pi? If you run [Home Assistant](https://www.home-assistant.io/)
on a computer that can hear the thermometer over Bluetooth (a laptop, a mini
PC, a virtual machine with a Bluetooth adapter passed through, or with an
ESPHome Bluetooth proxy near the grill), install the **BBQ Thermometer**
integration instead. You get:

- **The same page as on the Pi**, in a **BBQ** entry in Home Assistant's
  sidebar: live temperatures, chart, ready-at time, history of every cook,
  presets and settings. It works in the Home Assistant app on your phone too.
- **Entities** for dashboards: temperatures, ready-at time, targets, cook on
  or off, and more.
- **Events for automations**: "probe 1 reached its target", "out of range",
  "lost contact", so you can flash the lights, announce it on a speaker or
  push it to your phone your way.
- **Ready-made phone alerts** (optional) with Acknowledge, Snooze and End cook
  buttons, the same alerts as the Pi sends.

The thermometer logic is the Pi's own code, copied unchanged: targets,
ranges, reminders, the ready-at estimate and cook history behave the same.

## What you need

| | |
|---|---|
| **Thermometer** | Inkbird **IBT-4XS** (tested) or **IBT-4XC** (same broadcast, expected to work) |
| **Home Assistant** | **2026.10** or newer, any installation type, with [HACS](https://hacs.xyz/) |
| **Bluetooth** | Home Assistant's [Bluetooth integration](https://www.home-assistant.io/integrations/bluetooth/) working and in range of the thermometer (about 10 m through one wall), or an [ESPHome Bluetooth proxy](https://esphome.io/components/bluetooth_proxy.html) near the grill |
| **Phone** (optional) | The Home Assistant companion app, for the ready-made alerts |

### Bluetooth, by installation type

- **Home Assistant OS on a laptop or mini PC**: the built-in Bluetooth
  usually just works. Check *Settings › Devices & services › Bluetooth*.
- **Home Assistant OS in a virtual machine** (VirtualBox, Proxmox, VMware,
  Hyper-V, UTM): pass a **USB Bluetooth adapter** through to the VM. A
  laptop's built-in Bluetooth often can't be passed through; a USB adapter
  supported by Home Assistant (see its
  [list](https://www.home-assistant.io/integrations/bluetooth/#known-working-high-performance-adapters))
  is the reliable way.
- **Home Assistant Container (Docker)**: run the container with host
  networking and access to the host's Bluetooth service:
  `--network=host -v /run/dbus:/run/dbus:ro`, with BlueZ (`bluetoothd`)
  running on the host.
- **Too far from the grill?** An ESPHome Bluetooth proxy (an ESP32 for a few
  euros) near the grill forwards the thermometer's broadcasts to Home
  Assistant. Passive scanning is enough: the thermometer is never connected to.

## Install

1. In Home Assistant, open **HACS › ⋮ › Custom repositories**, add
   `https://github.com/toinou-apps/bbq-thermometer-gateway` with type
   **Integration**, then find **BBQ Thermometer** in HACS and **Download** it.
2. **Restart Home Assistant** (*Settings › System › ⋮ › Restart*).
3. Switch the thermometer on. Within a minute Home Assistant shows a
   **Discovered: BBQ Thermometer** card in *Settings › Devices & services*.
   Select **Add**, give it a name (for example *Smoker*) and **Submit**.
   No card? Select **Add integration**, search for *BBQ Thermometer* and pick
   your thermometer from the list of those heard nearby.
4. Open **BBQ** in the sidebar.

> [!NOTE]
> Home Assistant's built-in **INKBIRD** integration may also offer the same
> thermometer. Use one or the other: select **Ignore** on the INKBIRD card if
> you use this integration, or you'll have two sets of entities.

Manual install, without HACS: copy `custom_components/bbq_thermometer` from
this repository into your Home Assistant `config/custom_components/` folder
and restart.

Updates come through HACS like any other integration.

## The BBQ page

The **BBQ** sidebar entry is the [Pi's page](USER-GUIDE.md), with everything
it shows during a cook and in the history. A few things are done in Home
Assistant instead:

| On the Pi page | In Home Assistant |
|---|---|
| Add or remove a thermometer | *Settings › Devices & services › BBQ Thermometer* |
| Phone alerts (ntfy) | Ready-made alerts through the Home Assistant app, chosen in the integration's options (below), or your own automations |
| °C or °F | Follows Home Assistant's unit system (*Settings › System › General*) |
| Software update | HACS |

Alert timings (reminders, snooze, grace times, the dropping alert) can be
changed on the page's Settings or in the integration's options: they are the
same settings, shared by every thermometer.

## Entities

For a thermometer called *Smoker* (entity ids follow the name you give it).
Each probe's entities exist for probes 1 to 4.

| Entity | What it is |
|---|---|
| `sensor.smoker_probe_1_temperature` | The probe's temperature (unavailable when unplugged or out of range) |
| `sensor.smoker_probe_1_ready_at` | When the probe should reach its target, at its current rate of rise |
| `sensor.smoker_probe_1_time_to_go` | Minutes until then |
| `sensor.smoker_probe_1_rise_rate` | Degrees per minute (disabled by default) |
| `select.smoker_probe_1_mode` | Alert mode: off, target (meat) or range (grill) |
| `number.smoker_probe_1_target` | Target temperature |
| `number.smoker_probe_1_range_minimum`, `..._range_maximum` | The range for range mode |
| `select.smoker_probe_1_preset` | Apply a preset (Chicken, Meat, BBQ smoke, your own) |
| `binary_sensor.smoker_probe_1_target_reached` | On once the target is reached (attribute `acknowledged`) |
| `binary_sensor.smoker_probe_1_out_of_range` | On while out of range (attribute `side`: low or high) |
| `binary_sensor.smoker_probe_1_dropping` | On while the temperature drops fast (fire going out, lid open) |
| `button.smoker_probe_1_acknowledge`, `button.smoker_probe_1_snooze` | Stop or snooze the target reminders |
| `event.smoker_probe_1_alert` | Every alert of the probe, for automations (below) |
| `switch.smoker_cook` | On during a cook. Turn on to start one, off to end it |
| `sensor.smoker_cook_started` | When the current cook started |
| `button.smoker_resume_last_cook` | Go back to a cook ended by mistake (available for 12 hours) |
| `event.smoker_thermometer_alert` | Lost contact, contact restored, cook started, cook ended |
| `binary_sensor.smoker_connected` | The thermometer is heard (diagnostic) |
| `sensor.smoker_signal_strength` | Bluetooth signal (diagnostic, disabled by default) |

Temperatures are stored in °C and shown in your unit system. A cook starts by
itself when the thermometer is switched on and ends after it has been off for
a while, as on the Pi.

### Services

| Service | What it does |
|---|---|
| `bbq_thermometer.set_probe` | A probe's mode, target, minimum and maximum in one go (°C) |
| `bbq_thermometer.apply_preset` | A preset by name, for example `Chicken` |
| `bbq_thermometer.acknowledge` | Stop a probe's target reminders |
| `bbq_thermometer.snooze` | Snooze them |

## Phone alerts

Two ways, use either or both:

- **Ready-made**: *Settings › Devices & services › BBQ Thermometer ›
  Configure › Phone notifications*, pick your phones (the Home Assistant app's
  `mobile_app_...` services). You get the Pi's alerts, with **Acknowledge**,
  **Snooze** and **End cook** buttons. Target reached and lost contact are
  time-sensitive on iPhone. A reminder replaces the previous notification,
  and a notification disappears from your phones once it's acknowledged
  anywhere.
- **Your own automations**, from the alert events below.

## Automations

Every alert is an event on the probe's or thermometer's event entity, and a
`bbq_thermometer_alert` event on Home Assistant's event bus.

| Event type | When |
|---|---|
| `target_reached` | The probe reached its target |
| `target_reminder` | Reminder, until acknowledged |
| `heads_up` | Nearly ready (the heads-up time before ready, set in the timings) |
| `out_of_range`, `back_in_range` | Range mode: left or came back into the range |
| `dropping` | The temperature is falling fast |
| `lost_contact`, `contact_restored` | The thermometer went quiet, or is heard again |
| `cook_started`, `cook_ended` | A cook started or ended |

Each event carries `title` and `message` (the alert's text) and, for probe
alerts, `temperature`.

**Flash the kitchen lights when the meat is ready:**

```yaml
automation:
  - alias: "BBQ: meat ready, flash the lights"
    triggers:
      - trigger: state
        entity_id: event.smoker_probe_1_alert
        attribute: event_type
        to: target_reached
    actions:
      - action: light.turn_on
        target:
          entity_id: light.kitchen
        data:
          flash: long
```

An event entity's state is the time of its last event, so `to:` on the
`event_type` attribute alone would miss a second `target_reached` in a row.
For every alert, trigger on the bus event instead:

**Say it on a speaker, for any thermometer and probe:**

```yaml
automation:
  - alias: "BBQ: announce alerts"
    triggers:
      - trigger: event
        event_type: bbq_thermometer_alert
        event_data:
          type: target_reached
    actions:
      - action: tts.speak
        target:
          entity_id: tts.home_assistant_cloud
        data:
          media_player_entity_id: media_player.kitchen
          message: "{{ trigger.event.data.title }}"
```

**Push your own phone alert when the grill is out of range for 5 minutes:**

```yaml
automation:
  - alias: "BBQ: grill out of range"
    triggers:
      - trigger: state
        entity_id: binary_sensor.smoker_probe_4_out_of_range
        to: "on"
        for: "00:05:00"
    actions:
      - action: notify.mobile_app_my_phone
        data:
          title: "Grill out of range"
          message: >
            Probe 4 is at {{ states('sensor.smoker_probe_4_temperature') }}
            {{ state_attr('sensor.smoker_probe_4_temperature', 'unit_of_measurement') }}.
```

## A dashboard

Add a dashboard card with *Edit dashboard › Add card › Manual* and paste:

```yaml
type: vertical-stack
cards:
  - type: entities
    title: Smoker
    entities:
      - entity: switch.smoker_cook
      - entity: sensor.smoker_probe_1_temperature
        name: Meat
      - entity: sensor.smoker_probe_1_ready_at
        name: Ready at
        format: time
      - entity: sensor.smoker_probe_1_time_to_go
        name: Time to go
      - entity: sensor.smoker_probe_4_temperature
        name: Grill
  - type: history-graph
    hours_to_show: 6
    entities:
      - entity: sensor.smoker_probe_1_temperature
        name: Meat
      - entity: sensor.smoker_probe_4_temperature
        name: Grill
  - type: entities
    title: Meat probe
    entities:
      - entity: select.smoker_probe_1_preset
      - entity: select.smoker_probe_1_mode
      - entity: number.smoker_probe_1_target
      - entity: button.smoker_probe_1_acknowledge
```

## Troubleshooting

- **No discovered card, empty list when adding**: Home Assistant doesn't hear
  the thermometer. Check *Settings › Devices & services › Bluetooth* has an
  adapter or proxy, the thermometer is on and within range. The page's
  *Settings › About › Connection* shows the Bluetooth state too.
- **Temperatures go unavailable every few seconds**: the signal is weak; move
  the adapter or add an ESPHome Bluetooth proxy nearer the grill.
- **The BBQ page says it can't reach Home Assistant**: reload the page; if it
  persists, check Home Assistant's log for `bbq_thermometer` errors.
- **Two sets of entities for one thermometer**: the built-in INKBIRD
  integration also added it; remove it there.

## For developers

The integration lives in `custom_components/bbq_thermometer/`. Its `core/`
folder and `page_files/` are byte-for-byte copies of the Pi's `bbq/` modules
and `bbq/static/`: fix things on the Pi side first, then copy them;
`tests_ha/test_core_copy.py` fails when they differ.

The Home Assistant tests need Linux (Home Assistant's Bluetooth stack). On a
Mac, run them in Docker:

```bash
docker run --rm -v "$PWD":/src -w /src python:3.14-slim sh -c "pip install -q -r requirements_ha_test.txt && python -m pytest tests_ha -q"
```
