<h1 align="center">🔥 BBQ Thermometer Gateway</h1>

<p align="center">
  <b>Watch your Bluetooth BBQ thermometer from anywhere, with a small Raspberry Pi.</b><br>
  Live temperatures on your phone, a "ready at" time for the meat, alerts that wake you up, and a history of every cook.<br>
  No cloud, no account, no subscription.<br>
  <sub>Made by Antoine Debroye · Works with Inkbird IBT-4XS and IBT-4XC · Not affiliated with Inkbird</sub>
</p>

<p align="center">
  <a href="docs/INSTALL.md"><b>Install guide</b></a> ·
  <a href="docs/NOTIFICATIONS.md"><b>Phone alerts</b></a> ·
  <a href="docs/USER-GUIDE.md"><b>User guide</b></a> ·
  <a href="docs/HOME-ASSISTANT.md"><b>Home Assistant</b></a> ·
  <a href="#faq"><b>FAQ</b></a>
</p>

<p align="center">
  <img alt="Works with Inkbird IBT-4XS and IBT-4XC" src="https://img.shields.io/badge/Inkbird-IBT--4XS%20%7C%20IBT--4XC-E8590C">
  <img alt="Raspberry Pi 3, 4, 5, Zero 2 W" src="https://img.shields.io/badge/Raspberry%20Pi-3%20%7C%204%20%7C%205%20%7C%20Zero%202%20W-C51A4A?logo=raspberrypi&logoColor=white">
  <img alt="Alerts on iPhone and Android" src="https://img.shields.io/badge/alerts-iPhone%20%26%20Android-317F6F">
  <img alt="MIT licence" src="https://img.shields.io/badge/licence-MIT-blue">
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/cook-desktop-dark.png">
    <img alt="The Cook page during a real pork shoulder cook: the meat probe with its target, time to go and estimated ready time, the chart with a dashed line to the target, and all four probes" src="docs/images/cook-desktop-light.png" width="900">
  </picture>
</p>

<p align="center"><sub>A real cook: pork shoulder on the smoker, grill holding at 126 °C.</sub></p>

---

## Why

The Inkbird **BBQ Go** app only works over Bluetooth, so you lose your
temperatures as soon as you walk out of range. But the thermometer quietly
broadcasts its readings to anything nearby. **BBQ Thermometer Gateway** puts a small
Raspberry Pi in the house to pick them up, and turns them into:

- 📱 **A live page on any phone, tablet or computer**, at home or away.
- 🔔 **Alerts on your phone** when the meat is nearly ready, ready, or the
  grill goes out of range, with **Acknowledge** and **Snooze** buttons.
- 📈 **A record of every cook**, with your notes, so next time is even better.

Set it up once; after that you just switch the thermometer on.

## What it does

| | |
|---|---|
| 🌡️ **Live dashboard** | Big readings, a chart of the cook, and a status bar that says at a glance whether anything needs you. Fits one screen on a phone, tablet or laptop. |
| ⏱️ **"Ready at" estimate** | When each piece of meat should reach its target, drawn on the chart. |
| 🔔 **Smart alerts** | Target reached (repeats until you acknowledge), grill too hot or too cold, 15-minute heads-up, temperature dropping, lost contact. Stays quiet for lid openings, lighting the grill and resting meat. |
| 📱 **iPhone and Android** | Push notifications through the free [ntfy](https://ntfy.sh) app. |
| 🔥 **Up to 8 thermometers** | Each with its own cook, alerts and history. Your neighbour's Inkbird is never picked up. |
| 📈 **History** | Every cook with its chart, highest temperatures, how long each target took, what happened, your notes and a CSV download. |
| 🖥️ **Full screen** | One tap for a big, clean view on a tablet by the grill. |
| 🧩 **Presets** | "Chicken 75 °C", "BBQ smoke 100–150 °C": set a probe up in one tap. |
| 🌡️ **°C or °F** | Pick Celsius or Fahrenheit in Settings: the page, the chart and the phone alerts all follow. |
| ⬆️ **One-tap updates** | When a new version is out, the page tells you. Tap **Update** (between cooks) and the Pi installs it by itself. |
| 🔒 **Private** | Runs entirely on your Pi. Nothing leaves your home except the alerts you ask for. |

## Screenshots

<table>
  <tr>
    <td align="center" width="33%"><img src="docs/images/cook-phone-light.png" alt="Cook page on a phone" width="260"><br><sub><b>On your phone</b></sub></td>
    <td align="center" width="33%"><img src="docs/images/cook-phone-dark.png" alt="Cook page on a phone in dark mode" width="260"><br><sub><b>Dark mode</b></sub></td>
    <td align="center" width="33%"><img src="docs/images/history-phone-light.png" alt="A past cook with notes" width="260"><br><sub><b>A past cook</b>, with notes</sub></td>
  </tr>
</table>

<p align="center">
  <img src="docs/images/fullscreen-tablet-dark.png" alt="Full screen on a tablet, dark mode" width="820"><br>
  <sub><b>Full screen</b> on a tablet next to the grill</sub>
</p>

<table>
  <tr>
    <td align="center" width="50%"><img src="docs/images/history-desktop-light.png" alt="History: every cook"><br><sub><b>History</b>: every cook, newest first</sub></td>
    <td align="center" width="50%"><img src="docs/images/settings-desktop-light.png" alt="Settings: thermometers and alert timings"><br><sub><b>Settings</b>: your thermometers and every alert timing</sub></td>
  </tr>
</table>

> [!TIP]
> **Run Home Assistant?** You don't need a Pi: install the **BBQ Thermometer**
> integration from HACS. You get the same page in Home Assistant's sidebar,
> entities for your dashboards and alert events for your automations. See the
> **[Home Assistant guide](docs/HOME-ASSISTANT.md)**.

## What you need

| | |
|---|---|
| **Thermometer** | Inkbird **IBT-4XS** (tested) or **IBT-4XC** (same broadcast, expected to work) |
| **Raspberry Pi** | **Pi 4** or **Pi Zero 2 W** recommended. Pi 3, Pi 5, Pi 400 and 500 work too |
| **Bits** | microSD card (16 GB+), the official power supply, a case |
| **Phone** | iPhone or Android, with the free **ntfy** app for alerts |
| **Computer** | Mac, Windows or Linux, once, for setup |

> [!IMPORTANT]
> **A Raspberry Pi Pico will not work.** Despite the name, the Pico is a
> microcontroller, not a computer: it can't run Linux or this app. The
> cheapest Pi that works is the **Raspberry Pi Zero 2 W**.

The [install guide](docs/INSTALL.md#the-raspberry-pi) has the full list of
Pi models and which to pick.

## Install in 4 steps

The **[Installation guide](docs/INSTALL.md)** walks you through every click,
and tells you what you should see at each step. In short:

1. **Write Raspberry Pi OS Lite** to the SD card with
   [Raspberry Pi Imager](https://www.raspberrypi.com/software/). Name the Pi
   `bbq`, add your Wi-Fi and turn on SSH.
2. **Start the Pi** and connect to it from your computer: `ssh pi@bbq.local`.
3. **Paste this:**

   ```bash
   sudo apt update && sudo apt install -y git
   git clone https://github.com/toinou-apps/bbq-thermometer-gateway.git
   cd bbq-thermometer-gateway
   sudo ./deploy/install.sh
   ```

4. **Open `http://bbq.local:8080` on your phone**, add it to your home
   screen, switch the thermometer on and subscribe to your alerts in the free
   ntfy app ([Phone alerts guide](docs/NOTIFICATIONS.md)).

Then read the **[User guide](docs/USER-GUIDE.md)** to run your first cook.

## FAQ

<details>
<summary><b>Can I still use the BBQ Go app?</b></summary>

Yes, but **not at the same time**. While BBQ Go is connected, the thermometer
stops broadcasting, so the Pi sees nothing. Close BBQ Go (swipe it away)
during a cook. The Pi never connects to the thermometer and changes nothing
on it.
</details>

<details>
<summary><b>Does it work away from home?</b></summary>

The alerts do, anywhere your phone has internet. To open the page and use the
alert buttons away from home, add the free
[Tailscale](docs/INSTALL.md#away-from-home-tailscale) app: no router changes
needed.
</details>

<details>
<summary><b>How far can the Pi be from the grill?</b></summary>

Bluetooth reaches about 10–30 m through a wall or a window. Put the Pi indoors
near a window facing the grill. The page shows the signal strength all the
time, and there's a [range check](docs/INSTALL.md#check-the-bluetooth-range).
</details>

<details>
<summary><b>Does it cost anything to run?</b></summary>

No. The app is free and open source, the ntfy app and service are free
(250 messages a day, far more than a cook needs), and a Pi uses a few watts.
</details>

<details>
<summary><b>Does it show °F?</b></summary>

Yes. Celsius is the default; switch to Fahrenheit in **Settings → Presets & units**.
Everything follows: readings, targets you type, the chart and the alerts on
your phone.
</details>

<details>
<summary><b>Does it show the thermometer's battery level?</b></summary>

No. The thermometer doesn't broadcast it; reading it would mean connecting,
which would lock out BBQ Go. Keep spare batteries for long cooks.
</details>

<details>
<summary><b>My Inkbird is a different model.</b></summary>

Only the four-probe IBT-4XS and IBT-4XC are supported. If you have another
model and can help test, [open an issue](https://github.com/toinou-apps/bbq-thermometer-gateway/issues).
</details>

<details>
<summary><b>Is it safe on my network?</b></summary>

It runs only on your Pi and sends nothing anywhere except your alerts to
ntfy. The page has no login, so anyone on your home Wi-Fi can open it and
change targets: don't expose it to the internet (use Tailscale instead).
</details>

## Documentation

- **[Installation guide](docs/INSTALL.md)** — what to buy, step-by-step setup, alerts, remote access, troubleshooting
- **[Phone alerts guide](docs/NOTIFICATIONS.md)** — set up ntfy on iPhone and Android, step by step
- **[User guide](docs/USER-GUIDE.md)** — the screens, setting up probes, alerts, history and settings
- **[Home Assistant](docs/HOME-ASSISTANT.md)** — no Pi: the same page, entities and alerts in Home Assistant, installed with HACS
- **[How it works inside](docs/HOW-IT-WORKS.md)** — the radio format, alert rules, the estimate and storage
- **[All settings](config.example.toml)** — every option with its default

## Contributing

Bug reports, test reports from other Inkbird models and Pi models, and pull
requests are welcome. Please [open an issue](https://github.com/toinou-apps/bbq-thermometer-gateway/issues)
first for bigger changes.

<details>
<summary><b>Development setup</b></summary>

```bash
uv venv .venv && uv pip install -p .venv -e '.[test]'
.venv/bin/python -m pytest                                      # run the tests
.venv/bin/python -m bbq --simulate --db ./dev.db --port 8080   # fake cook at 60x speed
.venv/bin/python -m bbq --simulate --devices 3 --db ./dev3.db  # three thermometers and a neighbour's
.venv/bin/python -m bbq --replay spot1.csv --db ./dev.db       # replay a scan.py capture
```

The web page is plain HTML, CSS and JavaScript with no build step and no
external downloads.

**Publishing a release** (what the in-app updater installs): bump the
version in `pyproject.toml` and `bbq/__init__.py`, merge to `main`, then
create a GitHub release with a `vX.Y.Z` tag, e.g.
`gh release create v0.3.0 --title "Version 0.3.0" --notes "What changed"`.
Pis offer it within 12 hours, or at once with **Check now**. Only full
releases count: drafts and pre-releases are ignored.

```
bbq/decoder.py        IBT-4XS / IBT-4XC broadcast decoder
bbq/sources.py        Bluetooth scanner, CSV replay, simulator
bbq/gateway.py        routes readings to thermometers; registration, notifications, presets
bbq/device.py         one thermometer: its cook, alerts, probe names, readings
bbq/cook.py           when a cook starts and ends
bbq/alerts.py         alert rules (target, range, heads-up, drop, lost contact)
bbq/trend.py          rise rate and "ready at" estimate
bbq/presets.py        saved probe settings
bbq/settings.py       alert timings editable on the page
bbq/notify.py         ntfy push and healthchecks.io pings
bbq/updater.py        checks GitHub for a newer release; asks the root job to install it
bbq/store.py          SQLite history
bbq/web.py            HTTP API and server-sent events
bbq/config.py         config.toml loading and validation
bbq/static/           the web page
scan/scan.py          range test and capture tool
deploy/               installer, systemd service, and the root update job (update.sh)
docs/                 guides and screenshots
archive/ha-esp32/     an earlier ESP32 + Home Assistant design (not maintained)
tests/                pytest suite
```

</details>

## Credits

Made by **Antoine Debroye**.

Thanks to [inkbird-ble](https://github.com/Bluetooth-Devices/inkbird-ble) and
the [Theengs decoder](https://decoder.theengs.io/) for documenting the
broadcast format, [ntfy](https://ntfy.sh) for free push notifications, and
[bleak](https://github.com/hbldh/bleak) and [aiohttp](https://github.com/aio-libs/aiohttp).

## Licence

[MIT](LICENSE) © 2026 Antoine Debroye. Free to use, change and share.

## Trademarks

Inkbird, BBQ Go and the names of Inkbird products (such as IBT-4XS and
IBT-4XC) are trademarks of their owner, the company behind Inkbird products.
BBQ Thermometer Gateway is an independent, unofficial project. It is not
made by, affiliated with, sponsored or endorsed by Inkbird. Those names are
used only to say which thermometers it works with.
