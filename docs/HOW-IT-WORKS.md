# How it works

This explains what happens inside the Pi, from the thermometer's radio
broadcast to the alert on your phone. For installing and everyday use, see the
[README](../README.md). "IBT-4X" below means the IBT-4XS and IBT-4XC, which use
the same broadcast.

```
IBT-4X  ──BLE broadcast──► sources.py ──► decoder.py ──► gateway.py ──► device.py (one per thermometer)
                           (scanner)      (bytes→°C)     (routing,        ├─ cook.py    cook start / end
                                                          registration)   ├─ trend.py   rise rate, ready at
                                                                          ├─ alerts.py  rules → notices
                                                                          └─ store.py   SQLite history
                                                                                 │
                         notify.py ◄── notices ──┘        web.py ──► page in bbq/static/
                         (ntfy, healthchecks)              (API + live stream every 1 s)
```

Everything runs in one Python process (the `bbq` systemd service) on one
asyncio loop. Two things drive it:
- **each radio frame** that arrives (about 5 per second per thermometer)
- **a 1-second tick** that checks timers: lost contact, alert repeats, drop
  alerts, the auto-end of a cook, and writing history to the SD card

## 1. Listening to the thermometer

The IBT-4XS and IBT-4XC broadcast their four probe readings openly, several times a second,
to anything listening. The Pi never connects to it or pairs with it, and
changes nothing on it. It only listens (passive BLE scanning with BlueZ via
`bleak`, in `sources.py`).

**Frame format** (`decoder.py`). Each broadcast carries 18 bytes of
"manufacturer data":

| Bytes | Content |
|---|---|
| 0–3 | always zero (this keeps other Inkbird sensors out) |
| 4–9 | the thermometer's MAC address |
| 10–17 | four probe readings, signed 16-bit little-endian, in tenths of °C |

- An empty socket reads `0xFFF6` (−1.0 °C, confirmed on a real unit) or
  `0xFFFF`. Both mean "unplugged".
- Readings outside −50 … 500 °C are treated as corrupt and dropped.
- **There is no battery level.** It isn't in the broadcast, and reading it
  would need a connection, which would stop the broadcasts and lock out BBQ Go.

**Start-up noise** (`device.py`). When the thermometer switches on, it first
sends a few frames of all zeros, then about 2 seconds of 301.0 °C (its
"above range" value) on the probes. Both are filtered out:
- all-zero frames are always ignored
- 301.0 is ignored for the first 10 seconds after the thermometer appears
- 301.0 never counts towards the rise rate or the drop-alert peak

## 2. Which thermometers are used (registration)

Only **registered** thermometers are used (`gateway.py`). Registered means
either:
- listed under `[[thermometers]]` in `/etc/bbq/config.toml` (can't be removed
  from the page), or
- added on the page in Settings → Thermometers (saved on the Pi)

Any other thermometer nearby, such as a neighbour's, is ignored: no cook, no
alerts, nothing recorded. It's only listed under "Nearby, not added" with its
signal strength, and dropped from that list once it hasn't been heard for a
while.

On a fresh install with nothing registered, the first thermometer heard is
registered automatically as "Thermometer". After that, nothing is ever added
without you. Up to 8 thermometers.

Each thermometer is fully independent, with its own cook, alerts, probe names
and history.

## 3. Cooks (`cook.py`)

A **cook** is one session on one thermometer; history and alerts belong to it.

- **Start:** automatically on the first frame with a probe plugged in, or with
  **Start cook** on the page.
- **End:** with **End cook**, or automatically after 2 hours without any data.
- **Lost contact:** 5 minutes without data during a cook sends an alert
  (thermometer off, flat battery, out of range, or BBQ Go connected).
- **After End cook**, a new cook only starts by itself once the thermometer
  has been silent for 30 minutes. Leaving it on while the meat rests doesn't
  start a new cook and re-arm the alerts. This hold is kept across a restart
  of the service (an update) but not across a reboot (a power cut), told apart
  by Linux's boot id: after a reboot the silence can't be measured, and a
  missed cook is worse than an unwanted one.
- **Resume:** for 12 hours after a cook ends it can be reopened
  (`POST /api/devices/{id}/cook/resume`). A cook that started by itself is
  offered for its first hour to be merged into the previous one: its samples
  and events move over and it is deleted (`device.py`, `store.merge_cook`).
- **Restarts:** cooks, acknowledgements and snoozes survive a restart of the
  service or the Pi. If the Pi was off for more than 2 hours, the old cook is
  ended as "stale" instead of paging you.

## 4. Ready-at estimate (`trend.py`)

For a probe in **Target** mode:
1. Take the readings of the last 20 minutes (`trend_window_minutes`).
2. Fit a straight line through them (least squares). Its slope is the average
   rise in °C per minute. Unlike "now minus 20 minutes ago", one noisy reading
   barely moves it.
3. Estimated time = (target − current) ÷ rise.

Rules:
- No estimate with less than 5 minutes of data (`trend_min_minutes`).
- No estimate when the rise is under 0.05 °C/min (flat or falling).
- Unplugging a probe starts its data over, because the old readings were from
  something else.
- If the Pi's clock jumps backwards (it has no battery-backed clock), the
  history is cleared rather than producing a nonsense slope.
- It's an estimate. Large cuts stall around 65–75 °C, and the estimate then
  moves later.

Not shown for Range or Off probes.

## 5. Alerts (`alerts.py`)

| Alert | When | ntfy priority | Repeats |
|---|---|---|---|
| **Target reached** | probe ≥ its target | 5 (max) | every 2 min until Acknowledge, up to 15 times |
| **Out of range** | Range probe outside its range continuously for 2 min (a lid opening doesn't count) | 4 | once, then "back in range" (priority 3) |
| **Heads-up** | about 15 min before the estimated ready time | 4 | once |
| **Dropping** | 5 °C below the highest reading of the last 10 min, for 2 min | 4 | once per drop |
| **Lost contact** | no data for 5 min during a cook | 5 (max) | once, then "data is arriving again" |

Details that prevent false alarms:
- **Target re-arms** only if the probe falls 2 °C below the target
  (`rearm_hysteresis_c`), so a reading hovering on the line doesn't page you
  repeatedly. **Snooze** pauses repeats for 5 minutes.
- **Range "too low"** only arms once the probe has reached its minimum in this
  cook, so a grill that is still heating up doesn't page you (the page shows
  "Heating up"). This is reset at each new cook and kept across a restart.
  "Too high" arms straight away.
- **Heads-up** also requires the probe to be rising right now (over the last
  5 minutes), so a stall after a fast rise doesn't trigger it.
- **Drop alerts** stay quiet:
  - once a Target probe has reached its target (resting meat cools on purpose)
  - while a Range probe is already outside its range (the range alert covers it)
  - for probes set to Off, unplugged probes, stale data and 301 readings
- Drop alerts are on by default for every Target and Range probe. Each probe
  can use the default, its own values, or be turned off.

Notices go to ntfy (`notify.py`) with buttons (Acknowledge, Snooze, Open). The
buttons call the Pi's API, so they only work when your phone can reach the
Pi, at home or through Tailscale. The same actions are on the web page.

## 6. Storage (`store.py`)

One SQLite file, `/var/lib/bbq/bbq.db`.

| Table | Holds |
|---|---|
| `cooks` | one row per cook: thermometer, start, end, end reason, name, notes, probe names |
| `samples` | one row every 5 s per cook: the four probe values and signal strength |
| `events` | target reached, heads-up, drop, range, lost contact, with time and value |
| `settings` | registered thermometers, names, probe settings, presets, alert timings changed on the page |

- To spare the SD card, samples are written in batches every 30 s. A power cut
  loses at most the last 30 s.
- Finished cooks older than 365 days are deleted automatically.
- Deleting a cook on the page removes its samples and events too. A cook in
  progress can't be deleted.

**Settings priority:** a value changed on the page (Settings → Alerts)
overrides `config.toml`. "Reset to default" removes the override.

## 7. The web page

The server (`web.py`, aiohttp) serves the page from `bbq/static/` and a
JSON API. Main routes:

| Route | Purpose |
|---|---|
| `GET /api/state` | everything the Cook view needs |
| `GET /api/events` | the same state pushed every second (Server-Sent Events) |
| `GET /api/cooks`, `/api/cooks/{id}`, `…/samples`, `…/csv` | history |
| `POST/DELETE /api/cooks/{id}` | rename, notes, delete |
| `POST /api/devices/{dev}/probes/{n}` | probe name, mode, target or range, drop alert |
| `…/ack`, `…/snooze` | alert buttons (also used by ntfy) |
| `…/cook/start`, `…/cook/end` | start or end a cook |
| `POST/DELETE /api/devices…` | register, rename, remove thermometers |
| `/api/presets…` | presets |
| `GET/POST /api/settings` | alert timings |
| `POST /api/test-notification` | send a test to your phone |
| `GET /healthz` | liveness check |

**Safety without a login:** anyone on your network or tailnet can use the
page. To stop other websites from driving it through your browser, every change
needs an `X-BBQ: 1` header, and the server only answers to host names it
knows.

**Page files** (no build step, no external downloads, works offline on the
LAN):

| File | Role |
|---|---|
| `index.html` | layout of the three views (Cook, History, Settings) and dialogs |
| `style.css` | light/dark themes and the responsive layout |
| `app.js` | pure helpers: formatting, alert cards, probe status (unit-tested in Node) |
| `ui.js` | live connection, banner, alerts, Cook view, full screen |
| `chart.js` | the SVG chart, target line and dashed "ready at" projection |
| `pages.js` | History and Settings |

**Layout:**
- **Cook fits one screen.** The chart takes whatever height is left.
- **Phone:** one column with a bottom tab bar. Tap the chart's button to open
  it over the whole screen.
- **960 px and wider:** three columns (selected probe, chart, probes and cook
  card).
- **Large screens and 4K:** everything scales up instead of staying small in
  the middle.
- **Below 560 px tall** (a phone held sideways), the page scrolls.

**Full screen:**
- The full-screen button uses the browser's Fullscreen API and hides the
  navigation so the readings get the space.
- **iPhone:** Safari doesn't allow it for web pages, so the button explains
  **Share → Add to Home Screen**, which opens without browser bars.
- **Keeping the screen awake:** the page asks the browser to keep the screen
  on in full screen. Browsers only allow this over https, so on
  `http://<pi>:8080` it is skipped. Set the tablet's auto-lock to Never while
  cooking.

**Updates:** page files are sent with `Cache-Control: no-cache` and a version
number in their URL, so a phone picks up new files after an update.

## 8. Testing

- `tests/`: about 290 pytest tests (decoder, cooks, alerts, trend, store,
  settings, registration, API, config, deploy). Tests fail if the 1-second
  loop hides an exception.
- `--simulate --devices 3`: three fake thermometers plus a neighbour's,
  sped up. Used for the browser tests.
- `--replay capture.csv`: replays a real capture made with `scan/scan.py`.
