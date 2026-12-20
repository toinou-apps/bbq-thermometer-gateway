# Installation guide

This guide takes you from a Raspberry Pi in its box to live grill temperatures
on your phone. No Linux experience needed: you copy and paste a few lines, and
each step tells you what you should see.

**Time:** about 30 minutes, most of it waiting.

- [1. What to buy](#1-what-to-buy)
- [2. Put Raspberry Pi OS on the SD card](#2-put-raspberry-pi-os-on-the-sd-card)
- [3. Start the Pi](#3-start-the-pi)
- [4. Connect to the Pi from your computer](#4-connect-to-the-pi-from-your-computer)
- [5. Install BBQ Thermometer Gateway](#5-install-bbq-thermometer-gateway)
- [6. Open the page on your phone](#6-open-the-page-on-your-phone)
- [7. Add your thermometer](#7-add-your-thermometer)
- [8. Get alerts on your phone](#8-get-alerts-on-your-phone) (full guide: [Phone alerts](NOTIFICATIONS.md))
- [9. Optional extras](#9-optional-extras)
- [10. Updating and uninstalling](#10-updating-and-uninstalling)
- [Troubleshooting](#troubleshooting)

---

## 1. What to buy

### The thermometer

| Model | Status |
|---|---|
| Inkbird **IBT-4XS** | ✅ Tested on a real unit |
| Inkbird **IBT-4XC** | Expected to work: same broadcast format. [Reports welcome](https://github.com/toinou-apps/bbq-thermometer-gateway/issues) |
| Other Inkbird models | ❌ Not supported. The Pi only understands the four-probe IBT-4X broadcast |

### The Raspberry Pi

The Pi must run Linux and have Bluetooth. Any of these work:

| Model | Works? | Cost | Notes |
|---|---|---|---|
| **Raspberry Pi 4** (2 GB is plenty) | ✅ Recommended | $$ | Has an Ethernet socket. Best all-rounder |
| **Raspberry Pi 5** (2 GB is plenty) | ✅ Recommended | $$$ | What BBQ Thermometer Gateway was built on. Fastest, but more than you need |
| **Raspberry Pi Zero 2 W** | ✅ Cheapest | $ | Tiny and cheap. Wi-Fi only (no Ethernet socket); installing takes longer |
| **Raspberry Pi 3 B / 3 B+** | ✅ Works | $$ | Good use for an old Pi you have in a drawer |
| Raspberry Pi 400 / 500 (keyboard Pi) | ✅ Works | $$ | Fine, if that's what you have |
| Raspberry Pi Zero W (the original, not "2") | ⚠️ Not recommended | $ | Works in theory but very slow |
| Raspberry Pi 1, 2, Zero (no W) | ❌ No | | No built-in Bluetooth |
| **Raspberry Pi Pico, Pico W, Pico 2 W** | ❌ No | | The Pico is a microcontroller, not a computer: it can't run Linux or this app |

> [!TIP]
> **Not sure? Buy a Raspberry Pi 4 (2 GB) or a Raspberry Pi Zero 2 W.**
> If you already have a Pi 3, 4 or 5, use it.

### Also needed

- **A microSD card**, 16 GB or more (a good brand: SanDisk, Samsung, Kingston).
- **The official power supply** for your Pi model. A weak phone charger causes
  flaky Bluetooth.
- **A case** (any).
- **A computer** (Mac, Windows or Linux) with an SD card reader, used once
  for setup.
- Optional: **an Ethernet cable** to your router. On the Pi, Wi-Fi and
  Bluetooth share one radio, so a cable gives the most reliable readings.
  Wi-Fi works fine too.

**Where to put it:** indoors, as close to the grill as you can, ideally by a
window facing it. Bluetooth reaches about 10–30 m through a wall or window.

## 2. Put Raspberry Pi OS on the SD card

1. On your computer, download and install **Raspberry Pi Imager** from
   [raspberrypi.com/software](https://www.raspberrypi.com/software/).
2. Put the microSD card in your computer and open Raspberry Pi Imager.
3. **Device:** choose your Pi model.
4. **Operating system:** choose **Raspberry Pi OS (other)** →
   **Raspberry Pi OS Lite (64-bit)**. ("Lite" has no desktop, which is all
   we need.) On a Pi Zero W (original), pick the 32-bit Lite version.
5. **Storage:** choose your SD card. Double-check it's the card and not
   another drive: it will be erased.
6. When asked whether to **customise the settings**, say **yes / Edit
   settings** and fill in:

   | Setting | What to enter |
   |---|---|
   | Hostname | `bbq` (the Pi will be at `bbq.local`) |
   | Username and password | Choose your own, e.g. `pi` and a password. **Write them down** |
   | Wi-Fi | Your Wi-Fi name and password, and your country (skip if you use a cable) |
   | Time zone / keyboard | Yours |
   | **SSH** (on the *Services* or *Remote access* tab) | **Enable SSH**, **use password authentication** |

7. Save, then **Write** (or **Next**), and confirm. Writing takes a few
   minutes.

**You should see:** "Write successful". Take the card out.

## 3. Start the Pi

1. Put the SD card in the Pi, plug in the Ethernet cable if you use one, then
   plug in the power.
2. **Wait 3 minutes.** The first start takes longer than usual.

**Check it's on your network:** on your computer, open a terminal (see the
next step) and type:

```bash
ping bbq.local
```

**You should see:** lines like `64 bytes from 192.168.1.42`. Press
<kbd>Ctrl</kbd>+<kbd>C</kbd> to stop. If it says *cannot resolve*, wait two
more minutes and try again; see [Troubleshooting](#troubleshooting) if it
still fails.

## 4. Connect to the Pi from your computer

You'll type commands on the Pi from your computer, over the network ("SSH").

1. **Open a terminal:**
   - **Mac:** open **Terminal** (press <kbd>Cmd</kbd>+<kbd>Space</kbd>, type
     *Terminal*, press Enter).
   - **Windows:** open **PowerShell** (Start menu, type *PowerShell*, press Enter).
2. Type this, replacing `pi` with the username you chose in step 2:

   ```bash
   ssh pi@bbq.local
   ```

3. The first time, it asks *Are you sure you want to continue connecting?*:
   type `yes` and press Enter.
4. Type your Pi password and press Enter. **Nothing appears while you type
   the password**: that's normal.

**You should see:** a prompt like `pi@bbq:~ $`. You're now typing on the Pi.

## 5. Install BBQ Thermometer Gateway

Copy and paste this whole block into the terminal and press Enter:

```bash
sudo apt update && sudo apt install -y git
git clone https://github.com/toinou-apps/bbq-thermometer-gateway.git
cd bbq-thermometer-gateway
sudo ./deploy/install.sh
```

It installs everything and starts the service. This takes 2–5 minutes on a
Pi 4 or 5, and up to 15 minutes on a Pi Zero 2 W.

**You should see**, at the end:

```
Done. The gateway is running.
  Web page:     http://bbq.local:8080  (or http://192.168.1.42:8080)
  ntfy topic:   bbq-3f9a…
  Config:       sudo nano /etc/bbq/config.toml  (then: sudo systemctl restart bbq)
  Logs:         journalctl -u bbq -f
```

**Write down the web page address, the number address in brackets, and the
ntfy topic.** You'll need them in the next steps.

<details>
<summary>What the installer does</summary>

- installs Python and the Bluetooth software and switches Bluetooth on
- creates a `bbq` service user and copies the app to `/opt/bbq`
- writes the settings file `/etc/bbq/config.toml` with a random, private
  ntfy topic for your alerts
- turns off Wi-Fi power saving, which otherwise drops Bluetooth readings
- starts the `bbq` service, and makes it start by itself every time the Pi
  is switched on

</details>

You can close the terminal now. The Pi runs on its own from here: just leave
it plugged in.

## 6. Open the page on your phone

1. Make sure your phone is on the **same Wi-Fi** as the Pi.
2. Open **`http://bbq.local:8080`** in Safari or Chrome.
   If it doesn't open (some Android phones), use the number address from
   step 5, e.g. `http://192.168.1.42:8080`.
3. **Add it to your home screen** so it opens like an app:
   - **iPhone/iPad:** Share button → **Add to Home Screen**.
   - **Android (Chrome):** ⋮ menu → **Add to Home screen**.

**You should see:** the page with a status bar saying *Waiting for your
thermometer*.

## 7. Add your thermometer

1. **Close the Inkbird BBQ Go app** on every phone (swipe it away). While
   BBQ Go is connected, the thermometer stops broadcasting to the Pi.
2. Switch on the thermometer.
3. Within a few seconds:
   - **First thermometer ever:** it is added automatically, named
     "Thermometer". Rename it in **Settings → Thermometers**.
   - **Later ones:** go to **Settings → Thermometers**. Under
     *Nearby, not added* tap **Add** and give it a name (e.g. "Smoker").

The Pi only uses thermometers you've added, so a neighbour's Inkbird is
never picked up. If you see more than one nearby, the one with the strongest
signal is usually yours; to be sure, switch yours off and see which one
disappears.

**You should see:** your thermometer at the top of the Cook page. Plug in a
probe and a cook starts by itself. See the **[User guide](USER-GUIDE.md)**
for how to use it.

## 8. Get alerts on your phone

Alerts ("Pork shoulder reached 93 °C") are sent with
[ntfy](https://ntfy.sh), a free app. No account needed. In short:

1. **Install ntfy**: [App Store](https://apps.apple.com/app/ntfy/id1625396347)
   (iPhone) or [Google Play](https://play.google.com/store/apps/details?id=io.heckel.ntfy)
   (Android).
2. Tap **+**, type your **ntfy topic** from step 5 (e.g. `bbq-3f9a…`), leave
   the server as ntfy.sh, and tap **Subscribe**.
3. Allow notifications (on iPhone also **Time Sensitive Notifications**).
4. **Test it:** on the BBQ page, **Settings → Alerts → Send test
   notification**.

**You should see:** a test notification on your phone within a few seconds.

**The full, step-by-step version** (finding a lost topic, iPhone and Android
settings so you never miss an alert, the Acknowledge and Snooze buttons,
family phones, troubleshooting) is in the
**[Phone alerts guide](NOTIFICATIONS.md)**.

## 9. Optional extras

### Check the Bluetooth range

If readings drop out, test the signal where the Pi stands. Switch on your
thermometers, close BBQ Go, connect to the Pi (step 4), then:

```bash
sudo systemctl stop bbq
/opt/bbq/.venv/bin/python /opt/bbq/scan/scan.py --duration 120
sudo systemctl start bbq
```

After two minutes it prints the signal of each thermometer and a verdict:

| Average signal | Verdict |
|---|---|
| −80 dBm or better | Excellent, leave the Pi there |
| −80 to −88 | Good, the odd missed reading |
| −88 to −93 | Marginal: move closer, or add a USB Bluetooth dongle with an antenna |
| worse than −93 | Poor: move the Pi |

The signal also shows on the page, top right, all the time.

### Away from home (Tailscale)

[Tailscale](https://tailscale.com) is a free app that lets your phone reach
the Pi from anywhere, safely, without opening your router.

1. On the Pi:

   ```bash
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up
   ```

   Open the link it prints and sign in.
2. Install Tailscale on your phone and sign in with the same account.
3. Tell the Pi its new address, for the notification buttons:

   ```bash
   sudo nano /etc/bbq/config.toml
   ```

   Change the `public_url` line to `public_url = "http://bbq:8080"`, save
   (<kbd>Ctrl</kbd>+<kbd>O</kbd>, Enter, <kbd>Ctrl</kbd>+<kbd>X</kbd>), then:

   ```bash
   sudo systemctl restart bbq
   ```

4. In the Tailscale admin console, choose **Disable key expiry** for the Pi so
   it doesn't drop off mid-cook.

Away from home, open `http://bbq:8080` with Tailscale on.

> [!WARNING]
> The page has no login: anyone on your home Wi-Fi or your Tailscale network
> can change targets. Don't expose port 8080 to the internet.

### Get told if the Pi itself stops

The Pi can't tell you it has crashed. [healthchecks.io](https://healthchecks.io)
(free) can: create a check with **period 1 minute, grace 3 minutes**, connect
it to your phone, create a **read-write API key** for the project, and put
both in the `[healthchecks]` section of `/etc/bbq/config.toml` (`ping_url`
and `api_key`). The Pi only pings during a cook, so you're not alerted
between cooks.

### All other settings

Every setting, with its default and an explanation, is in
[`config.example.toml`](../config.example.toml). Change them with
`sudo nano /etc/bbq/config.toml`, then `sudo systemctl restart bbq`. Alert
timings, and °C or °F, can also be changed on the page in **Settings**.

## 10. Updating and uninstalling

### Update from the page (version 0.2.0 and later)

When a new version is out, an **Update** button appears in the top bar of
the page. Tap it (or go to **Settings → Pi & updates**), read what's new, and
tap **Update to v…**.

**You should see:** "Updating the Pi". Readings stop for a few minutes while
the Pi downloads and installs the new version from GitHub, then the page
reloads by itself. Your settings and history are kept.

- **During a cook** the button reads **Update when this cook ends**. Nothing
  changes during the cook; as soon as you end it (or it ends by itself) the
  Pi installs the update. The top bar shows **Planned** until then, and
  **Don't update after the cook** cancels it.
- The Pi checks for new versions twice a day; **Check now** checks
  straight away.
- Nothing installs unless someone taps the button.
- To switch the check off, set `check = false` in the `[updates]` section of
  the [config file](#all-other-settings).

### Update by hand

Needed once if your Pi was installed **before version 0.2.0** (the page then
says "Update it once by hand"). It also works any time:

```bash
cd ~/bbq-thermometer-gateway
git pull
sudo ./deploy/install.sh
```

If you installed before the project was renamed (December 2026), your folder
is still called `inkbird-bbq`: use `cd ~/inkbird-bbq` instead. Updating
still works; GitHub forwards the old address.

If an update from the page fails, the card says so. The details are in
`journalctl -u bbq-update`, and updating by hand always works.

**Uninstall:**

```bash
sudo systemctl disable --now bbq bbq-update.path
sudo rm -rf /opt/bbq /etc/bbq /var/lib/bbq /usr/local/lib/bbq /etc/systemd/system/bbq.service \
    /etc/systemd/system/bbq-update.service /etc/systemd/system/bbq-update.path
sudo systemctl daemon-reload
```

(This also deletes your cook history.)

## Troubleshooting

| Problem | What to do |
|---|---|
| `ping bbq.local` says *cannot resolve* | Wait a few more minutes. Check the Pi's lights. If you use Wi-Fi, re-check the Wi-Fi name, password and country in Raspberry Pi Imager and write the card again. Or find the Pi's number address in your router's device list and use that instead of `bbq.local` |
| `ssh` says *Connection refused* | SSH wasn't enabled: write the card again with SSH on (step 2) |
| `ssh` says *Permission denied* | Wrong username or password. The username is the one you chose in Imager, not necessarily `pi` |
| Page won't open on the phone | Phone and Pi on the same Wi-Fi? Try the number address, e.g. `http://192.168.1.42:8080`. Is the service running? `sudo systemctl status bbq` |
| Page shows "unknown host name" | You opened it under a name the Pi doesn't know: add it to `allowed_hosts` in the `[web]` section of the config |
| "Waiting for your thermometer" | Switch it on and **close BBQ Go** on every phone |
| My second thermometer doesn't show up | It isn't added yet: Settings → Thermometers → Add |
| Wrong thermometer (a neighbour's) | Remove it in Settings → Thermometers and add yours |
| "No signal" on one thermometer | Its battery, its distance, or BBQ Go connected to it |
| Red banner "Bluetooth isn't working on the Pi" | Run `sudo rfkill unblock bluetooth` then `sudo systemctl restart bluetooth`. The banner clears by itself |
| Gaps in the chart | Weak signal (run the range check), Wi-Fi and Bluetooth sharing the radio (use a cable), or a weak power supply (`vcgencmd get_throttled` should say `throttled=0x0`) |
| Test notification never arrives | The topic in the ntfy app must match exactly. Does the Pi have internet? |
| "Phone notifications failing" banner | No internet on the Pi, or ntfy's free daily limit (250 messages) reached. Logs: `journalctl -u bbq` |
| Notification buttons do nothing | Your phone can't reach the Pi: at home use Wi-Fi; away, set up Tailscale |
| Alerts arrive without sound | iPhone mute switch is on, or Time Sensitive isn't allowed. Android: check ntfy's sound settings and battery optimisation |
| "Permission denied" reading the config | Put `sudo` in front: the file holds your private topic |
| Service won't start | `journalctl -u bbq -n 50` shows why; settings errors name the setting |

Still stuck? [Open an issue](https://github.com/toinou-apps/bbq-thermometer-gateway/issues)
with your Pi model and the output of `journalctl -u bbq -n 50`.

---

<sub>Inkbird, BBQ Go and the names of Inkbird products (such as IBT-4XS and IBT-4XC) are trademarks of their owner, the company behind Inkbird products. BBQ Thermometer Gateway is an independent, unofficial project. It is not made by, affiliated with, sponsored or endorsed by Inkbird. Those names are used only to say which thermometers it works with.</sub>
