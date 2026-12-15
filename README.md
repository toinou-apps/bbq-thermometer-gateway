# BBQ: Raspberry Pi gateway for the Inkbird IBT-4XS

The BBQ Go app only speaks Bluetooth, so your temperatures vanish when the
phone goes out of range. The thermometer itself broadcasts its four probe
readings openly, continuously, with no pairing. This project turns a Raspberry
Pi near the grill into a standalone gateway that listens to those broadcasts,
keeps the history, shows a live web page and pushes alerts to your iPhone via
[ntfy](https://ntfy.sh). No Home Assistant, no cloud account, nothing changed
on the thermometer.

```
  garden            house                                       anywhere
┌──────────┐ BLE  ┌──────────────────────────┐  HTTPS   ┌──────────────┐
│ IBT-4XS  │ ───► │ Raspberry Pi             │ ───────► │ ntfy.sh      │
│ 4 probes │      │  bbq service             │          └──────┬───────┘
└──────────┘      │  - decode + history      │                 │ push
                  │  - alerts                │          ┌──────▼───────┐
                  │  - web page :8080        │ ◄─────── │ iPhone       │
                  └──────────────────────────┘ Tailscale│ ntfy + Safari│
                                                        └──────────────┘
```

How it works inside (decoding, cooks, estimate, alerts, storage, page):
[docs/HOW-IT-WORKS.md](docs/HOW-IT-WORKS.md).

## Read this first: limits

- **Close BBQ Go while you want the Pi to listen.** A BLE device stops
  broadcasting while an app holds a connection to it. This is widely reported
  for the iBBQ family; check it with your own unit.
- **No battery level.** The IBT-4XS broadcast contains only the four probe
  temperatures. Reading the battery would need a connection, which would stop
  the broadcasts and lock out BBQ Go.
- **iPhone on mute = no sound.** The App Store ntfy app delivers priority-5
  alerts as *Time Sensitive*: they break through Focus but not the mute
  switch. To compensate, the Pi repeats target alerts every 2 minutes until you
  acknowledge them.
- **The notification buttons need the Pi to be reachable from your phone**
  (Tailscale, step 4). If they fail, use the same buttons on the web page.

## Hardware

- A Raspberry Pi with built-in Bluetooth (3B, 3B+, 4, 5, Zero W, Zero 2 W)
  running Raspberry Pi OS **Bookworm or later** (Python 3.11+).
- **Ethernet if you can.** On these Pis Wi-Fi and Bluetooth share one radio and
  disturb each other. The installer turns Wi-Fi power saving off if you do use
  Wi-Fi (immediately with `iw`, and permanently through NetworkManager).
- A proper power supply. Undervoltage shows up as flaky Bluetooth; check with
  `vcgencmd get_throttled` (want `throttled=0x0`).
- Optional: a USB Bluetooth dongle with an external antenna if the range test
  is poor. Set `adapter = "hci1"` in the config.

## 1. Install

On the Pi, copy this folder over (e.g. `scp -r` or `git clone`), then:

```bash
cd BBQ
sudo ./deploy/install.sh
```

The installer:
- installs Python and BlueZ and unblocks Bluetooth
- creates a `bbq` system user
- copies the code to `/opt/bbq`
- writes `/etc/bbq/config.toml` with a random ntfy topic. The file is only
  readable by the administrator (it holds your topic), so use `sudo`:
  `sudo nano /etc/bbq/config.toml` to edit, then `sudo systemctl restart bbq`
- enables the `bbq` systemd service

Re-run it any time to update. It keeps your config and history.

## 2. Check the range from where the Pi will sit

Power the thermometer on, **close BBQ Go**, then:

```bash
sudo systemctl stop bbq
/opt/bbq/.venv/bin/python /opt/bbq/scan/scan.py --duration 120 --csv ~/spot1.csv
sudo systemctl start bbq
```

It prints the average signal of the thermometer (not of your phone or other
devices) and the address to put in the config:

| Average RSSI | Verdict |
|---|---|
| ≥ −80 dBm | Excellent, leave the Pi there |
| −80 to −88 | Good, the odd missed packet |
| −88 to −93 | Marginal: move closer or add a USB dongle with an antenna |
| < −93 | Poor: move the Pi or use a dongle near the window facing the grill |

Switch on **all** your thermometers before scanning: scan.py gives a verdict
for each one.

### Register your thermometers

The Pi only uses thermometers you have **registered**, so a neighbour's
Inkbird at a cook-out is never picked up. Unregistered ones nearby are ignored
(no cook, no alerts, nothing recorded) and only listed in Settings.

- **On the page (easiest):** Settings → Thermometers lists the ones nearby with
  their signal strength. Tap **Add** and give it a name. The strongest signal
  is usually the one next to the Pi; to be sure, switch yours off and on and
  see which one disappears. You can rename or remove them there later; a
  removed thermometer keeps its history.
- **On a fresh install** with nothing registered, the first thermometer heard
  is registered automatically as "Thermometer". After that, nothing is added
  without you.
- **Or in the config file** (these can't be removed from the page): paste the
  block scan.py prints into `/etc/bbq/config.toml` with names you'll recognise:

```toml
[[thermometers]]
name = "Smoker"
address = "AA:BB:CC:DD:EE:FF"

[[thermometers]]
name = "Kettle"
address = "11:22:33:44:55:66"
```

then `sudo systemctl restart bbq`. Up to 8 thermometers.

**Each thermometer is independent:**
- it has its own cook, which starts when its probes are plugged in
- it has its own End cook, its own lost-contact alert and its own history
  entries
- its probes have their own names and settings

With more than one thermometer, notifications say which one, e.g.
"Kettle · Chicken reached 75 °C". All of them share one Bluetooth adapter and
use the same placement advice. Presets are shared by all thermometers.

## 3. Phone notifications (ntfy)

1. Install **ntfy** from the App Store.
2. Subscribe to the topic printed by the installer on server
   `https://ntfy.sh`. To see it again: `sudo grep '^topic' /etc/bbq/config.toml`.
   **The topic name is the password:** anyone who knows it can read and post.
3. iPhone **Settings → Notifications → ntfy**: allow notifications and
   **Time Sensitive Notifications**. If you use Focus modes, allow ntfy there.
4. On the web page, **Settings → Notifications → Send test notification**.
5. The buttons on alerts (Acknowledge, Snooze) call the Pi at `public_url`.
   The installer sets it to `http://<hostname>.local:8080`, which works on
   your home Wi-Fi; for away from home, see Tailscale below.

| Alert | Priority | Buttons |
|---|---|---|
| Probe reached target | 5, repeats every 2 min (max 15) | Acknowledge · Snooze 5 min · Open |
| Heads-up: about 15 min before a target (estimate) | 4, once | Open |
| Probe dropping: 5 °C below its 10-min peak for 2 min | 4, once per drop | Open |
| Lost contact for 5 min during a cook | 5, once | End cook · Open |
| Range probe outside its range for 2+ min | 4, once per excursion | Open |
| Range probe back in range | 3 | n/a |
| Contact restored | 3 | n/a |

A target alert stops repeating when you tap **Acknowledge** or the probe
drops 2 °C below the target. **Snooze** pauses it for 5 minutes, after which it
repeats only if the probe is still at or above the target.

**Heads-up** uses the "ready at" estimate (below) and only fires while the
probe is actually rising, so a stall doesn't trigger it.

**Drop alerts** are on by default for every Target and Range probe and can be
changed or turned off per probe. They catch a dying fire, a lid left open or
a probe slipping out of the meat. To avoid false alarms they stay quiet:
- for a lid opening shorter than 2 minutes
- once a Target probe has reached its target (resting meat cools on purpose)
- while a Range probe is below its minimum (the range alert covers that)
- for unplugged probes and the thermometer's start-up readings

All the timings above can be changed on the page in **Settings → Alerts**
(saved on the Pi) or in `config.toml`.

## 4. Remote access (Tailscale)

So the web page and the notification buttons work away from home:

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

Install Tailscale on the iPhone with the same account. Then set `public_url`
in `/etc/bbq/config.toml` (`sudo nano`) to the Pi's Tailscale name, for
example `http://raspberrypi:8080` (MagicDNS), and `sudo systemctl restart bbq`.
The `.local` name only works at home, so with Tailscale use the Tailscale name. In the
Tailscale admin console, consider **Disable key expiry** for the Pi so it does
not drop off mid-cook.

There is no login on the web page: anyone on your home network or your
tailnet can change targets. Two guards stop other websites from driving it
through your browser:
- changes need an `X-BBQ: 1` header
- the server only answers to names it knows (IP addresses, `localhost`, the
  Pi's hostname and `.local`, the `public_url` host, its `.ts.net` name)

If you open the page under any other name, add it to `[web] allowed_hosts`.

## 5. Optional: alarm if the Pi itself dies

The Pi cannot tell you it has crashed. At [healthchecks.io](https://healthchecks.io)
create a check with **period 1 minute, grace 2–3 minutes**, connect it to
your phone (ntfy, e-mail…), create a **read-write API key** for the project,
and fill in `[healthchecks] ping_url` and `api_key`. The Pi pings the check
only during a cook and pauses it when the cook ends. Without the API key
the check cannot be paused, so it would alert you after every cook.

## Using it

- Open `http://<hostname>.local:8080` on your phone (e.g.
  `http://raspberrypi.local:8080`; the bare `http://raspberrypi:8080` may work
  on a laptop but usually not on an iPhone, and the IP address also works).
  **Share → Add to Home Screen** for an
  app-like icon without browser bars. The page has three sections: **Cook**
  (live), **History** and **Settings**. The coloured bar at the top always
  says whether anything needs you.
- **The Cook page fits one screen** on a phone, laptop, tablet or TV: the
  selected probe (temperature, target, to go, ready at), all four probes, and
  the chart. Tap a probe to select it.
- **Full screen:** the button in the top bar hides the navigation so the
  readings use the whole screen, handy on a tablet next to the grill. On
  iPhone, Safari can't do this for web pages; use Add to Home Screen instead.
  Set the tablet's auto-lock to Never: browsers only let a page keep the
  screen awake over https, and the Pi's page is plain http.
- **A cook starts by itself** when a probe is plugged in and the thermometer
  is on.
- **Set up each probe** with **Set up** on the selected probe (or in
  Settings → Probes): give it a name (e.g. "Grill",
  "Brisket") and choose what it watches:
  - **Target**: alert when it reaches a temperature, e.g. the meat at 70 °C.
  - **Range**: alert if it stays outside a range for 2 minutes, e.g. the grill
    between 100 and 150 °C. A minimum only or a maximum only also works.
  - **Off**: just show and record it.

  Names and settings are remembered between cooks.
- **Presets** save settings you reuse, e.g. "Chicken: 75 °C" or
  "BBQ smoke: 100–150 °C". Tap a preset on a probe to apply it; by default
  the probe is renamed after the preset too. You can create, edit, rename,
  duplicate and delete presets on the page; they are stored on the Pi, so
  every phone and laptop sees the same list. Applying a preset copies its
  values: editing the preset later does not change a cook already running.
  Starter presets on a fresh install:
  - Chicken 75 °C: the UK Food Standards Agency's single-reading figure (75 °C
    for 30 s, or 70 °C held for 2 min; the Pi alerts on reaching a
    temperature and cannot time the hold)
  - Meat 70 °C
  - BBQ smoke 100–150 °C
- **End cook** when you're done. Until then, losing contact for 5 minutes
  alerts you. That's deliberate: switching the thermometer off mid-cook
  without ending the cook alerts you too, and the alert has an **End cook**
  button. If you forget, the cook ends by itself after 2 hours of silence.
- After **End cook**, a new cook only starts automatically once the
  thermometer has been off or out of range for 30 minutes. Leaving it on
  while the meat rests won't re-arm the alerts. **Start cook** overrides this.
  A restart of the Pi clears this waiting period.
- **If the Pi restarts mid-cook** (crash, power blip, config change), the cook
  carries on and acknowledged alerts stay acknowledged. If the Pi was off for
  more than 2 hours (e.g. a power cut), the old cook is ended as "stale"
  instead of paging you.
- **Ready at:** for Target probes the page estimates when the target will be
  reached, from the average rise over the last 20 minutes (a best-fit line,
  so one noisy reading doesn't throw it). It appears after 5 minutes of data,
  disappears when the temperature isn't rising, and is only an estimate: big
  cuts like brisket stall around 65–75 °C, and the estimate then moves later.
- **History:** every cook with its thermometer, duration, highest temperature
  per probe and how long each target took. Give a cook a name and notes
  ("Brisket 5 kg, oak, wrapped at 70 °C"), view its chart and events, download
  its CSV, or delete it. Finished cooks are kept 365 days.

All settings are in `/etc/bbq/config.toml`; see `config.example.toml` for
every option and its default.

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| "No signal" on the page, scan.py sees nothing | BBQ Go is connected: close it. Thermometer off. Bluetooth blocked: `rfkill list`, `bluetoothctl show` |
| Red banner "Bluetooth isn't working on the Pi" | The Pi's Bluetooth is blocked, off or its service is down. `sudo rfkill unblock bluetooth`, then `sudo systemctl restart bluetooth`. The banner shows the exact error and clears by itself once Bluetooth is back |
| Page says "Waiting for your thermometer" | No registered thermometer has been heard yet: switch it on and close BBQ Go. With none registered, the first one heard is added automatically |
| Gaps in the chart | Weak signal (re-run scan.py), Wi-Fi/Bluetooth coexistence (use Ethernet), undervoltage (`vcgencmd get_throttled`) |
| "Phone notifications failing" banner | Pi has no internet, or ntfy.sh rate limit (250 messages/day per IP on the free tier). See `journalctl -u bbq` |
| Notification buttons do nothing | Phone can't reach `public_url`: at home use `http://<hostname>.local:8080`; away, Tailscale must be on and `public_url` must be the Tailscale name. Use the web page instead |
| Page works on the laptop but not the iPhone | Use `http://<hostname>.local:8080` or the IP address; iPhones don't resolve the bare name |
| "Permission denied" reading the config | Use `sudo`: the file holds your private topic |
| Alerts arrive silently | Phone on mute (see limits); Time Sensitive not allowed for ntfy |
| Wrong thermometer (neighbour's) | Remove it in Settings → Thermometers and add yours; unregistered ones are ignored |
| My new thermometer doesn't show up | It isn't registered yet: Settings → Thermometers → Add |
| A thermometer shows "No signal" but the others work | Its battery, its distance, or BBQ Go connected to that one |
| A probe shows a small negative value when unplugged | See "Open questions" below |
| Page shows "unknown host name" | You opened it under a name the Pi doesn't know: add it to `[web] allowed_hosts` |
| Service won't start | `journalctl -u bbq -n 50`; config errors are reported by key name |

## Open questions to check with the real device

These could not be verified without your hardware:

1. ~~**Unplugged probes.**~~ Settled on a real IBT-4XS: an empty socket
   reports `0xFFF6` (−1.0 °C), as the Theengs decoder expects. Both `0xFFF6`
   and `0xFFFF` now mean "unplugged". Other sub-zero readings are kept, so a
   probe in a cold smoker still works; only an exact −1.0 °C reading is read
   as "unplugged".
2. **°F display.** Readings are assumed to be broadcast in °C even when the
   display shows °F (inkbird-ble assumes the same).
3. **BBQ Go blocking.** Confirm the Pi loses the signal while the app is
   connected and regains it when you close the app.
4. **Notification buttons in the background.** Whether iOS runs ntfy's
   buttons without opening the app.
5. **Ready-at accuracy and drop-alert defaults** (5 °C below the 10-min peak
   for 2 min) on a real cook with your grill. Both can be tuned in
   Settings → Alerts.
6. **The new page on a real iPhone/iPad:** layout, Home Screen icon and the
   full-screen button were only tested in Chrome with phone and tablet sizes.
   Very small iPhones (320×568) scroll slightly with 3 thermometers and alerts.
7. **Real ntfy delivery** to your phone (test notification).

Known limits: the screen can't be kept awake over plain http (set auto-lock
to Never while cooking); with an alert active its title shows in both the
status bar and the alert card.

## Development

```bash
uv venv .venv && uv pip install -p .venv -e '.[test]'
.venv/bin/python -m pytest
.venv/bin/python -m bbq --simulate --db ./dev.db --port 8080   # fake cook, 60x speed
.venv/bin/python -m bbq --simulate --devices 3 --db ./dev3.db   # three thermometers + a neighbour's
.venv/bin/python -m bbq --replay spot1.csv --db ./dev.db       # replay a scan.py capture
```

## File map

```
bbq/decoder.py        IBT-4XS advertisement decoder
bbq/sources.py        Bluetooth scanner, CSV replay, simulator
bbq/gateway.py        routes frames to thermometers; notifications, presets, healthchecks
bbq/device.py         one thermometer: its cook, alerts, probe names, readings
bbq/cook.py           when a cook starts / ends
bbq/alerts.py         alert rules (target, range, lost contact)
bbq/presets.py        saved probe settings (create/edit/duplicate/delete)
bbq/trend.py          rise rate and "ready at" estimate
bbq/settings.py       alert timings editable on the page
bbq/notify.py         ntfy push + healthchecks.io pings
bbq/store.py          SQLite history
bbq/web.py            HTTP API + server-sent events
bbq/static/           web page: index.html, style.css, app.js (helpers),
                      ui.js (Cook view, full screen), chart.js, pages.js (History, Settings)
docs/HOW-IT-WORKS.md  how it works inside
bbq/config.py         config.toml loading
scan/scan.py          range test / capture tool
deploy/               install.sh + systemd unit
config.example.toml   every setting with its default
archive/ha-esp32/     the old ESP32 + Home Assistant design (not maintained)
tests/                pytest suite
```
