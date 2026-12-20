# Phone alerts with ntfy

BBQ Thermometer Gateway sends its alerts ("Brisket reached 93 °C", "Grill too hot") to
your phone through **[ntfy](https://ntfy.sh)**. ntfy is a free, open-source
notification app. **You don't need an account, an email address or a
password.**

This page walks you through it in about 5 minutes. You need the Pi already
installed ([Installation guide](INSTALL.md), steps 1–5).

- [How it works in one minute](#how-it-works-in-one-minute)
- [1. Find your topic](#1-find-your-topic)
- [2. Install the ntfy app](#2-install-the-ntfy-app)
- [3. Subscribe to your topic](#3-subscribe-to-your-topic)
- [4. Allow the alerts through](#4-allow-the-alerts-through)
- [5. Send a test](#5-send-a-test)
- [The alerts you'll get](#the-alerts-youll-get)
- [The Acknowledge and Snooze buttons](#the-acknowledge-and-snooze-buttons)
- [More than one phone, or a computer](#more-than-one-phone-or-a-computer)
- [Change your topic](#change-your-topic)
- [Troubleshooting](#troubleshooting)
- [Advanced: your own ntfy server or a reserved topic](#advanced-your-own-ntfy-server-or-a-reserved-topic)

## How it works in one minute

```
 Raspberry Pi  ──►  ntfy.sh (free service on the internet)  ──►  ntfy app on your phone
```

- The Pi sends each alert to the ntfy.sh service under a name called a
  **topic**, e.g. `bbq-3f9a1c0d8e7b6a5f4d3c`.
- Your phone's ntfy app **subscribes** to that topic and shows every alert sent
  to it, wherever you are: on Wi-Fi or mobile data.
- The installer made up a long, random topic for you. **The topic works like
  a password**: anyone who knows it can see your alerts, so don't post it
  online.

## 1. Find your topic

The installer printed it at the end, on the line `ntfy topic:`. If you
didn't write it down, connect to the Pi from your computer (as in
[install step 4](INSTALL.md#4-connect-to-the-pi-from-your-computer)) and run:

```bash
sudo grep '^topic' /etc/bbq/config.toml
```

**You should see** something like:

```
topic = "bbq-3f9a1c0d8e7b6a5f4d3c"
```

Your topic is the part between the quotes: `bbq-3f9a1c0d8e7b6a5f4d3c`.

> [!TIP]
> To avoid typing it on your phone, copy it on your computer and send it to
> yourself (a note, an email to yourself, AirDrop), then paste it in step 3.

<details>
<summary>The line says <code>topic = ""</code> (empty)?</summary>

Then alerts are switched off. Pick a topic: `bbq-` followed by at least 15
random letters and digits (only letters, digits, `-` and `_`, up to 64
characters). Then edit the settings file:

```bash
sudo nano /etc/bbq/config.toml
```

Put your topic between the quotes on the `topic = ""` line in the `[ntfy]`
section. Save with <kbd>Ctrl</kbd>+<kbd>O</kbd>, Enter, then exit with
<kbd>Ctrl</kbd>+<kbd>X</kbd>, and restart:

```bash
sudo systemctl restart bbq
```

</details>

## 2. Install the ntfy app

| iPhone / iPad | Android |
|---|---|
| [**ntfy** on the App Store](https://apps.apple.com/app/ntfy/id1625396347) | [**ntfy** on Google Play](https://play.google.com/store/apps/details?id=io.heckel.ntfy) (or [F-Droid](https://f-droid.org/packages/io.heckel.ntfy/)) |

It's free and made by the ntfy project. Open it once after installing.

## 3. Subscribe to your topic

1. In the ntfy app, tap **+** (top right on iPhone, bottom right on Android).
2. In **Topic name**, type or paste your topic, e.g.
   `bbq-3f9a1c0d8e7b6a5f4d3c`. It must match exactly.
3. **Leave "Use another server" off.** BBQ Thermometer Gateway uses the standard ntfy.sh
   server.
4. **Android only:** tick **Instant delivery** if you see it. Alerts then
   arrive straight away, even when the phone is asleep.
5. Tap **Subscribe**.

**You should see:** your topic in the app's list. It's empty until the first
alert.

## 4. Allow the alerts through

So you hear a "meat is ready" alert even with the phone in your pocket:

**iPhone / iPad**

1. When ntfy asks to send notifications, tap **Allow**.
2. In the iPhone **Settings → Notifications → ntfy**, turn on **Allow
   Notifications**, **Sounds**, and **Time Sensitive Notifications**.
3. If you use **Focus** (Do Not Disturb, Sleep…): Settings → Focus → each
   focus → **Apps** → add **ntfy**. Or leave Time Sensitive on, which most
   Focus modes let through.

> [!WARNING]
> **The silent switch wins.** With the iPhone on silent, alerts arrive
> without sound. That's why "ready" alerts repeat every 2 minutes until you
> tap **Acknowledge**.

**Android**

1. When ntfy asks to send notifications, tap **Allow**.
2. In the ntfy app, open your topic → ⋮ menu → **Settings** (or the app's
   main **Settings**) to choose the sound and vibration for each priority.
   Urgent alerts use **max priority**, which pops up on screen and vibrates
   long.
3. In the phone's **Settings → Apps → ntfy → Battery**, choose
   **Unrestricted** (wording varies by phone). Otherwise the phone may delay
   alerts to save battery.

## 5. Send a test

On the BBQ page, go to **Settings → Notifications** and tap **Send test
notification**.

**You should see:** a notification titled **BBQ gateway test** on your phone
within a few seconds. If not, see [Troubleshooting](#troubleshooting).

The same card on the page says whether phone alerts are set up and if the
last one failed.

## The alerts you'll get

| Alert | Example | Priority | How often |
|---|---|---|---|
| **Ready** | "Brisket reached 93 °C" | Max (5) | Repeats every 2 min until you acknowledge (up to 15 times) |
| **Lost contact** | "Lost contact with Smoker" | Max (5) | Once |
| **Nearly ready** | "Brisket about 15 min from 93 °C" | High (4) | Once |
| **Dropping** | "Grill dropping: 98 °C" | High (4) | Once per drop |
| **Out of range** | "Grill too hot: 162 °C" | High (4) | Once, until it's back in range |
| Back in range | "Grill back in range: 130 °C" | Normal (3) | Once |

Alerts only come **during a cook**, and say which thermometer when you have
more than one ("Smoker · Brisket reached 93 °C"). Temperatures use the unit
chosen in **Settings → Units** (°C or °F). All timings can be changed in
**Settings → Alerts and timings**.

Tapping a notification opens the BBQ page.

## The Acknowledge and Snooze buttons

A "Ready" alert has buttons right in the notification (long-press it on
iPhone, expand it on Android):

- **Acknowledge** — "I've seen it": stops the reminders.
- **Snooze 5 min** — quiet for 5 minutes, then reminds you again if it's
  still at the target.
- **Open** — opens the BBQ page.

The buttons talk **directly to your Pi**, so they work when your phone can
reach it:

- **At home on Wi-Fi:** they work as installed.
- **Away from home:** set up [Tailscale](INSTALL.md#away-from-home-tailscale).
  Without it, the alert still arrives, but the buttons can't reach the Pi;
  use the same buttons on the page once you're home, or let the reminders run
  out.

## More than one phone, or a computer

- **Family or friends:** install ntfy on each phone and subscribe to the
  **same topic**. Everyone gets every alert.
- **A computer:** open **[ntfy.sh/app](https://ntfy.sh/app)** in your browser,
  click **Subscribe to topic**, enter your topic and allow browser
  notifications. Alerts show while that browser is open.

## Change your topic

If your topic got shared by mistake, or you want a new one:

1. Connect to the Pi and open the settings file:

   ```bash
   sudo nano /etc/bbq/config.toml
   ```

2. In the `[ntfy]` section, change the `topic = "…"` value (letters, digits,
   `-` and `_`, up to 64 characters; make it long and random).
3. Save (<kbd>Ctrl</kbd>+<kbd>O</kbd>, Enter, <kbd>Ctrl</kbd>+<kbd>X</kbd>) and
   restart: `sudo systemctl restart bbq`.
4. In the ntfy app, unsubscribe from the old topic and subscribe to the new
   one.

## Troubleshooting

| Problem | What to do |
|---|---|
| Test notification never arrives | Check the topic in the app matches the Pi's **exactly** (no space, same letters). Is the Pi on the internet? Try `ping -c 3 ntfy.sh` on the Pi |
| The page says "Not set up" under Notifications | The topic is empty: see [step 1](#1-find-your-topic) |
| Red banner "Phone notifications are failing" | The Pi can't reach ntfy.sh (no internet), or the free daily limit is used up (250 messages per day per home connection, far more than a cook needs). Details: `journalctl -u bbq -n 50` on the Pi |
| Alerts arrive late | Android: turn on **Instant delivery** for the subscription and set ntfy's battery use to **Unrestricted**. iPhone: make sure Background App Refresh is on for ntfy |
| Alerts arrive without sound | iPhone on silent, or Time Sensitive / Sounds off for ntfy. Android: check the sound for max and high priority in ntfy's settings |
| Acknowledge / Snooze do nothing | Your phone can't reach the Pi: be on home Wi-Fi, or use [Tailscale](INSTALL.md#away-from-home-tailscale). The address the buttons use is `public_url` in the `[web]` section of the config |
| Someone else's alerts show up | Your topic isn't private enough: [change it](#change-your-topic) to a long random one |

## Advanced: your own ntfy server or a reserved topic

Everything about ntfy is in the `[ntfy]` section of `/etc/bbq/config.toml`:

```toml
[ntfy]
server = "https://ntfy.sh"   # or your own ntfy server, e.g. "https://ntfy.example.com"
topic = "bbq-3f9a1c0d8e7b6a5f4d3c"
token = ""                   # access token, for a protected topic
```

- **Your own ntfy server:** set `server` to its address, and in the app turn
  on **Use another server** with the same address when subscribing.
- **A reserved, password-protected topic** (ntfy.sh paid plans or your own
  server): create an **access token** in your ntfy account and put it in
  `token`. The Pi sends it with every alert.

Restart after any change: `sudo systemctl restart bbq`.
