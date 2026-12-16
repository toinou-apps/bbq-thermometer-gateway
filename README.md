<h1 align="center">🔥 inkbird-bbq</h1>

<p align="center">
  <b>Turn a Raspberry Pi into a standalone gateway for Inkbird IBT-4XS and IBT-4XC BBQ thermometers.</b><br>
  Live dashboard on any phone, tablet or computer · cook history · push alerts to iPhone and Android.<br>
  No cloud account, no Home Assistant, no pairing, nothing changed on the thermometer.
</p>

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="Raspberry Pi" src="https://img.shields.io/badge/Raspberry%20Pi-3%20%7C%204%20%7C%205%20%7C%20Zero%202-C51A4A?logo=raspberrypi&logoColor=white">
  <img alt="Thermometers" src="https://img.shields.io/badge/Inkbird-IBT--4XS%20%7C%20IBT--4XC-E8590C">
  <img alt="Notifications" src="https://img.shields.io/badge/alerts-ntfy%20(iOS%20%26%20Android)-317F6F">
  <img alt="Tests" src="https://img.shields.io/badge/tests-pytest-2E7D32">
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/cook-desktop-dark.png">
    <img alt="The Cook page: selected probe with target, time to go and estimated ready time; chart with a dashed projection to the target; all probes" src="docs/images/cook-desktop-light.png" width="900">
  </picture>
</p>

---

The Inkbird **BBQ Go** app only speaks Bluetooth, so your temperatures vanish
the moment your phone leaves the garden. But the thermometer itself
broadcasts its four probe readings openly, several times a second, to anyone
listening. **inkbird-bbq** puts a Raspberry Pi near the grill to listen to
those broadcasts, keep the history, serve a live web page and push alerts to
your phone, wherever you are.

## Contents

- [Features](#features)
- [Screenshots](#screenshots)
- [What you need](#what-you-need)
- [How it fits together](#how-it-fits-together)
- [Install](#1-install)
- [Check the range and register your thermometers](#2-check-the-range-and-register-your-thermometers)
- [Phone notifications (iPhone and Android)](#3-phone-notifications-iphone-and-android)
- [Remote access with Tailscale](#4-remote-access-tailscale)
- [Optional: alarm if the Pi itself dies](#5-optional-alarm-if-the-pi-itself-dies)
- [Using it](#using-it)
- [Limits worth knowing](#limits-worth-knowing)
- [Troubleshooting](#troubleshooting)
- [Development](#development)
- [How it works inside](docs/HOW-IT-WORKS.md)

## Features

| | |
|---|---|
| 🌡️ **Live dashboard** | Big readings, a chart per cook, and a status bar that always says whether anything needs you. Works on phones, tablets, laptops and TVs, and fits one screen without scrolling. |
| ⏱️ **"Ready at" estimate** | For each meat probe: the estimated time it reaches its target, from the average rise over the last 20 minutes, drawn as a dashed line on the chart. |
| 🔔 **Smart alerts** | Target reached (repeats until you acknowledge), grill out of range, a heads-up 15 minutes before ready, temperature dropping (dying fire, probe slipped out), lost contact. Tuned to stay quiet for lid openings, heating up, and meat resting. |
| 📱 **iPhone and Android** | Push notifications through the free [ntfy](https://ntfy.sh) app, with **Acknowledge** and **Snooze** buttons. |
| 🔥 **Up to 8 thermometers** | Each with its own cook, alerts and history. Only thermometers you register are used, so a neighbour's Inkbird is never picked up. |
| 📈 **History** | Every cook with its chart, highest temperatures, how long each target took, a timeline of alerts, your notes, and a CSV download. Kept for a year. |
| 🖥️ **Full screen** | One tap for a full-screen view on a tablet next to the grill. |
| 🧩 **Presets** | "Chicken 75 °C", "BBQ smoke 100–150 °C": set a probe up in one tap. |
| 🔒 **Local first** | Runs entirely on the Pi. Nothing leaves your network except the notifications you ask for. |

## Screenshots

<table>
  <tr>
    <td align="center" width="33%"><img src="docs/images/cook-phone-light.png" alt="Cook page on a phone" width="260"><br><sub><b>Cook</b>: selected probe, all four probes and the chart</sub></td>
    <td align="center" width="33%"><img src="docs/images/cook-phone-dark.png" alt="Cook page on a phone, dark mode, second thermometer" width="260"><br><sub><b>Two thermometers</b>, dark mode</sub></td>
    <td align="center" width="33%"><img src="docs/images/history-phone-light.png" alt="A past cook in History on a phone" width="260"><br><sub><b>History</b>: a past cook with its notes</sub></td>
  </tr>
</table>

<p align="center">
  <img src="docs/images/fullscreen-tablet-dark.png" alt="Full-screen mode on a tablet in landscape, dark mode" width="820"><br>
  <sub><b>Full screen</b> on a tablet next to the grill</sub>
</p>

<table>
  <tr>
    <td align="center" width="50%"><img src="docs/images/history-desktop-light.png" alt="History with the list of cooks and the selected cook's chart"><br><sub><b>History</b>: every cook, its chart, probes and events</sub></td>
    <td align="center" width="50%"><img src="docs/images/settings-desktop-light.png" alt="Settings: thermometers, nearby units and alert timings"><br><sub><b>Settings</b>: register thermometers, tune every alert</sub></td>
  </tr>
</table>

<sub>Screenshots use demo data (two thermometers, a pork shoulder and a chicken).</sub>

## What you need

**A thermometer**

| Model | Status |
|---|---|
| Inkbird **IBT-4XC** | ✅ Tested on a real unit |
| Inkbird **IBT-4XS** | Expected to work: same broadcast format according to [inkbird-ble](https://github.com/Bluetooth-Devices/inkbird-ble) and the [Theengs decoder](https://decoder.theengs.io/). Reports welcome |
| Other Inkbird models | Not tested. The decoder only reads the four-probe IBT-4X broadcast |

**A Raspberry Pi**

- Any Pi with built-in Bluetooth: **3B, 3B+, 4, 5, Zero W, Zero 2 W**, running
  Raspberry Pi OS **Bookworm or later** (Python 3.11+). Developed on a Pi 5 with
  Debian 13 (trixie).
- **Ethernet if you can.** On these Pis Wi-Fi and Bluetooth share one radio and
  disturb each other. The installer turns Wi-Fi power saving off if you do use
  Wi-Fi.
- A proper power supply. Undervoltage shows up as flaky Bluetooth; check with
  `vcgencmd get_throttled` (want `throttled=0x0`).
- Optional: a USB Bluetooth dongle with an external antenna if the range test
  is poor. Set `adapter = "hci1"` in the config.

**A phone** (iPhone or Android) with the free **ntfy** app, for alerts. The web
page works in any browser.

## How it fits together

```
  garden            house                                       anywhere
┌──────────┐ BLE  ┌──────────────────────────┐  HTTPS   ┌──────────────────┐
│ IBT-4XS  │ ───► │ Raspberry Pi             │ ───────► │ ntfy.sh          │
│ IBT-4XC  │      │  bbq service             │          └────────┬─────────┘
│ 4 probes │      │  - decode + history      │                   │ push
└──────────┘      │  - alerts                │          ┌────────▼─────────┐
                  │  - web page :8080        │ ◄─────── │ iPhone / Android │
                  └──────────────────────────┘ Tailscale│ ntfy + browser   │
                                                        └──────────────────┘
```

The Pi only **listens**: it never connects to the thermometer, so it doesn't
interfere with it. Details of the radio format, the alert rules, the estimate
and the storage are in **[docs/HOW-IT-WORKS.md](docs/HOW-IT-WORKS.md)**.

## 1. Install

On the Pi:

```bash
git clone https://github.com/toinou-apps/inkbird-bbq.git
cd inkbird-bbq
sudo ./deploy/install.sh
```

The installer:
- installs Python and BlueZ and unblocks Bluetooth
- creates a `bbq` system user and copies the code to `/opt/bbq`
- writes `/etc/bbq/config.toml` with a random, private ntfy topic
- enables and starts the `bbq` systemd service
- prints the web address, e.g. `http://raspberrypi.local:8080`

Re-run it any time to update: it keeps your config and history.

> [!NOTE]
> The config file is only readable by the administrator, because it holds
> your private topic. Edit it with `sudo nano /etc/bbq/config.toml`, then
> apply with `sudo systemctl restart bbq`. Every setting and its default is in
> [`config.example.toml`](config.example.toml).

## 2. Check the range and register your thermometers

### Range test

Switch on **all** your thermometers, **close BBQ Go**, then:

```bash
sudo systemctl stop bbq
/opt/bbq/.venv/bin/python /opt/bbq/scan/scan.py --duration 120 --csv ~/spot1.csv
sudo systemctl start bbq
```

It prints the average signal of each thermometer (not of other Bluetooth
devices) and a verdict:

| Average signal (RSSI) | Verdict |
|---|---|
| ≥ −80 dBm | Excellent, leave the Pi there |
| −80 to −88 | Good, the odd missed packet |
| −88 to −93 | Marginal: move closer or add a USB dongle with an antenna |
| < −93 | Poor: move the Pi or use a dongle near the window facing the grill |

### Register your thermometers

The Pi only uses thermometers you have **registered**, so a neighbour's Inkbird
is never picked up. Unregistered ones nearby are ignored (no cook, no alerts,
nothing recorded) and only listed in Settings.

- **On the page (easiest):** **Settings → Thermometers** lists the ones nearby
  with their signal strength. Tap **Add** and give it a name. The strongest
  signal is usually the one next to the Pi; to be sure, switch yours off and on
  and see which one disappears. You can rename or remove them there later. A
  removed thermometer keeps its history.
- **On a fresh install** with nothing registered, the first thermometer heard
  is registered automatically as "Thermometer". After that, nothing is added
  without you.
- **Or in the config file** (these can't be removed from the page):

  ```toml
  [[thermometers]]
  name = "Smoker"
  address = "AA:BB:CC:DD:EE:FF"

  [[thermometers]]
  name = "Kettle"
  address = "11:22:33:44:55:66"
  ```

Each thermometer is independent: its own cook, End cook, alerts, probe names
and history. With more than one, notifications say which, e.g.
"Kettle · Chicken reached 75 °C". Presets are shared.

## 3. Phone notifications (iPhone and Android)

Alerts go through [ntfy](https://ntfy.sh), a free, open-source push service.
No account needed.

**1. Find your topic** (the installer created a random one):

```bash
sudo grep '^topic' /etc/bbq/config.toml
```

> [!IMPORTANT]
> **The topic name works like a password**: anyone who knows it can read your
> alerts. Keep it private. To change it, edit `topic` in the config (letters,
> digits, `-` and `_`, up to 64 characters) and restart the service.

**2. Install ntfy and subscribe** to that topic on server `https://ntfy.sh`:

<table>
<tr><th>iPhone / iPad</th><th>Android</th></tr>
<tr valign="top"><td>

1. Install **ntfy** from the App Store.
2. Tap **+**, enter the topic, **Subscribe**.
3. **Settings → Notifications → ntfy**: allow notifications and
   **Time Sensitive Notifications**. If you use Focus modes, allow ntfy there.

</td><td>

1. Install **ntfy** from Google Play or F-Droid.
2. Tap **+**, enter the topic, **Subscribe**.
3. Allow notifications when asked. In the ntfy app you can pick a sound and
   vibration per priority. If alerts arrive late, enable **Instant delivery**
   for the subscription and exclude ntfy from battery optimisation.

</td></tr>
</table>

**3. Test it:** on the web page, **Settings → Notifications → Send test
notification**.

**4. Make the buttons work:** the **Acknowledge** and **Snooze** buttons in a
notification call the Pi at `public_url` (in `[web]` in the config). The
installer sets it to `http://<hostname>.local:8080`, which works on your home
Wi-Fi. For away from home, see [Tailscale](#4-remote-access-tailscale).

| Alert | Priority | Repeats | Buttons |
|---|---|---|---|
| Probe reached its target | 5 (max) | every 2 min until acknowledged (max 15) | Acknowledge · Snooze 5 min · Open |
| Lost contact for 5 min during a cook | 5 (max) | once | End cook · Open |
| Heads-up: about 15 min before the estimated ready time | 4 | once | Open |
| Probe dropping: 5 °C below its 10-min peak for 2 min | 4 | once per drop | Open |
| Grill outside its range for 2+ min | 4 | once per excursion | Open |
| Back in range / contact restored | 3 | – | – |

On Android, priority 5 gives very long vibration bursts with a pop-up and
priority 4 long ones. On iPhone, priority 5 and 4 arrive as Time Sensitive.
All the timings can be changed on the page in **Settings → Alerts**.

<details>
<summary><b>How the alerts avoid false alarms</b></summary>

- **Target:** stops repeating when you tap **Acknowledge** or the probe drops
  2 °C below the target. **Snooze** pauses it for 5 minutes.
- **Range (grill):** a lid opening shorter than 2 minutes doesn't count.
  "Too low" only starts counting once the grill has reached its range in this
  cook, so lighting it doesn't page you; the page shows **Heating up**
  meanwhile. "Too hot" counts straight away.
- **Heads-up:** only while the probe is actually rising, so a stall doesn't
  trigger it.
- **Dropping:** on by default for Target and Range probes, and can be changed
  or turned off per probe. Quiet once a meat probe has reached its target
  (resting meat cools on purpose), while a grill is below its range (the range
  alert covers that), for unplugged probes and the thermometer's start-up
  readings.

</details>

## 4. Remote access (Tailscale)

So the page and the notification buttons work away from home:

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

Install Tailscale on your phone with the same account. Then set `public_url`
in the config to the Pi's Tailscale name, e.g. `http://raspberrypi:8080`
(MagicDNS), and restart the service. The `.local` name only works at home. In
the Tailscale admin console, consider **Disable key expiry** for the Pi so it
doesn't drop off mid-cook.

> [!WARNING]
> There's no login on the web page: anyone on your home network or tailnet
> can change targets. Two guards stop other websites from driving it through
> your browser: changes need an `X-BBQ: 1` header, and the server only answers
> to host names it knows (IP addresses, `localhost`, the Pi's hostname and
> `.local`, the `public_url` host, its `.ts.net` name). If you open the page
> under another name, add it to `[web] allowed_hosts`.

## 5. Optional: alarm if the Pi itself dies

The Pi can't tell you it has crashed. At [healthchecks.io](https://healthchecks.io)
create a check with **period 1 minute, grace 2–3 minutes**, connect it to your
phone, create a **read-write API key** for the project, and fill in
`[healthchecks] ping_url` and `api_key`. The Pi pings the check only during a
cook and pauses it when the cook ends. Without the API key the check can't be
paused, so it would alert you after every cook.

## Using it

- **Open the page** at `http://<hostname>.local:8080`, e.g.
  `http://raspberrypi.local:8080`. On an iPhone use the `.local` name or the IP
  address: the bare `http://raspberrypi:8080` often works on a laptop but not
  on a phone. Add it to your home screen for an app-like icon (iPhone: Share →
  Add to Home Screen; Android Chrome: menu → Add to Home screen).
- **Three sections:** **Cook** (live), **History** and **Settings**. The
  coloured bar at the top always says whether anything needs you.
- **A cook starts by itself** when a probe is plugged in and the thermometer is
  on.
- **Set up each probe** with **Set up** on the selected probe (or in
  Settings → Probes): give it a name and choose what it watches:
  - **Target:** alert when it reaches a temperature, e.g. the meat at 70 °C.
  - **Range:** alert if it stays outside a range, e.g. the grill between 100
    and 150 °C. A minimum only or a maximum only also works.
  - **Off:** just show and record it.

  Names and settings are remembered between cooks.
- **Presets** save settings you reuse. Applying one copies its values and, by
  default, renames the probe. Presets are stored on the Pi, so every device
  sees the same list. Starter presets:
  - Chicken 75 °C: the UK Food Standards Agency's single-reading figure (75 °C
    for 30 s, or 70 °C held for 2 min; the Pi alerts on reaching a temperature
    and can't time the hold)
  - Meat 70 °C
  - BBQ smoke 100–150 °C
- **Ready at:** for Target probes, from the average rise over the last 20
  minutes (a best-fit line, so one noisy reading doesn't throw it). Appears
  after 5 minutes of data and disappears when the temperature isn't rising.
  It's an estimate: big cuts like brisket stall around 65–75 °C, and the
  estimate then moves later.
- **Full screen:** the button in the top bar hides the navigation so the
  readings use the whole screen. On iPhone, Safari can't do this for web pages;
  use Add to Home Screen instead.
- **End cook** when you're done. Until then, losing contact for 5 minutes
  alerts you, including if you switch the thermometer off; that alert has an
  **End cook** button. If you forget, the cook ends by itself after 2 hours of
  silence. After End cook, a new cook only starts automatically once the
  thermometer has been off or out of range for 30 minutes (so leaving it on
  while the meat rests doesn't re-arm the alerts). **Start cook** overrides
  this.
- **If the Pi restarts mid-cook**, the cook carries on and acknowledged alerts
  stay acknowledged. If it was off for more than 2 hours, the old cook is ended
  as "stale" instead of paging you.
- **History:** name a cook and add notes ("Brisket 5 kg, oak, wrapped at
  70 °C"), view its chart and events, download its CSV, or delete it.

## Limits worth knowing

- **Close BBQ Go while you want the Pi to listen.** A Bluetooth device
  usually stops broadcasting while an app holds a connection to it. This is
  widely reported for the iBBQ family; check it with your own unit.
- **No battery level.** The broadcast only contains the four probe
  temperatures. Reading the battery would need a connection, which would stop
  the broadcasts and lock out BBQ Go.
- **iPhone on mute means no sound.** ntfy's Time Sensitive alerts break through
  Focus but not the mute switch. That's why target alerts repeat every 2
  minutes until you acknowledge them.
- **The notification buttons need the Pi to be reachable** from your phone (at
  home, or through Tailscale). If they fail, use the same buttons on the page.
- **The screen can't be kept awake over plain http**, which is how the Pi
  serves the page. Set your tablet's auto-lock to Never while cooking.
- **ntfy.sh's free tier** allows 250 messages a day per internet connection,
  plenty for cooking.

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| "No signal" on the page, scan.py sees nothing | BBQ Go is connected: close it. Thermometer off. Bluetooth blocked: `rfkill list`, `bluetoothctl show` |
| Red banner "Bluetooth isn't working on the Pi" | `sudo rfkill unblock bluetooth`, then `sudo systemctl restart bluetooth`. The banner shows the exact error and clears by itself |
| "Waiting for your thermometer" | No registered thermometer heard yet: switch it on and close BBQ Go. With none registered, the first one heard is added automatically |
| My new thermometer doesn't show up | It isn't registered yet: Settings → Thermometers → Add |
| Wrong thermometer (a neighbour's) | Remove it in Settings → Thermometers and add yours |
| A thermometer shows "No signal" but the others work | Its battery, its distance, or BBQ Go connected to that one |
| Page works on the laptop but not on the phone | Use `http://<hostname>.local:8080` or the IP address |
| Page shows "unknown host name" | You opened it under a name the Pi doesn't know: add it to `[web] allowed_hosts` |
| Gaps in the chart | Weak signal (re-run scan.py), Wi-Fi/Bluetooth coexistence (use Ethernet), undervoltage (`vcgencmd get_throttled`) |
| "Phone notifications failing" banner | No internet on the Pi, or the ntfy.sh daily limit. See `journalctl -u bbq` |
| Test notification never arrives | The topic in the app must match the config exactly; check the Pi has internet |
| Notification buttons do nothing | Phone can't reach `public_url`: at home use the `.local` name; away, Tailscale must be on and `public_url` must be the Tailscale name |
| Alerts arrive silently | iPhone on mute or Time Sensitive not allowed; Android: check ntfy's sound per priority and battery optimisation |
| "Permission denied" reading the config | Use `sudo`: the file holds your private topic |
| Service won't start | `journalctl -u bbq -n 50`; config errors are reported by key name |

### Still to confirm on real hardware

- **°F display:** readings are assumed to be broadcast in °C even when the
  display shows °F (inkbird-ble assumes the same).
- **BBQ Go blocking:** that the Pi loses the signal while the app is connected
  and regains it when you close the app.
- **Notification buttons in the background:** whether the phone runs them
  without opening the app.
- **Ready-at accuracy and drop-alert defaults** on real cooks; both can be
  tuned in Settings → Alerts.
- **The page on real iPhones, iPads and Android devices** (layout, home-screen
  icon, full screen); tested so far in Chrome at phone and tablet sizes.
- **The Android ntfy app** with these alerts.

## Development

```bash
uv venv .venv && uv pip install -p .venv -e '.[test]'
.venv/bin/python -m pytest                                      # 295 tests
.venv/bin/python -m bbq --simulate --db ./dev.db --port 8080   # fake cook, 60x speed
.venv/bin/python -m bbq --simulate --devices 3 --db ./dev3.db  # three thermometers + a neighbour's
.venv/bin/python -m bbq --replay spot1.csv --db ./dev.db       # replay a scan.py capture
```

The web page is plain HTML, CSS and JavaScript with no build step and no
external downloads.

<details>
<summary><b>File map</b></summary>

```
bbq/decoder.py        IBT-4XS / IBT-4XC advertisement decoder
bbq/sources.py        Bluetooth scanner, CSV replay, simulator
bbq/gateway.py        routes frames to thermometers; registration, notifications, presets
bbq/device.py         one thermometer: its cook, alerts, probe names, readings
bbq/cook.py           when a cook starts / ends
bbq/alerts.py         alert rules (target, range, heads-up, drop, lost contact)
bbq/trend.py          rise rate and "ready at" estimate
bbq/presets.py        saved probe settings
bbq/settings.py       alert timings editable on the page
bbq/notify.py         ntfy push + healthchecks.io pings
bbq/store.py          SQLite history
bbq/web.py            HTTP API + server-sent events
bbq/config.py         config.toml loading and validation
bbq/static/           web page: index.html, style.css, app.js (helpers),
                      ui.js (Cook view, full screen), chart.js, pages.js (History, Settings)
scan/scan.py          range test / capture tool
deploy/               install.sh + systemd unit
docs/HOW-IT-WORKS.md  how it works inside
docs/images/          screenshots
config.example.toml   every setting with its default
archive/ha-esp32/     an earlier ESP32 + Home Assistant design (not maintained)
tests/                pytest suite
```

</details>

## Acknowledgements

- [inkbird-ble](https://github.com/Bluetooth-Devices/inkbird-ble) and the
  [Theengs decoder](https://decoder.theengs.io/) for documenting the iBBQ
  broadcast format.
- [ntfy](https://ntfy.sh) for free, open-source push notifications.
- [bleak](https://github.com/hbldh/bleak) and
  [aiohttp](https://github.com/aio-libs/aiohttp).

Not affiliated with or endorsed by Inkbird.
