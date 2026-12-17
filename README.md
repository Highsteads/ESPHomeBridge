# ESPHome Bridge for Indigo

**Bring your ESPHome plugs, lights and sensors into Indigo, found by themselves and talked to directly over your home network.**

**Version:** 0.12.2 | **Author:** CliveS & Claude | **Needs:** Indigo 2025.2 or later

**[Read the full guide](https://highsteads.github.io/ESPHomeBridge/)** — setting up, what everything means, and what to do when something goes wrong.

---

## What it does

[ESPHome](https://esphome.io) is free software that runs on the small Wi-Fi boards inside a great many smart plugs, lights and sensors — some come with it already on them, and some people build their own. This plugin lets [Indigo](https://www.indigodomo.com) use those devices through ESPHome's own connection, the same one Home Assistant uses, so there is no cloud account, no MQTT broker and nothing to add to a device that came with ESPHome on it.

- **Finds your devices by itself.** Each ESPHome device announces itself on the network, and the plugin makes an Indigo device for it within seconds.
- **Makes one Indigo device for each ESPHome device,** of the right kind — a switch, light, fan, blind, thermostat, lock or sensor — so Indigo's usual controls work on it.
- **Brings every reading in as part of that device,** so a smart plug that measures power is one Indigo device showing its power, voltage, current and energy.
- **Gives every further control a device of its own,** so each relay on a four-relay board is a switch in Indigo, grouped with the first, as are valves, sirens, alarm panels and media players.
- **Runs the actions written into a device's own configuration,** with their arguments, and turns its event entities and `homeassistant.event` calls into Indigo triggers.
- **Can copy a device's own log into the Event Log,** at the level you choose, one device at a time.
- **Shows changes within a second or two,** because each device sends its readings to Indigo as they change.
- **Sets numbers, picks options and presses buttons** on a device, from Indigo actions.
- **Loads new firmware onto a device** from the Plugins menu.
- **Keeps SQL Logger's history small** by leaving out the readings that change on every message, and ignoring the tiny wobble in mains voltage.
- **Copes with encryption keys,** and with things on the network that announce themselves as ESPHome devices but are not.

## What it works with

Any device running ESPHome that is on the same home network as the Mac that runs Indigo. A device on another network that its announcements cannot cross is reached at the IP address typed in its settings.

| In Indigo | Your ESPHome device |
|---|---|
| **ESPHome Switch Node** | A smart plug or relay that switches something on and off |
| **ESPHome Light Node** | A light, dimmable or coloured |
| **ESPHome Fan Node** | A fan, with its speeds |
| **ESPHome Cover Node** | A blind, shutter, curtain or garage door |
| **ESPHome Climate Node** | A thermostat or heat pump controller |
| **ESPHome Lock Node** | A lock |
| **ESPHome Sensor Node** | A device with readings and nothing to control, such as a power-monitoring plug with no relay |
| **ESPHome Node (info-only)** | Anything else |

Each further switch, light, fan, blind, thermostat, lock, valve, siren, alarm panel or media player on a device gets an entity device of its own (ten kinds, so eighteen device types in all). Text, date, time, event and update entities are shown as states, with actions to set them.

I have tested switches, lights, fans, blinds and sensors on Athom smart plugs and an ESP32 board of my own. Colour lights, thermostats and locks are in the plugin but untested on real hardware, so reports are welcome.

**Built from the documents, not yet proven:** the entity devices for a second control, controls on an ESPHome sub-device, locks that need a code, thermostat fan mode, reaching a device at a typed address, valves, sirens, alarm panels, media players, text, date, time, event and update entities, node actions, the two new triggers and log forwarding. They follow the ESPHome native API as its own Python library describes it, and the plugin logs a line asking for a report when it first makes one of these devices.

## Installing

1. Go to the [Releases page](https://github.com/Highsteads/ESPHomeBridge/releases/latest) and download `ESPHomeBridge.indigoPlugin.zip`
2. Unzip the downloaded file — you will get `ESPHomeBridge.indigoPlugin`
3. Double-click `ESPHomeBridge.indigoPlugin` — Indigo will install it automatically

## Setting it up

1. If your ESPHome devices use an encryption key, open **Plugins → ESPHome Bridge → Configure**, paste the key into **Default API Encryption Key**, and click **Save**. Otherwise there is nothing to set.
2. Wait a few seconds. Your devices appear in a new device folder called **ESPHome**, each named as it is in ESPHome.
3. Switch one from Indigo, and Indigo should show the change straight away.

The [full guide](https://highsteads.github.io/ESPHomeBridge/) goes through each step, explains every setting, and covers what to do if something does not work.

## What's new

**v0.12.2** — A device first reached at the address typed in its settings, and given up on, is tried again as soon as it announces itself rather than an hour later. **Toggle** on a switch now reads the switch's own last report when a sensor on the same device shares its number.

**v0.12.1** — Fixes an error that 0.12.0 wrote to the Event Log every ten seconds on some systems: the plugin's own stop signal shared a name with one the plugin host keeps.

**v0.12.0** — Fixes from a full review of the plugin, 70 in all. A device that misbehaves is retried and backed off sensibly, and a wrong key reads **Bad key**. Controls on an ESPHome sub-device get their own Indigo devices. **Turn On** brings a light back at its last brightness, and saved actions and triggers keep working when new firmware reorders a device's entities. Locks gain **Open** and **Lock or Unlock With a Code**, thermostats handle fan mode, and a device on another network is reached at the address typed in its settings. **Upload Firmware** checks the file and no longer reports the expected drop as a fault.

**v0.11.0** — Every control on a device now reaches Indigo. Each further relay, light, fan, blind, thermostat or lock gets a device of its own, grouped with the first, and valves, sirens, alarm panels and media players are new. New actions run a device's own YAML actions with arguments, control any entity on it, set text, date and time entities, install an update, sound a siren, arm an alarm panel and drive a media player. Two new triggers fire on a device's event entities and on its `homeassistant.event` and `homeassistant.action` calls, and a device's own log can be copied into the Event Log. All of this is built from the documents and not yet proven on real hardware.

**v0.10.1** — A device your router moves to a new address is found there straight away instead of being tried at the old one for ever. A device that does not use encryption no longer sends the plugin round in circles when a default key is set. Thermostats show their action and preset as words, and get the right setpoints. Disabling a device's Indigo device now closes its connection, and enabling it reconnects. A device that is switched off is tried once an hour without filling the log.

Every version is listed in the [version history](https://highsteads.github.io/ESPHomeBridge/changelog.html).

## Authors & licence

Vibed into existence by **CliveS**, who knew what he wanted, argued until he got it, and tested it on a real house. Typed at inhuman speed by **Claude** (Anthropic), who mostly did as it was told.

© 2026 CliveS · [MIT licence](LICENSE) — copy it, fork it, bend it, break it, fix it, ship it. If it breaks, you get to keep both pieces.
