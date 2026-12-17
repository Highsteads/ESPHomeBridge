---
title: Actions and triggers
nav_order: 5
---

# Actions and triggers

## Indigo's usual controls

Each device answers the controls Indigo gives its kind of device — **Turn On**, **Turn Off** and **Toggle** for a switch, light, fan, blind or lock, brightness for a light, fan or blind, **Send Status Request** for any of those five, and the thermostat controls for a thermostat — wherever you use them: the device list, a control page, a schedule, a trigger or an action group. The [Your devices](devices.md) page says what each one does on each kind of device.

If the plugin has no connection to the device when you use one, the command is not sent, and the Event Log says the device is not connected.

**Turn On** for a light goes back to the brightness it last had while on, as Indigo's own dimmers do; setting a brightness sends exactly that. **Toggle** goes by what the device itself last reported, and sends nothing when that is unknown (a jammed lock, say). A lock whose configuration asks for a code is sent nothing by Turn On or Turn Off: use **Lock or Unlock With a Code**.

## The plugin's own actions

Add an action and choose one of these from the ESPHome Bridge actions. Each works on any ESPHome device in Indigo, and a list in the action shows the settings or buttons that device has.

| Action | What it does |
|---|---|
| **Set Number Entity Value** | Sets a number setting on the device. Choose it in **Number Entity** and type the new value in **Value**. It has to be within the lowest and highest values the device accepts. |
| **Set Select Entity Option** | Picks an option from a list setting on the device. Choose the setting in **Select Entity** and type the option in **Option**, exactly as the device spells it, capital letters included. If it is not one of the device's options, the Event Log lists the ones it has. |
| **Press ESPHome Button** | Presses a button the device offers, such as a restart button. Choose it in **Button Entity**. |
| **Lock - Open (latch release)** | For a lock only. Releases the latch, for a lock that can — an electric door strike, for example — rather than locking or unlocking. A lock whose configuration has no `supports_open` is sent nothing. |
| **Lock or Unlock With a Code** | For a lock only. Locks, unlocks or opens it with the code its configuration asks for. The code is kept in the action as plain text, so use a variable substitution if that matters. |
| **Run Node Action** | Runs an action written under `api: actions:` in the device's configuration. The list shows each one and what it takes, and **Arguments** takes them as `name=value; name=value`, with commas between the values of a list. Indigo substitutions such as `%%v:12345%%` work. The list is kept from the last time the device connected, so you can build the action while the device is off. |
| **Control an Entity on the Node** | Turns on, turns off, toggles, stops or sets the level of any switch, light, fan, blind, lock, valve, siren or media player on the device, settings entities included. Level is brightness, fan speed, position or volume. |
| **Stop Cover or Valve** | Stops a blind or valve where it is, for one that can stop. |
| **Set Text Entity** | Sets a text entity, within the shortest and longest text it accepts. |
| **Set Date or Time Entity** | Sets a date (`2026-12-25`), a time (`07:30`) or a date and time (`2026-12-25 07:30`), in local time. |
| **Install Firmware Update** | Installs the update an update entity offers, or asks it to check for one. |
| **Sound Siren** | For a siren device. Sounds it, with a tone, volume and number of seconds if you give them. |
| **Alarm Panel Command** | For an alarm panel device. Disarms, arms (away, home, night, vacation or custom bypass) or triggers it, with a code if it needs one. The code is kept in the action as plain text, so use a variable substitution if that matters. |
| **Media Player Command** | For a media player device. Play, pause, stop, mute, unmute, volume up or down, set the volume, or play a sound or stream from an address, as an announcement if you like. |

An action that picks an entity remembers which entity it is, not only its place in the list, so it keeps working when new firmware adds or removes entities. If the entity has gone, the action sends nothing and the Event Log says to choose again. Numbers, levels, volumes and setpoints must be real numbers: a blank, text, or an infinite value is refused.

Each of these is built from the ESPHome documents and has not yet been proven on real hardware.

## Triggers

Create a new trigger, set its type to **ESPHome Bridge**, and pick one of these.

| Trigger | When it runs |
|---|---|
| **ESPHome Device Came Online** | Each time the plugin connects to a device, including when it reconnects after a drop. |
| **ESPHome Device Went Offline** | When a working connection to a device drops. Not for a device that never connected, one switched off in Indigo, one on the ignore list, or one being flashed from **Upload Firmware**. |
| **New ESPHome Device Discovered** | The first time the plugin hears from each device after it starts. It runs for every device each time the plugin or Indigo restarts, not only for devices that are new to you. |

| **Node Event Received** | When an event entity on a device reports, such as a doorbell press or a button's double click. Choose the device and the entity, or any, and type an event type to run only for that one. |
| **Node Sent a Call** | When a device sends `homeassistant.event` (a tag scan, say) or `homeassistant.action`. Choose the device, the kind of call, and type its name to run only for that one. The plugin never carries out the call itself: your trigger's actions decide what happens. |

The last two run only while the device is connected, and they remember the device by its MAC address, so they keep working if the plugin makes the device again. Node Event Received also remembers its entity the way actions do.

The last two are built from the ESPHome documents and have not yet been proven on real hardware.

For the first two, **MAC Address (blank = any)** limits the trigger to one device. Leave it blank for any device, or type the device's MAC address, with or without colons — **List Discovered Devices** in the Plugins menu shows it. Anything that is not a MAC address is refused when you save.

You can also build a trigger on any state of a device, the same as for any Indigo device — the **Connected** state going false, a motion sensor turning on, or the power reading rising above a level, say.
