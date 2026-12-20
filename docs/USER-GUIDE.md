# User guide

How to run a cook with BBQ Thermometer Gateway. If it isn't installed yet, start with the
**[Installation guide](INSTALL.md)**.

- [The short version](#the-short-version)
- [The Cook page](#the-cook-page)
- [Setting up a probe](#setting-up-a-probe)
- [During the cook](#during-the-cook)
- [Alerts on your phone](#alerts-on-your-phone)
- [Ending a cook](#ending-a-cook)
- [History](#history)
- [Settings](#settings)
- [Tips](#tips)

## The short version

1. **Close the BBQ Go app**, switch on the thermometer, plug in the probes.
   A cook starts by itself.
2. On the page, tap a probe → **Set up**: a **target** for the meat (e.g.
   Pork 93 °C) or a **range** for the grill (e.g. 110–135 °C).
3. Walk away. Your phone buzzes when the meat is nearly ready, when it's
   ready, or if the grill goes out of range.
4. When you're done, tap **End cook**.

## The Cook page

<p align="center">
  <img src="images/cook-desktop-light.png" alt="The Cook page during a real cook" width="900">
</p>

From top to bottom:

- **Top bar:** Cook, History, Settings, then **Full screen**, the Bluetooth
  signal from the thermometer, and **Live** (the page is connected to the Pi).
- **Status bar:** one line that tells you whether anything needs you.

  | Colour | Means |
  |---|---|
  | 🟢 Green, *All on track* | Nothing to do. It also shows the next ready time |
  | 🟠 Orange, *Ready* | A probe reached its target: go and look |
  | 🟡 Amber | Something to check: a probe dropping, a weak signal, notifications failing |
  | 🔴 Red | Lost contact with a thermometer, or Bluetooth stopped on the Pi |
  | ⚪ Grey / blue | Not cooking, or waiting for a thermometer |

- **Thermometer tabs** (if you have more than one): each with its four
  readings and whether it's cooking. Tap one to show it.
- **Selected probe** (left): the big reading, how fast it's rising, and for a
  meat probe the **target**, how far **to go** and the estimated **ready at**
  time, plus a progress bar.
- **Chart** (middle): this cook so far. The dashed line is the target; the
  dotted line after "now" is where the meat is heading, ending at the
  estimated ready time. Switch between the last hour, 3 hours or the whole
  cook, and download a CSV.
- **Probes** (right): all four probes. Tap one to select it. Plugged-out
  probes say *Unplugged*.
- **Cook card:** when the cook started, and the **End cook** button.

On a phone it's the same, stacked to fit one screen:

<p align="center">
  <img src="images/cook-phone-light.png" alt="The Cook page on a phone" width="260">
  &nbsp;
  <img src="images/cook-phone-dark.png" alt="The Cook page on a phone in dark mode" width="260">
</p>

Dark mode follows your phone's setting.

## Setting up a probe

Tap a probe, then **Set up**.

1. **Name** it ("Brisket", "Grill"). Temperatures are typed in the unit
   chosen in Settings → Presets & units (°C or °F).
2. Choose what it watches:
   - **Target** — for meat. Alerts when it reaches a temperature, e.g. 75 °C
     for chicken.
   - **Range** — for the grill or smoker. Alerts if it stays outside a range,
     e.g. 110–135 °C. A minimum only, or a maximum only, also works.
   - **Off** — just show and record it.
3. **Drop alert** (on by default): warns you if the probe falls 5 °C below
   its recent peak, e.g. a dying fire or a probe that slipped out of the meat.

**Presets** set all of this in one tap. The starters are *Chicken 75 °C*,
*Meat 70 °C* and *BBQ smoke 100–150 °C*; add your own ("Pulled pork 93 °C")
from **Manage presets**. Every phone sees the same presets.

Names and settings are remembered for the next cook.

> [!NOTE]
> *Chicken 75 °C* is the UK Food Standards Agency's single-reading figure
> (75 °C for 30 s, or 70 °C held for 2 minutes). The Pi alerts when the
> temperature is reached; it can't time the hold for you.

## During the cook

- **Ready at:** after about 5 minutes of rising temperature, each meat probe
  shows when it should reach its target, worked out from the last 20 minutes.
  It's an estimate: big cuts like brisket and pork shoulder **stall** around
  65–75 °C for hours, and the time moves later while they do. It disappears
  while the temperature isn't rising.
- **Lid open?** A short dip of under 2 minutes doesn't set off any alert.
- **Lighting the grill:** a range probe shows **Heating up** and stays quiet
  until the grill first reaches its range.
- **Full screen:** tap **Full screen** in the top bar for a big, clean view
  on a tablet next to the grill. On iPhone use **Add to Home Screen** instead
  (Safari can't go full screen).

<p align="center">
  <img src="images/fullscreen-tablet-dark.png" alt="Full screen on a tablet, dark mode" width="820">
</p>

> [!TIP]
> The page can't keep a tablet's screen awake by itself. Set the tablet's
> auto-lock to **Never** while you cook.

## Alerts on your phone

Once ntfy is set up (see the **[Phone alerts guide](NOTIFICATIONS.md)**), you get these:

| Alert | When | Repeats | Buttons |
|---|---|---|---|
| **Ready** | A meat probe reached its target | Every 2 min until you acknowledge (up to 15 times) | Acknowledge · Snooze 5 min · Open |
| **Lost contact** | Nothing heard for 5 min during a cook | Once | End cook · Open |
| **Nearly ready** | About 15 min before the estimated ready time | Once | Open |
| **Dropping** | A probe fell 5 °C below its 10-minute peak for 2 min | Once per drop | Open |
| **Out of range** | The grill is too hot or too cold for 2+ min | Once per time | Open |
| Back in range / contact restored | | | |

- **Acknowledge** stops a Ready alert repeating. **Snooze** pauses it for 5
  minutes. The same buttons are on the page.
- A Ready alert also stops if the meat cools 2 °C below the target.
- Alerts stay quiet for resting meat (after it reached its target), unplugged
  probes and lid openings.
- The buttons in a notification need your phone to reach the Pi: on your home
  Wi-Fi, or anywhere with [Tailscale](INSTALL.md#away-from-home-tailscale).

> [!WARNING]
> **iPhone on silent = no sound.** Time Sensitive alerts break through Focus
> modes but not the mute switch. That's why Ready alerts repeat until you
> acknowledge them.

Every timing here can be changed in **Settings → Alerts**.

## Ending a cook

Tap **End cook** when the food is off. Until then, if the thermometer goes
quiet for 5 minutes (switched off, battery dead, out of range), you get a
*Lost contact* alert, which has its own **End cook** button.

- Forgot? The cook ends by itself after 2 hours of silence.
- After End cook, leaving the thermometer on while the meat rests won't start
  a new cook. A new one starts automatically once the thermometer has been
  off for 30 minutes, or straight away with **Start cook**.
- This also holds after an update restarts the Pi's software. After a real
  power cut the Pi can't tell how long the thermometer was off, so a cook
  starts as usual and you never miss alerts.
- If the Pi restarts (power cut), the cook carries on where it was.

### Resuming a cook

Ended a cook by mistake, or the power was off for a long time? For 12 hours
after a cook ends, the Cook page offers **Resume last cook** next to
**Start new cook**. Resuming carries on with the same chart and the same
entry in History, and alerts you already dealt with don't come back.

If a new cook started by itself (for example the Pi was off for more than
2 hours during a cook and the old one was closed), a banner says
**A new cook started by itself** for its first hour:

- **Resume last cook** folds the new cook into the old one: one chart from
  start to finish, one entry in History.
- **Keep new cook** keeps them apart and hides the question.

## History

<p align="center">
  <img src="images/history-desktop-light.png" alt="History: the list of past cooks" width="900">
</p>

Every cook is kept for a year. Tap one to see:

- its chart and the highest and lowest temperature of each probe
- how long each probe took to reach its target
- **What happened**: every alert, with the time
- **Notes**: write what you did ("Brisket 5 kg, oak, wrapped at 70 °C") for
  next time, and give the cook a name
- **CSV** to open it in Excel or Numbers, and **Delete**

<p align="center">
  <img src="images/history-phone-light.png" alt="A past cook on a phone, with notes" width="260">
</p>

## Settings

<p align="center">
  <img src="images/settings-desktop-light.png" alt="Settings: thermometers and alert timings" width="900">
</p>

Settings has four tabs at the top:

**Thermometers**
- **Thermometers:** rename, add or remove thermometers, and see each one's
  signal. Only the ones listed here are used. Removing one keeps its history.
- **Probes:** names and alerts for every probe, without going to the Cook page.

**Alerts**
- **Phone alerts:** whether phone alerts are set up, and **Send test
  notification**.
- **Alerts and timings:** how often Ready repeats, how long Snooze lasts, the
  Nearly-ready warning, the drop alert and more. Changes save as you make them.

**Presets & units**
- **Presets:** add, change and delete presets.
- **Units:** **°C Celsius** (the default) or **°F Fahrenheit**. Applies to
  every phone and tablet, and to the alerts. Targets you already set keep
  their temperature: 70 °C simply shows as 158 °F.

**Pi & updates**
- **About:** the version the Pi runs, when it was last updated, and links to
  the project page on GitHub, these guides, and where to report a problem.
- **Software update:** whether a newer version is out (an **Update** button
  also shows in the top bar). **Update to v…** installs it in a few minutes,
  keeping your settings and history. During a cook it reads **Update when
  this cook ends**: the Pi then updates by itself once the cook is over. See
  [Updating](INSTALL.md#10-updating-and-uninstalling).
- **Connection:** the state of the Pi, Bluetooth and each thermometer, useful
  when something isn't working.

## Tips

- **Close BBQ Go.** While the app is connected to the thermometer, the
  thermometer stops broadcasting to the Pi.
- **Put the Pi near a window** facing the grill, and use an Ethernet cable if
  you can. Check the signal in the top bar: *Good* or *Excellent* is what you
  want.
- **More than one thermometer?** Each has its own cook, alerts and history.
  Notifications say which one, e.g. "Smoker · Brisket reached 93 °C".
- **No battery level:** the thermometer doesn't broadcast it. Keep spare
  batteries for long cooks.
- **Prefer Fahrenheit?** Settings → Presets & units → **°F Fahrenheit**.
