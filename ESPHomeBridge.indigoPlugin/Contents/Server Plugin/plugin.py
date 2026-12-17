#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    plugin.py
# Description: Indigo bridge for ESPHome devices via the Native API (port 6053).
#              Auto-discovers via mDNS, connects per device via aioesphomeapi,
#              maps each ESPHome entity to a native Indigo device.
# Author:      CliveS & Claude Fable 5.1; Claude Opus 5.5 (0.8.5-0.12.2)
# Date:        17-12-2026
# Version:     0.12.2
#
# v0.12.2 (17-12-2026): fold-ins from the audit of 0.12.0. A node first reached at
#   the address in its settings that had parked is retried as soon as mDNS finds
#   it. The states cache is keyed by kind, key and sub-device, so a switch and a
#   binary sensor sharing a key no longer overwrite each other and Toggle reads
#   the switch. A connect attempt clears the last attempt's node details first.
#
# v0.12.1 (17-12-2026): the asyncio stop signal is self._loop_stop_event. 0.12.0
#   named it _stop_event, which replaced the plugin host's own stop event of
#   that name, so self.sleep() raised in runConcurrentThread every 10 s.
#
# v0.12.0 (17-12-2026): DEEP REVIEW FIXES (70 findings). Connections: an unexpected
# error retries after a minute, a wrong or malformed key reads Bad key, a node that
# connects and drops at once is backed off and reported once, the clean stop is
# quicker, discovery closes its listeners, and with auto-create off only nodes with a
# device are dialled. Entities: sub-device controls get their own devices, Turn On
# goes back to a light's last brightness, saved actions and triggers remember their
# entity by key and node by MAC, Toggle goes by the last report, values must be real
# numbers, locks gain Open and Lock or Unlock With a Code, thermostats handle fan mode
# and Status Request, a copied device is marked duplicate, trigger and log faults can
# no longer stop a connection, and a node mDNS cannot reach is dialled at the address
# in its settings once its MAC is checked. Upload Firmware checks the file and does
# not report the expected drop as a fault.
#
# v0.11.0 (10-12-2026): EVERY ENTITY, NODE ACTIONS, EVENTS AND LOGS. Every further
# control on a node (a second relay, a second light, a cover, a valve, a siren, an
# alarm panel, a media player...) gets an Indigo device of its own, grouped with the
# node device, so a four-relay board has four switches you can use anywhere. Ten more
# entity kinds are read (valve, siren, alarm panel, media player, text, event, update,
# date, time, date-time). New actions: Run Node Action (the node's own API actions,
# with arguments), Control an Entity, Set Text, Set Date or Time, Install Firmware
# Update, Stop, Sound Siren, Alarm Panel Command and Media Player Command. New
# triggers: Node Event Received (event entities) and Node Sent a Call (the node's
# homeassistant.event and homeassistant.action calls). A node's own log can be
# forwarded to the event log, per device, at a chosen level. Everything new is built
# from aioesphomeapi's model and not yet proven on hardware.
#
# v0.10.1 (05-10-2026): AUDIT FIXES. A node that moves address (DHCP) is re-learnt:
# mDNS Updated is handled as well as Added, and the connect loop reads the discovery
# entry afresh on every attempt; a parked node that moves is retried at once, and the
# connection slot is claimed at spawn so Added+Updated cannot start two connections.
# A node found to speak plaintext is offered no key from ANY source again
# (plaintext_nodes), so clearing the device key no longer hands it the migration or
# default key in a tight loop; a repeat is counted and backed off. Climate modes,
# HVAC action and preset are read by enum member name (enum_name): str() of the
# IntEnum is the digit. A DISABLED device is no longer found or written to, its
# connection is dropped, and enabling it reconnects; auto-create never duplicates it.
# The parked sweep only wakes a node for a device NEW since it was parked, and the
# hourly retry of a node already reported dead is quiet.
#
# v0.10.0 (27-09-2026): FAULTS FOUND WRITING THE GUIDE. Connected/Status now follow
# the connection with auto-create off too (a hand-made device never went Online) and
# are set afresh in deviceStartComm. Status Request re-writes each entity's last
# state (cached per connection) on switch/light/fan/cover/lock. Toggle works on a
# cover. Set Color Levels sends only the channels supplied (light_colour_kwargs):
# a colour-temperature change used to send rgb (0,0,0) and no temperature. The
# ignore-list help names the menu item by its real name, List Discovered Devices.
# Light colour props now come from ESPHome's capability bits (light_capability_props):
# `m >= 19` counted cold/warm-white lights as RGB, and `27 in modes` never matched,
# so an RGB + colour-temperature bulb (mode 47) had no temperature slider.
#
# v0.9.0 (23-09-2026): VOLTAGE DEADBAND. A power-monitoring plug reports mains
# voltage every few seconds and it wobbles by hundredths of a volt, so every report
# was a new value: the two freezer plugs wrote ~40,000 SQL Logger rows a day for
# voltage alone. A secondary sensor in volts is now only written when it moves by
# at least the new "Ignore voltage changes smaller than (V)" setting (default
# 0.5 V; 0 records every reading). The comparison is against the value last
# WRITTEN, so a slow drift still lands once it adds up to the deadband.
#
# v0.8.5 (23-09-2026): KEEP THE CHURN OUT OF SQL LOGGER. `lastSeen` is rewritten on
# every packet a node sends, so SQL Logger stored a history row every couple of
# seconds: the two freezer plugs reached 4.3 and 4.1 million rows in three months
# (~45,000 a day each), nearly all of them lastSeen alone. That made SQL Logger's
# daily prune scan each table for ~9 s while holding its single DB lock, and any
# other history write that waited more than 4 s was silently dropped (22-09-2026
# investigation). deviceStartComm now adds lastSeen, uptime and the two WiFi
# signal states (and their .ui twins) to the device's `sqlLoggerIgnoreStates`
# shared prop -- merged into anything the user already listed, never replacing
# it, and left alone when the user has set "*". Existing rows are untouched.
#
# v0.8.2 (08-08-2026): REQUIRED Info.plist KEY. `CFBundleURLTypes` was PRESENT but
# EMPTY, so the plugin shipped without the support URL that becomes its
# "About" menu item — one of the SIX keys the official Developer's Guide lists as
# required. An empty array satisfies "key exists" while giving users nowhere to go,
# which is why an earlier sweep that only looked for a MISSING key passed it. Found
# by an estate check auditing the VALUE rather than the key's presence.
# No plugin logic changed.
#
# v0.8.0 (22-07-2026): ignore list. New Configure field 'Ignore these devices'
# (MACs, hostnames or IPs, comma/space separated) for hardware that advertises
# _esphomelib._tcp but is not an ESPHome node — the SMLIGHT SMHUB/SLZB boxes
# being the live case. Ignored devices are never probed, parked or warned
# about, show as [IGNORED] in List Discovered Devices, and a prefs change takes
# effect immediately (parked entries dropped, live retry loops ended).
#
# v0.7.1 (21-07-2026): shared plugin_utils.py refreshed to v1.3 — the
# estate-wide propagation of the four Appliance Monitor deep-review fixes.
# * install_timestamp_filter() is idempotent — a second call used to stack a
#   second filter, so every log line came out with two timestamps.
# * `import indigo` is soft, so the module imports outside the Indigo host and
#   can be exercised by offline tests.
# * A malformed log call keeps its arguments in the log instead of dropping
#   them, so a %-placeholder mismatch is visible.
# * New shared as_bool() — a pref re-serialised as the string "false" is
#   truthy, which is exactly the wrong answer.
#
# v0.7.0 (21-07-2026): DEEP REVIEW batch. Dynamic state IDs can no longer
# collide with the states declared in Devices.xml, with the plugin's own node-info
# states, or with Indigo's reserved native names (a "Battery Level" sensor now maps
# to `battery`, not the reserved `batteryLevel`). NaN / infinity readings are
# dropped instead of being written into a Number state. The v0.4.0 migration only
# deletes genuinely legacy devices, so a lost preferences flush can't wipe a
# working set. Checkbox preferences are read through a real boolean coercion
# ("false" used to read as True). esphomeSensor devices answer Indigo's status
# request. The Device Came Online / Went Offline events actually fire. mDNS
# discovery retries if zeroconf fails to start, discovery callbacks log their own
# exceptions, and connection tasks are held so the garbage collector can't cancel
# them. The default encryption key is read from IndigoSecrets.py first. Log level
# set in Configure now takes effect. Dead v0.3.x code removed.
#
# v0.6.0 (17-06-2026): SENSOR NODES + intent-aware classification. The node-type
# classifier no longer lets a status-LED Light hijack the device type: a Light is
# demoted from "primary" when it's flagged config/diagnostic OR the node carries
# power/energy sensors (i.e. it's a meter, and the light is the plug's status LED).
# A node with no genuine control but with sensors is now created as a new
# esphomeSensor (type="sensor") device whose headline reading — chosen by
# device_class priority (power > energy > temperature > …) — drives the native
# sensorValue; all other entities remain custom states. Fixes relay-less Athom
# power-monitor plugs that were being created as dimmers. Switchable plugs (Switch
# present) and real lamps are unaffected. Migration of mis-typed nodes is automatic
# via the existing recreate-on-type-change path. (Manual type override is a planned
# follow-up.) plugin.py header version was lagging at 0.5.3; now aligned.
#
# v0.5.1 (23-05-2026): Millisecond timestamp [HH:MM:SS.mmm] prefix on every
# log line via plugin_utils.install_timestamp_filter() — matches Device
# Activity Monitor convention. Module-level log() helper bumped to ms.
# New "Toggle Timestamps in Log" menu item.

try:
    import indigo
except ImportError:
    pass

import asyncio
import json
import math
import os
import re
import sys
import threading
import time
from datetime import datetime

sys.path.insert(0, os.getcwd())
try:
    from plugin_utils import log_startup_banner
except ImportError:
    log_startup_banner = None
try:
    from plugin_utils import install_timestamp_filter
except ImportError:
    install_timestamp_filter = None

# Secrets policy: credentials come from IndigoSecrets.py first, PluginConfig
# second. Per-key try/except so a missing key can't blank the others.
sys.path.insert(0, "/Library/Application Support/Perceptive Automation")
try:
    from IndigoSecrets import ESPHOME_DEFAULT_ENCRYPTION_KEY
except ImportError:
    ESPHOME_DEFAULT_ENCRYPTION_KEY = ""

# aioesphomeapi + zeroconf are installed via requirements.txt into
# Contents/Packages/ on plugin startup. They're imported lazily in the
# async-thread setup so import errors get logged through self.logger
# rather than crashing the whole plugin on load.


# ============================================================
# Constants
# ============================================================

PLUGIN_ID      = "com.clives.indigoplugin.esphomebridge"
PLUGIN_VERSION = "0.12.2"

DEVICE_FOLDER_NAME = "ESPHome"

# v0.8.5: states that change on almost every packet and carry no history worth
# keeping. SQL Logger reads the comma-separated `sqlLoggerIgnoreStates` shared
# prop (case-insensitive) and skips these columns; a ".ui" twin is a separate
# state as far as SQL Logger is concerned, so it is listed too.
# v0.9.0: default for the "Ignore voltage changes smaller than" setting.
DEFAULT_VOLTAGE_DEADBAND = 0.5


def parse_deadband(value, default=DEFAULT_VOLTAGE_DEADBAND):
    """A non-negative float from a prefs value, or `default` when it is blank,
    unreadable or negative. 0 is valid and means "record every reading"."""
    try:
        v = float(str(value).strip())
    except (TypeError, ValueError):
        return default
    if not math.isfinite(v) or v < 0:
        return default
    return v


def within_deadband(previous, new, deadband):
    """True when `new` differs from the last written `previous` by less than
    `deadband` -- i.e. the write can be skipped. A missing or non-numeric
    previous value never counts as within the band. A deadband of 0 needs no
    special case: no change is smaller than nothing."""
    if isinstance(previous, bool):
        return False
    try:
        return abs(float(new) - float(previous)) < deadband
    except (TypeError, ValueError):
        return False


SQL_LOGGER_CHURN_STATES = (
    "lastSeen", "uptime",
    "wifiSignalDb", "wifiSignalDb.ui",
    "wifiSignalPercent", "wifiSignalPercent.ui",
)


def merge_sql_logger_ignore(existing, extra=SQL_LOGGER_CHURN_STATES):
    """Return the new sqlLoggerIgnoreStates value, or None when nothing changes.

    Keeps every entry the user already listed, in their order, and appends the
    missing churn states. "*" (ignore the whole device) is left as it is.
    """
    current = [t.strip() for t in str(existing or "").split(",") if t.strip()]
    if len(current) == 1 and current[0] == "*":
        return None
    have = {t.lower() for t in current}
    missing = [t for t in extra if t.lower() not in have]
    if not missing:
        return None
    return ", ".join(current + missing)

# How often the mDNS browser re-broadcasts (it's continuous between)
MDNS_SERVICE_TYPE = "_esphomelib._tcp.local."

# ESPHome's native API default port
DEFAULT_API_PORT = 6053

# Connection backoff
RECONNECT_BACKOFF_INITIAL = 5    # seconds
RECONNECT_BACKOFF_MAX     = 300

# Adaptive retry tiers. Not everything advertising _esphomelib._tcp is an
# ESPHome node — a SMLIGHT SMHUB Zigbee coordinator borrows the same service
# type, opens port 6053 and then never answers the handshake. Left alone the
# plugin retried forever and warned every 35 seconds about hardware the user
# had never adopted. So: warn once, retry quietly with back-off, then park.
MAX_CONNECT_FAILURES_ADOPTED   = 10   # a node the user HAS added to Indigo
MAX_CONNECT_FAILURES_UNADOPTED = 3    # merely discovered — likely not ours at all
# How long a parked node is left alone before one more attempt. Adding it as an
# Indigo device un-parks it immediately (see deviceStartComm).
PARKED_RETRY_AFTER = 3600         # seconds

# Park reason for a node that cannot connect until the USER does something
# (supplies or corrects an API encryption key). Retrying on a timer just
# reproduces the same failure and the log noise the parking exists to stop, so
# _sweep_parked leaves these alone — they are woken only by an explicit signal:
# the device's key being edited (deviceStartComm) or the default key changing
# (closedPrefsConfigUi).
PARK_NEEDS_KEY = "needs encryption key"

# A session shorter than this does not count as the node being back: a node
# that connects and drops straight away is backed off and counted towards the
# park limit like any other failure, and its online/offline events and warnings
# are given once per run of flaps rather than every few seconds.
STABLE_SESSION_SECONDS = 60

# How often the hold loop looks at a live connection.
HOLD_POLL_SECONDS = 10

# When a connection task stops on an error of the plugin's own (an Indigo call
# that raised, say), the node is parked and tried again after this long, so one
# bad moment cannot strand it until the plugin restarts.
INTERNAL_ERROR_RETRY_AFTER = 60   # seconds

# Each client gets this long to say goodbye before it is dropped by force.
CLIENT_DISCONNECT_TIMEOUT = 2.0   # seconds

# shutdown() waits this long for the asyncio thread to finish its clean stop.
SHUTDOWN_JOIN_SECONDS = 8

# A device with no Indigo node device is looked up again at most this often
# while its state packets arrive, so a chatty unadopted node does not cost a
# walk of the device list per packet.
NO_NODE_DEVICE_CACHE_SECONDS = 30


# ============================================================
# Helpers
# ============================================================

import logging


_LOG_LEVELS = {
    "DEBUG":   logging.DEBUG,
    "INFO":    logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR":   logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}


def _level_from(values, channel, fallback=0.0):
    """One colour channel (0-100) as a float, or `fallback` if absent/unreadable."""
    try:
        return float(values[channel])
    except (KeyError, TypeError, ValueError):
        return fallback


def light_colour_kwargs(action_value, cached_states):
    """Turn Indigo's Set Color Levels actionValue into light_command arguments.

    Every channel in actionValue is optional: a colour-temperature change
    carries only whiteTemperature (and perhaps whiteLevel). Reading the absent
    red/green/blue as 0 sent the light black and never sent the temperature.
    So only the channels supplied are sent, and a partial RGB change fills the
    other two from the device's current levels.

    Returns {} when nothing usable is present.
    """
    values = action_value or {}
    cached = cached_states or {}
    out = {}
    rgb_keys = ("redLevel", "greenLevel", "blueLevel")
    if any(k in values for k in rgb_keys):
        out["rgb"] = tuple(
            max(0.0, min(100.0, _level_from(values, k, _level_from(cached, k)))) / 100.0
            for k in rgb_keys
        )
    if "whiteLevel" in values:
        white = _level_from(values, "whiteLevel", -1.0)
        if white >= 0:
            out["white"] = min(100.0, white) / 100.0
    if "whiteTemperature" in values:
        kelvin = _level_from(values, "whiteTemperature", 0.0)
        if kelvin > 0:
            # ESPHome takes colour temperature in mireds (1,000,000 / kelvin)
            out["color_temperature"] = 1_000_000.0 / kelvin
    return out


# ESPHome colour modes are bit sets of these capabilities (aioesphomeapi
# LightColorCapability): RGB_COLOR_TEMPERATURE is 47 = RGB | COLOR_TEMPERATURE
# | WHITE | BRIGHTNESS | ON_OFF. Kept here rather than imported so the helper
# works wherever aioesphomeapi is stubbed; a test pins them to the library.
CAP_WHITE             = 4
CAP_COLOR_TEMPERATURE = 8
CAP_COLD_WARM_WHITE   = 16
CAP_RGB               = 32


def enum_name(value, enum_cls=None):
    """The member name of an aioesphomeapi enum value, e.g. "HEAT".

    Their enums are IntEnums, and str() of an IntEnum is the DIGIT ("3"), so
    anything that reads a name out of str() sees numbers. A bare int (an older
    library, or a raw protobuf value) is looked up in enum_cls when given.
    Returns "" for None.
    """
    if value is None:
        return ""
    name = getattr(value, "name", None)
    if isinstance(name, str) and name:
        return name
    if enum_cls is not None:
        try:
            return enum_cls(int(value)).name
        except (TypeError, ValueError):
            pass
    return str(value).split(".")[-1]


def light_capability_props(modes, min_mireds=0, max_mireds=0):
    """Indigo colour props for an ESPHome light, from its supported colour modes.

    Indigo nests them: SupportsRGB and SupportsWhite need SupportsColor, and
    SupportsWhiteTemperature needs SupportsWhite. A cold/warm-white light takes
    a colour temperature too (ESPHome converts it) once it knows its mired
    range, so it gets the temperature slider only when both ends are known.
    """
    bits = 0
    for m in modes or []:
        try:
            bits |= int(m)
        except (TypeError, ValueError):
            continue
    try:
        lo, hi = float(min_mireds or 0), float(max_mireds or 0)
    except (TypeError, ValueError):
        lo, hi = 0.0, 0.0
    has_range = lo > 0 and hi > lo
    rgb   = bool(bits & CAP_RGB)
    temp  = bool(bits & CAP_COLOR_TEMPERATURE) or (bool(bits & CAP_COLD_WARM_WHITE) and has_range)
    white = bool(bits & CAP_WHITE) or temp
    props = {
        "SupportsColor":            rgb or white,
        "SupportsRGB":              rgb,
        "SupportsWhite":            white,
        "SupportsWhiteTemperature": temp,
    }
    if temp and has_range:
        # Warmest (most mireds) to coolest (fewest), as kelvin
        props["WhiteTemperatureMin"] = str(int(round(1_000_000 / hi)))
        props["WhiteTemperatureMax"] = str(int(round(1_000_000 / lo)))
    return props


def _lvl(level):
    """Map a level NAME to a Python logging int.

    indigo.server.log(level=...) wants an int. A STRING is silently ignored
    and the line logs as plain Info (21-07-2026 estate-wide sweep).
    """
    if isinstance(level, int):
        return level
    return _LOG_LEVELS.get(str(level).upper(), logging.INFO)


def log(message, level="INFO"):
    indigo.server.log(f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]}] {message}", level=_lvl(level))


def as_bool(value, default=False):
    """Coerce a pluginPrefs / pluginProps value to a real bool.

    Indigo re-serialises a saved dialog's checkbox as the STRING "false", and
    bool("false") is True — so every checkbox read has to go through this.
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("true", "yes", "on", "1"):
        return True
    if text in ("false", "no", "off", "0", ""):
        return False
    return default


def normalise_mac(raw):
    """Convert any MAC representation to 12-char uppercase hex with no separators."""
    if not raw:
        return ""
    return "".join(c for c in raw.upper() if c in "0123456789ABCDEF")[:12]


def _txt_text(value):
    """An mDNS TXT key or value as text; bad bytes become U+FFFD, never an error."""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value if value is not None else ""


def parse_ignore_list(raw):
    """Parse the Configure dialog's 'Ignore these devices' field.

    Tokens are comma or space separated. A token that is a MAC in any common
    notation (AABBCC001122, aa:bb:cc:00:11:22, aa-bb-cc-00-11-22) is stored
    normalised; anything else is kept as a lower-cased hostname or IP token.
    A trailing '.local' is stripped so 'slzb-06.local' and 'slzb-06' both
    match. Blank or junk input yields an empty set — never raises.
    """
    tokens = set()
    for tok in (raw or "").replace(",", " ").split():
        bare = tok.replace(":", "").replace("-", "")
        if len(bare) == 12 and all(c in "0123456789abcdefABCDEF" for c in bare):
            tokens.add(bare.upper())
        else:
            host = tok.lower().rstrip(".")
            if host.endswith(".local"):
                host = host[: -len(".local")]
            if host:
                tokens.add(host)
    return tokens


def is_valid_state_id(key):
    """Indigo state IDs: ASCII alphanumeric only, must start with a letter."""
    if not key or not key[0].isascii() or not key[0].isalpha():
        return False
    return all(c.isascii() and c.isalnum() for c in key)


# State IDs a dynamic entity state must never take. Two groups:
#   * declared — every state declared in Devices.xml across our device types.
#     A firmware entity called "Status" would otherwise land on top of the
#     connection status the plugin writes.
#   * native — Indigo's own reserved property names. Writes to these are
#     silently routed to the native property and never appear as custom states.
# The four node-info states (ipAddress, macAddress, boardModel, esphomeVersion)
# are deliberately NOT reserved — a firmware entity of the same name is welcome
# to own them, and _write_node_info_states stands aside when one does.
DECLARED_STATE_IDS = {
    "connected", "status", "lastSeen", "colorTemp", "oscillating", "direction",
    "currentOperation", "action", "preset", "lockState",
    # v0.11.0: written on every node device when the node sends a call
    "lastNodeCall", "lastNodeCallData",
    # 0.12.0: the level a light last had while on, for Turn On to restore
    "lastOnLevel",
}

RESERVED_NATIVE_STATE_IDS = {
    "batteryLevel", "onOffState", "sensorValue", "brightnessLevel",
    "hvacOperationMode", "temperatureInput1", "setpointHeat", "setpointCool",
    "redLevel", "greenLevel", "blueLevel", "whiteLevel",
}

# Preferred substitutes for reserved names, so the obvious sensor still lands
# somewhere sensible rather than being suffixed into "batteryLevel2".
RESERVED_STATE_ID_REMAP = {
    "batteryLevel": "battery",
    "sensorValue":  "reading",
    "onOffState":   "onOff",
}


# ESPHome sensor device_classes that mark a node as a METER rather than a
# controllable device. When a node carries any of these AND its only "control"
# is a status LED, the node is classified as an esphomeSensor — not a light.
# (Fixes relay-less power-monitor plugs being mistaken for dimmers.)
METERING_DEVICE_CLASSES = {
    "power", "energy", "apparent_power", "reactive_power",
    "current", "voltage", "power_factor", "frequency",
}

# device_class priority for choosing a sensor node's HEADLINE value — the one
# routed to the native Indigo sensorValue. First match wins.
HEADLINE_DEVICE_CLASS_PRIORITY = [
    "power", "energy", "temperature", "humidity", "illuminance",
    "pressure", "carbon_dioxide", "voltage", "current",
    "battery", "signal_strength",
]


def _entity_category_int(entity):
    """ESPHome EntityCategory as an int: 0=NONE, 1=CONFIG, 2=DIAGNOSTIC."""
    try:
        return int(getattr(entity, "entity_category", 0) or 0)
    except (TypeError, ValueError):
        return 0


def node_has_metering(entities):
    """True if the node exposes a power/energy-style sensor — i.e. it's a meter."""
    from aioesphomeapi import SensorInfo
    for e in entities:
        if isinstance(e, SensorInfo) and \
           (getattr(e, "device_class", "") or "").lower() in METERING_DEVICE_CLASSES:
            return True
    return False


def light_is_status_only(light, entities):
    """A Light should not be a node's PRIMARY device type when it's plainly a
    status indicator rather than a controllable lamp:
      - it's flagged CONFIG/DIAGNOSTIC, or
      - the node is a power meter (power/energy sensors present) — then the
        light is the plug's status LED and the node's purpose is metering.
    Genuinely metered smart lamps (rare) are handled by a manual override."""
    if _entity_category_int(light) != 0:
        return True
    return node_has_metering(entities)


def pick_headline_sensor(entities):
    """Choose the sensor whose value becomes a sensor-node's native sensorValue.
    Prefers a meaningful device_class (power, temperature, …), skips diagnostic
    sensors, then falls back to the first sensor with a unit, then the first
    sensor. Returns the SensorInfo, or None if the node has no numeric sensor."""
    from aioesphomeapi import SensorInfo
    all_sensors = [e for e in entities if isinstance(e, SensorInfo)]
    if not all_sensors:
        return None
    sensors = [e for e in all_sensors if _entity_category_int(e) == 0] or all_sensors
    by_class = {}
    for e in sensors:
        dc = (getattr(e, "device_class", "") or "").lower()
        by_class.setdefault(dc, e)
    for dc in HEADLINE_DEVICE_CLASS_PRIORITY:
        if dc in by_class:
            return by_class[dc]
    for e in sensors:
        if getattr(e, "unit_of_measurement", "") or "":
            return e
    return sensors[0]


# ============================================================
# v0.11.0: entity kinds, entity devices, node actions, logs
# ============================================================

# (aioesphomeapi Info class name, kind) in isinstance order. The first twelve
# are the kinds read since 0.4.0. The rest were added in 0.11.0 and are mapped
# in a second pass, after the original twelve, so an existing node keeps every
# state ID it already had even when a new-kind entity shares a name with an old
# one. Classes are looked up by name so an older aioesphomeapi that lacks one
# simply skips that kind.
ENTITY_KINDS_ORIGINAL = (
    ("LockInfo",         "lock"),
    ("ClimateInfo",      "climate"),
    ("SwitchInfo",       "switch"),
    ("LightInfo",        "light"),
    ("FanInfo",          "fan"),
    ("CoverInfo",        "cover"),
    ("SensorInfo",       "sensor"),
    ("TextSensorInfo",   "text"),
    ("BinarySensorInfo", "binary"),
    ("NumberInfo",       "number"),
    ("SelectInfo",       "select"),
    ("ButtonInfo",       "button"),
)
ENTITY_KINDS_ADDED = (
    ("ValveInfo",             "valve"),
    ("SirenInfo",             "siren"),
    ("AlarmControlPanelInfo", "alarm"),
    ("MediaPlayerInfo",       "media"),
    ("TextInfo",              "textinput"),
    ("EventInfo",             "event"),
    ("UpdateInfo",            "update"),
    ("DateInfo",              "date"),
    ("TimeInfo",              "time"),
    ("DateTimeInfo",          "datetime"),
)

_ADDED_KIND_NAMES = frozenset(k for _, k in ENTITY_KINDS_ADDED)

# A kind that writes more than one state on the node device claims these
# suffixed IDs too, at the same time as its own, so a later entity whose name
# happens to end the same way cannot overwrite them.
STATE_SUFFIXES = {
    "light":  ("Level",),
    "fan":    ("Level",),
    "cover":  ("Level",),
    "valve":  ("Level",),
    "media":  ("Volume",),
    "update": ("Available",),
}

# Kinds that can be controlled, and the Indigo device type a further entity of
# that kind gets of its own. The node's primary entity is controlled through the
# node device itself and never gets a second device.
ENTITY_DEVICE_TYPE_FOR_KIND = {
    "switch":  "esphomeEntitySwitch",
    "light":   "esphomeEntityLight",
    "fan":     "esphomeEntityFan",
    "cover":   "esphomeEntityCover",
    "lock":    "esphomeEntityLock",
    "climate": "esphomeEntityClimate",
    "valve":   "esphomeEntityValve",
    "siren":   "esphomeEntitySiren",
    "alarm":   "esphomeEntityAlarmPanel",
    "media":   "esphomeEntityMediaPlayer",
}
ENTITY_DEVICE_TYPES = frozenset(ENTITY_DEVICE_TYPE_FOR_KIND.values())

# Kind of entity behind each of our device types (node and entity devices).
KIND_FOR_DEVICE_TYPE = {
    "esphomeSwitch":  "switch",
    "esphomeLight":   "light",
    "esphomeFan":     "fan",
    "esphomeCover":   "cover",
    "esphomeLock":    "lock",
    "esphomeClimate": "climate",
}
KIND_FOR_DEVICE_TYPE.update({t: k for k, t in ENTITY_DEVICE_TYPE_FOR_KIND.items()})

# Entity device types not yet seen working on real hardware. Creating one logs a
# line asking for a report (the "Plugin scope" rule, 07-Dec-2026).
UNPROVEN_ENTITY_DEVICE_TYPES = ENTITY_DEVICE_TYPES

# Kinds the Control an Entity action can drive.
CONTROLLABLE_KINDS = frozenset(ENTITY_DEVICE_TYPE_FOR_KIND) - {"climate", "alarm"}

_ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# ESPHome log levels (aioesphomeapi LogLevel values), kept here so the helpers
# work where aioesphomeapi is stubbed; a test pins them to the library.
ESP_LOG_ERROR   = 1
ESP_LOG_WARN    = 2
ESP_LOG_INFO    = 3
ESP_LOG_CONFIG  = 4
ESP_LOG_DEBUG   = 5

# The per-device "Forward this node's log" level menu -> the ESPHome level asked for.
NODE_LOG_LEVELS = {
    "error":   ESP_LOG_ERROR,
    "warning": ESP_LOG_WARN,
    "info":    ESP_LOG_CONFIG,     # INFO plus the CONFIG lines a node prints at boot
    "debug":   ESP_LOG_DEBUG,
}
DEFAULT_NODE_LOG_LEVEL = "warning"
NODE_LOG_MAX_CHARS     = 500


def node_log_level(value):
    """The ESPHome log level to subscribe at, from the device's menu value."""
    return NODE_LOG_LEVELS.get(str(value or "").strip().lower(),
                               NODE_LOG_LEVELS[DEFAULT_NODE_LOG_LEVEL])


def node_log_line(raw):
    """A node's log message as plain text: bytes decoded, colour codes removed,
    trailing whitespace dropped and the length capped. "" if nothing is left."""
    if isinstance(raw, (bytes, bytearray)):
        text = bytes(raw).decode("utf-8", errors="replace")
    else:
        text = str(raw if raw is not None else "")
    text = _ANSI_ESCAPE.sub("", text).strip()
    if len(text) > NODE_LOG_MAX_CHARS:
        text = text[:NODE_LOG_MAX_CHARS] + "..."
    return text


def indigo_level_for_node_log(esp_level):
    """Python logging level for a forwarded node line: the node's errors and
    warnings keep their weight, everything else is Info."""
    try:
        lvl = int(esp_level)
    except (TypeError, ValueError):
        return logging.INFO
    if lvl == ESP_LOG_ERROR:
        return logging.ERROR
    if lvl == ESP_LOG_WARN:
        return logging.WARNING
    return logging.INFO


def update_status_text(state):
    """Plain-English summary of an ESPHome update entity's state."""
    current = str(getattr(state, "current_version", "") or "")
    latest  = str(getattr(state, "latest_version", "") or "")
    if getattr(state, "in_progress", False):
        progress = getattr(state, "progress", None)
        if getattr(state, "has_progress", False) and progress is not None:
            try:
                return f"Installing, {int(round(float(progress)))}% done"
            except (TypeError, ValueError):
                pass
        return "Installing"
    if latest and current and latest != current:
        return f"Version {latest} is available (running {current})"
    if current:
        return f"Up to date ({current})"
    return "Unknown"


def update_is_available(state):
    current = str(getattr(state, "current_version", "") or "")
    latest  = str(getattr(state, "latest_version", "") or "")
    return bool(latest and current and latest != current)


def date_text(state):
    try:
        return f"{int(state.year):04d}-{int(state.month):02d}-{int(state.day):02d}"
    except (TypeError, ValueError, AttributeError):
        return ""


def time_text(state):
    try:
        return f"{int(state.hour):02d}:{int(state.minute):02d}:{int(state.second):02d}"
    except (TypeError, ValueError, AttributeError):
        return ""


def datetime_text(state):
    """An ESPHome date-time (seconds since 1970, UTC) as local 'YYYY-MM-DD HH:MM:SS'."""
    try:
        epoch = int(state.epoch_seconds)
    except (TypeError, ValueError, AttributeError):
        return ""
    try:
        return datetime.fromtimestamp(epoch).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return ""


def parse_entity_date_time(kind, text):
    """Parse the Set Date or Time action's value for a date, time or datetime
    entity. Returns the keyword arguments for the matching aioesphomeapi command,
    or raises ValueError with a sentence that says what was expected."""
    text = (text or "").strip()
    if kind == "date":
        try:
            d = datetime.strptime(text, "%Y-%m-%d")
        except ValueError:
            raise ValueError("Enter a date as YYYY-MM-DD, for example 2026-12-25.") from None
        return {"year": d.year, "month": d.month, "day": d.day}
    if kind == "time":
        for fmt in ("%H:%M:%S", "%H:%M"):
            try:
                t = datetime.strptime(text, fmt)
                return {"hour": t.hour, "minute": t.minute, "second": t.second}
            except ValueError:
                continue
        raise ValueError("Enter a time as HH:MM or HH:MM:SS, for example 07:30.")
    if kind == "datetime":
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                dt = datetime.strptime(text, fmt)
                # Local wall-clock time, as the user typed it; ESPHome wants UTC seconds.
                return {"epoch_seconds": int(dt.timestamp())}
            except ValueError:
                continue
        raise ValueError("Enter a date and time as YYYY-MM-DD HH:MM, for example 2026-12-25 07:30.")
    raise ValueError(f"'{kind}' is not a date, time or date-time entity.")


# aioesphomeapi UserServiceArgType values, by name (pinned to the library by a test).
_ARG_TYPE_NAMES = {
    0: "bool", 1: "int", 2: "float", 3: "string",
    4: "bool[]", 5: "int[]", 6: "float[]", 7: "string[]",
}


def node_action_arg_type(arg_type):
    """'int', 'string[]' and so on, from an aioesphomeapi UserServiceArgType."""
    name = getattr(arg_type, "name", None)
    if isinstance(name, str) and name:
        base = name.lower().replace("_array", "[]")
        return base
    try:
        return _ARG_TYPE_NAMES.get(int(arg_type), "string")
    except (TypeError, ValueError):
        return str(arg_type or "string").lower()


def _coerce_scalar(type_name, text, arg_name):
    text = text.strip()
    if type_name == "bool":
        low = text.lower()
        if low in ("true", "yes", "on", "1"):
            return True
        if low in ("false", "no", "off", "0"):
            return False
        raise ValueError(f"'{arg_name}' must be true or false, not '{text}'.")
    if type_name == "int":
        try:
            return int(text)
        except ValueError:
            raise ValueError(f"'{arg_name}' must be a whole number, not '{text}'.") from None
    if type_name == "float":
        try:
            v = float(text)
        except ValueError:
            raise ValueError(f"'{arg_name}' must be a number, not '{text}'.") from None
        if not math.isfinite(v):
            raise ValueError(f"'{arg_name}' must be a finite number, not '{text}'.")
        return v
    return text


def parse_node_action_args(text, arg_specs, check_types=True):
    """Parse the Run Node Action argument line against the action's arguments.

    text is 'name=value; other=value'. An array argument takes comma-separated
    values. arg_specs is [{"name": ..., "type": "int" | "string[]" | ...}].
    Returns (values, errors): values is a dict ready for execute_service, errors a
    list of sentences. With check_types False (a value still holds an Indigo
    %%...%% substitution) only the names are checked.
    """
    values, errors, given = {}, [], {}
    for part in (text or "").split(";"):
        if not part.strip():
            continue
        if "=" not in part:
            errors.append(f"'{part.strip()}' needs the form name=value.")
            continue
        name, _, value = part.partition("=")
        given[name.strip()] = value
    known = {a.get("name") for a in arg_specs}
    for name in given:
        if name not in known:
            errors.append(f"The action takes no argument called '{name}'.")
    for spec in arg_specs:
        name = spec.get("name", "")
        type_name = spec.get("type", "string")
        if name not in given:
            errors.append(f"The action needs a value for '{name}'.")
            continue
        raw = given[name]
        if not check_types:
            values[name] = raw.strip()
            continue
        try:
            if type_name.endswith("[]"):
                base = type_name[:-2]
                items = [i for i in raw.split(",") if i.strip() != ""]
                values[name] = [_coerce_scalar(base, i, name) for i in items]
            else:
                values[name] = _coerce_scalar(type_name, raw, name)
        except ValueError as exc:
            errors.append(str(exc))
    return values, errors


def finite_float(value):
    """value as a finite float, or None for anything else: blank, text, nan,
    inf, or a number too large for a float. One gate for every level, volume,
    duration, setpoint and number a user can type or a variable can hold."""
    if isinstance(value, bool):
        return None
    try:
        num = float(str(value).strip()) if isinstance(value, str) else float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return num if math.isfinite(num) else None


def entity_slot(mac, key, device_id=0):
    """The plugin's identity for one entity on one node: (mac, key) on the
    main device, (mac, key, device_id) on an ESPHome sub-device. Two
    sub-devices may carry entities with the same key (aioesphomeapi's
    build_unique_id namespaces them by device_id), so the key alone is not
    enough there; keeping the 2-tuple for device 0 leaves every existing
    entity device where it was."""
    try:
        key = int(key)
    except (TypeError, ValueError):
        key = 0
    try:
        device_id = int(device_id or 0)
    except (TypeError, ValueError):
        device_id = 0
    return (mac, key, device_id) if device_id else (mac, key)


def entity_command(kind, key, op, props=None, device_id=0):
    """The aioesphomeapi call that carries out `op` on one entity.

    op is "on", "off", "stop", or ("level", 0-100). For a cover or valve "on"
    means open and "off" closed; for a media player "on" plays and "off"
    pauses (or stops, where the player cannot pause). props are the entity's
    capabilities (supportsPosition, supportsStop, supportsPause, speedLevels).
    device_id is the ESPHome sub-device the entity belongs to (0 for the node
    itself); it goes with the command only when it is not 0.
    Returns (method name, kwargs), or None when the op does not apply.
    """
    call = _entity_command(kind, key, op, props)
    if call is None:
        return None
    try:
        device_id = int(device_id or 0)
    except (TypeError, ValueError):
        device_id = 0
    if device_id:
        call[1]["device_id"] = device_id
    return call


def _entity_command(kind, key, op, props=None):
    props = props or {}
    key = int(key)
    level = None
    if isinstance(op, tuple) and len(op) == 2 and op[0] == "level":
        num = finite_float(op[1])
        if num is None:
            return None
        level = max(0, min(100, int(round(num))))
        op = "level"
    if kind == "switch":
        if op in ("on", "off"):
            return "switch_command", {"key": key, "state": op == "on"}
        return None
    if kind == "siren":
        if op in ("on", "off"):
            return "siren_command", {"key": key, "state": op == "on"}
        return None
    if kind == "light":
        if op == "on":
            return "light_command", {"key": key, "state": True}
        if op == "off":
            # Brightness goes with the off, as on the node device: some light
            # types drop a bare state=False.
            return "light_command", {"key": key, "state": False, "brightness": 0.0}
        if op == "level":
            return "light_command", {"key": key, "state": level > 0, "brightness": level / 100.0}
        return None
    if kind == "fan":
        if op in ("on", "off"):
            return "fan_command", {"key": key, "state": op == "on"}
        if op == "level":
            kwargs = {"key": key, "state": level > 0}
            try:
                speeds = int(props.get("speedLevels") or 0)
            except (TypeError, ValueError):
                speeds = 0
            if speeds > 0 and level > 0:
                kwargs["speed_level"] = max(1, min(speeds, int(round(level * speeds / 100))))
            return "fan_command", kwargs
        return None
    if kind in ("cover", "valve"):
        method = "cover_command" if kind == "cover" else "valve_command"
        if op == "on":
            return method, {"key": key, "position": 1.0}
        if op == "off":
            return method, {"key": key, "position": 0.0}
        if op == "stop":
            if not as_bool(props.get("supportsStop", True), True):
                return None
            return method, {"key": key, "stop": True}
        if op == "level":
            if kind == "valve" and not as_bool(props.get("supportsPosition", False)) \
               and level not in (0, 100):
                return None
            return method, {"key": key, "position": level / 100.0}
        return None
    if kind == "lock":
        from aioesphomeapi import LockCommand
        if op == "on":
            return "lock_command", {"key": key, "command": LockCommand.LOCK}
        if op == "off":
            return "lock_command", {"key": key, "command": LockCommand.UNLOCK}
        return None
    if kind == "media":
        from aioesphomeapi import MediaPlayerCommand
        if op == "on":
            return "media_player_command", {"key": key, "command": MediaPlayerCommand.PLAY}
        if op == "off":
            cmd = MediaPlayerCommand.PAUSE if as_bool(props.get("supportsPause", False)) \
                else MediaPlayerCommand.STOP
            return "media_player_command", {"key": key, "command": cmd}
        if op == "stop":
            return "media_player_command", {"key": key, "command": MediaPlayerCommand.STOP}
        if op == "level":
            return "media_player_command", {"key": key, "volume": level / 100.0}
        return None
    return None


_MEDIA_ON_NAMES = ("PLAYING", "ANNOUNCING")
_LOCK_ON_VALUES = (1, 4, 5)     # LOCKED, LOCKING, UNLOCKING (as the state writers)


def entity_is_on(kind, state):
    """Is this entity on (open, locked, playing) according to the last state
    object it sent? None when the state cannot say, so a Toggle refuses rather
    than guess."""
    if state is None or getattr(state, "missing_state", False):
        return None
    if kind in ("switch", "siren", "light", "fan"):
        value = getattr(state, "state", None)
        return None if value is None else bool(value)
    if kind in ("cover", "valve"):
        pos = finite_float(getattr(state, "position", None))
        return None if pos is None else pos > 0
    if kind == "lock":
        value = getattr(state, "state", None)
        try:
            value = int(value)
        except (TypeError, ValueError):
            return None
        if value in _LOCK_ON_VALUES:
            return True
        return False if value in (2, 6, 7) else None    # UNLOCKED, OPENING, OPEN
    if kind == "media":
        name = enum_name(getattr(state, "state", None)).upper()
        if not name or name == "NONE":
            return None
        return name in _MEDIA_ON_NAMES
    return None


def entity_value_is_on(kind, value):
    """The same question asked of the node device's custom state for an
    entity: a bool for most kinds, the state's name for a media player.
    None when unknown."""
    if value is None or value == "":
        return None
    if kind == "media":
        text = str(value).strip().upper()
        if not text or text == "NONE":
            return None
        return text in _MEDIA_ON_NAMES
    if isinstance(value, str):
        return as_bool(value, None) if value.strip().lower() in (
            "true", "false", "yes", "no", "on", "off", "1", "0") else None
    return bool(value)


def ota_image_problem(path):
    """Why the file at path is not an ESPHome firmware image, or ''. An ESP32
    or ESP8266 app image starts with the byte 0xE9; ESPHome also uploads a
    gzip-compressed image (it starts 1F 8B) to an ESP8266."""
    try:
        with open(path, "rb") as f:
            head = f.read(2)
    except OSError as exc:
        return f"Could not read the file: {exc}"
    if head[:1] == b"\xe9" or head == b"\x1f\x8b":
        return ""
    return ("That is not an ESPHome firmware image (it does not start the way an ESP32 "
            "or ESP8266 image does). Use firmware.ota.bin or firmware.bin from esphome compile.")


def entity_kind(entity, kinds=None):
    """The kind string for an aioesphomeapi EntityInfo, or None."""
    import aioesphomeapi as _api
    for cls_name, kind in (kinds or (ENTITY_KINDS_ORIGINAL + ENTITY_KINDS_ADDED)):
        cls = getattr(_api, cls_name, None)
        if cls is not None and isinstance(entity, cls):
            return kind
    return None


# The ESPHome platform behind each kind, by the name aioesphomeapi gives its
# Info class without "Info" ("Switch", "BinarySensor", "Lock"...). A state class
# carries the same name with "State" or "EntityState" in its place, which is how
# a state packet is matched to the right entity when two platforms on one node
# happen to share a key (a key is unique only within its platform).
_KIND_FOR_PLATFORM = {
    cls_name[: -len("Info")]: kind
    for cls_name, kind in ENTITY_KINDS_ORIGINAL + ENTITY_KINDS_ADDED
}


def esphome_platform(obj):
    """The ESPHome platform name of an Info or State object, e.g. "Switch"."""
    name = type(obj).__name__
    for suffix in ("EntityState", "State", "Info"):
        if name.endswith(suffix) and name != suffix:
            return name[: -len(suffix)]
    return name


def state_kind(state):
    """The kind (as in entityKeyMap) a state packet belongs to, or None if unknown."""
    return _KIND_FOR_PLATFORM.get(esphome_platform(state))


def _is_secondary_control(entity):
    """A CONFIG or DIAGNOSTIC entity, or one the firmware hides by default."""
    return _entity_category_int(entity) != 0 or bool(getattr(entity, "disabled_by_default", False))


# ============================================================
# Plugin
# ============================================================

class Plugin(indigo.PluginBase):

    def __init__(self, pluginId, pluginDisplayName, pluginVersion, pluginPrefs):
        super().__init__(pluginId, pluginDisplayName, pluginVersion, pluginPrefs)

        self.timestamp_enabled = as_bool(pluginPrefs.get("timestampEnabled", True), True)
        if install_timestamp_filter:
            self._ts_filter = install_timestamp_filter(self, enabled=self.timestamp_enabled)
        else:
            self._ts_filter = None

        self._apply_log_level(pluginPrefs.get("logLevel", "INFO"))

        # Discovery cache: mac -> {hostname, ip, port, name, first_seen}
        self.discovered = {}

        # Per-device connection state: mac -> {client, task, info, entities:{key:info}}
        self.connections = {}

        # Indigo device cache: mac -> indigo.Device for the node device
        self.nodes_by_mac = {}

        # Event triggers
        self.event_triggers = {}

        # v0.11.0: (mac, entity key) -> Indigo device id of an entity device,
        # and the nodes whose deleted entity devices should be made again.
        self.entity_devs = {}
        self._remake_entity_devices = set()
        # W2 (0.12.0): entity slots whose device could not be made (reported
        # once per run), per-node log forwarding allowances, nodes being
        # flashed over the air (mac -> time the upload began), and duplicate
        # devices already warned about.
        self._entity_create_failed = set()
        self._node_log_buckets = {}
        self._ota_flashing = {}
        self._duplicate_warned = set()

        # asyncio loop + thread (set in startup)
        self.async_loop = None
        self.async_thread = None
        self.async_started = threading.Event()
        # Set inside the loop by _async_main; shutdown() sets it to end the
        # loop cleanly (never loop.stop(), which leaves tasks pending).
        self._loop_stop_event = None
        # True from the moment shutdown begins, so a connect task never reads
        # its own clean stop as the node dropping.
        self._stopping = False
        # The loop thread came up and later ended while the plugin still runs:
        # runConcurrentThread reports it once.
        self._async_good_start = False
        self._async_death_reported = False
        # One AsyncZeroconf for the life of the loop; a rescan replaces only the
        # browser (a new engine per rescan leaked port 5353 sockets).
        self._zc = None
        self._zc_browser = None
        # mac -> monotonic time until which "no node device" is believed.
        self._no_node_until = {}
        # mac -> (entityKeyMap text, parsed map), so a state packet does not
        # parse the whole map again when it has not changed.
        self._em_cache = {}
        # MACs whose node device could not be created because of its name,
        # warned about once per run.
        self._name_clash_warned = set()
        # MACs whose node reported a different MAC from its advertisement,
        # warned about once per run.
        self._identity_warned = set()
        # Monotonic clock, an attribute so tests can wind it on.
        self._monotonic = time.monotonic

        # Strong references to the per-device connection tasks. asyncio only
        # holds a weak reference, so a task nobody keeps can be collected
        # mid-flight and the connection silently disappears.
        self._connect_tasks = set()

        # Nodes we've stopped retrying:
        # mac -> {"reason", "since", "failures", "device_id"}
        # device_id is the Indigo device that existed when it was parked, so the
        # sweep can tell a NEW device (worth an immediate retry) from the one
        # that was there all along.
        self.parked = {}

        # Nodes found to speak plaintext. Once a node has said so, NO key source
        # (device, migration snapshot or plugin default) is offered to it again,
        # or clearing one key just hands it the next and the retry never ends.
        # Lifted when the node asks for encryption, or a key is typed on its device.
        self.plaintext_nodes = set()

        # Config
        self.auto_create_nodes = as_bool(pluginPrefs.get("autoCreateDevices", True), True)
        self.create_entity_devices = as_bool(pluginPrefs.get("createEntityDevices", True), True)
        self.voltage_deadband  = parse_deadband(pluginPrefs.get("voltageDeadband", DEFAULT_VOLTAGE_DEADBAND))
        self.default_encryption_key = self._resolve_default_key(pluginPrefs)

        # Never probe these: MACs / hostnames / IPs from the Configure dialog.
        # For hardware that advertises _esphomelib._tcp but isn't an ESPHome
        # node (the SMLIGHT case in the adaptive-tier comment above).
        self.ignored_tokens = parse_ignore_list(pluginPrefs.get("ignoredDevices", ""))
        self._ignore_conflict_warned = set()   # one warning per conflicting MAC

        # Startup banner moved to showPluginInfo on demand (revised 25-May-2026 per Jay).

    def _resolve_default_key(self, prefs):
        """Default API encryption key: IndigoSecrets.py first, PluginConfig second."""
        key = (ESPHOME_DEFAULT_ENCRYPTION_KEY or "").strip()
        if key:
            return key
        return (prefs.get("defaultEncryptionKey", "") or "").strip()

    def _apply_log_level(self, level_name):
        """Apply the Configure dialog's Log Level to the Indigo log handler.

        Without this the setting was stored and ignored — debug lines never
        reached the event log whatever the user picked.
        """
        level = _lvl(level_name or "INFO")
        handler = getattr(self, "indigo_log_handler", None)
        if handler is not None:
            try:
                handler.setLevel(level)
            except Exception:
                pass
        logger = getattr(self, "logger", None)
        if logger is not None:
            try:
                logger.setLevel(min(level, logging.INFO))
            except Exception:
                pass

    # --------------------------------------------------------
    # Lifecycle
    # --------------------------------------------------------

    def startup(self):
        # Verify dependencies imported cleanly
        try:
            import aioesphomeapi  # noqa: F401
            import zeroconf       # noqa: F401
        except Exception as exc:
            # Not only ImportError: a half-installed package can raise anything
            # while it loads, and that used to abort startup with a raw traceback.
            self.logger.error(
                f"Required dependency not installed or broken: {exc}. "
                "Plugin will not function. Check requirements.txt processing."
            )
            return

        # One-shot v0.4.0 migration: pre-v0.4.0 plugin created one Indigo
        # device per ESPHome entity (often 20+ devices per node). v0.4.0
        # switches to one Indigo device per ESPHome node (Tasmota-style)
        # with all entities as custom states on that single device. Wipe
        # all legacy devices; mDNS discovery will recreate them correctly.
        self._migrate_to_v040()

        # Start the asyncio loop in a dedicated thread
        self.async_loop = asyncio.new_event_loop()
        self.async_thread = threading.Thread(
            target=self._run_async_loop,
            name="ESPHomeAsync",
            daemon=True,
        )
        self.async_thread.start()

        # The thread runs _async_main to completion; _async_main sets
        # async_started once its stop event exists.
        if not self.async_started.wait(timeout=5):
            self.logger.error("asyncio event loop failed to start within 5s")
            return
        self._async_good_start = True
        self.logger.info("ESPHome Bridge async loop running")

    def _migrate_to_v040(self):
        """One-shot migration from v0.3.x to v0.4.0.

        Pre-v0.4.0 the plugin created one Indigo device per ESPHome entity
        (typically 20+ devices per node — Power, Voltage, Energy, IP Address,
        MAC Address, ...). v0.4.0 collapses that to one Indigo device per
        ESPHome node (Tasmota-style), with all the per-entity values as
        custom states on that one device.

        Migration:
          1. Snapshot encryptionKey from every existing esphomeNode device
             into pluginPrefs.migration_v040_saved_keys so they can be
             restored when the new node devices are auto-recreated on
             mDNS discovery.
          2. Delete ALL devices that belong to this plugin. The next mDNS
             round will recreate them with the v0.4.0 model.
          3. Mark migration complete in pluginPrefs.migrated_v040 so we
             never run again.
        """
        if as_bool(self.pluginPrefs.get("migrated_v040", False)):
            return
        saved_keys = {}
        ids_to_delete = []
        for dev in indigo.devices.iter(self.pluginId):
            # Preserve encryption keys keyed on MAC (the node device's address)
            if dev.deviceTypeId == "esphomeNode":
                key = (dev.pluginProps.get("encryptionKey", "") or "").strip()
                if key:
                    saved_keys[dev.address] = key
            if self._is_legacy_device(dev):
                ids_to_delete.append((dev.id, dev.name))
        try:
            # Merge, never replace: a replay after a lost migrated_v040 flag must
            # not throw away a key an earlier run saved.
            merged = self._migration_saved_keys()
            merged.update(saved_keys)
            self.pluginPrefs["migration_v040_saved_keys"] = json.dumps(merged)
        except Exception as exc:
            self.logger.debug(f"failed to save migration keys: {exc}")
        deleted = 0
        for dev_id, name in ids_to_delete:
            try:
                indigo.device.delete(dev_id)
                deleted += 1
            except Exception as exc:
                self.logger.warning(f"failed to delete legacy device {name} (id={dev_id}): {exc}")
        self.pluginPrefs["migrated_v040"] = True
        if deleted:
            self.logger.warning(
                f"=== v0.4.0 migration: deleted {deleted} legacy device(s); "
                f"preserved {len(saved_keys)} encryption key(s). "
                "New one-per-node devices will be created on next mDNS discovery. ==="
            )

    # Device types only the pre-v0.4.0 one-device-per-entity model ever created.
    _LEGACY_ONLY_TYPES = {
        "esphomeBinarySensor", "esphomeNumber", "esphomeSelect", "esphomeText",
    }

    def _is_legacy_device(self, dev):
        """True only for a device built by the pre-v0.4.0 one-per-entity model.

        The migration flag lives in pluginPrefs, and preferences are only
        flushed to disk on a graceful shutdown — so a crash could lose it and
        run the migration a second time. Deleting only genuinely legacy devices
        makes that replay harmless instead of wiping a working device set.
        """
        if dev.deviceTypeId in self._LEGACY_ONLY_TYPES:
            return True
        # Legacy entity devices used a compound "<mac>_<entitykey>" address;
        # the v0.4.0 model addresses a node by its bare MAC.
        return "_" in (dev.address or "")

    # ========== v0.4.0 helpers: classify + map entities to states ==========

    _STATE_ID_OVERRIDES = {
        # entity_name -> state_id when the default camelCase isn't ideal
        "IP Address":            "ipAddress",
        "Mac Address":           "macAddress",
        "MAC Address":           "macAddress",
        "WiFi Signal dB":        "wifiSignalDb",
        "WiFi Signal Percent":   "wifiSignalPercent",
        "Connected SSID":        "connectedSsid",
        "Total Energy":          "totalEnergy",
        "Total Energy Since Boot": "totalEnergySinceBoot",
        "Last Restart":          "lastRestart",
        "Status LED":            "statusLed",
        "Power Factor":          "powerFactor",
        "Apparent Power":        "apparentPower",
        "Reactive Power":        "reactivePower",
    }

    # Priority list: first entity-info class found on a node becomes the
    # node's primary control type. Lock wins over Climate, Climate over
    # Switch, etc. — the rationale is "what the user most-likely cares
    # about controlling". If a node has none of these, it becomes a
    # plain esphomeNode (info-only, sensor states still attached).
    _PRIMARY_TYPE_PRIORITY = [
        ("LockInfo",    "esphomeLock"),
        ("ClimateInfo", "esphomeClimate"),
        ("SwitchInfo",  "esphomeSwitch"),
        ("LightInfo",   "esphomeLight"),
        ("FanInfo",     "esphomeFan"),
        ("CoverInfo",   "esphomeCover"),
    ]

    _OUR_DEVICE_TYPES = {
        "esphomeNode", "esphomeSensor", "esphomeSwitch", "esphomeLight",
        "esphomeFan", "esphomeCover", "esphomeClimate", "esphomeLock",
    }

    def _to_state_id(self, name):
        """Convert ESPHome entity name to a valid Indigo state ID.

        Indigo rules (discovered the hard way in Zigbee2MQTTBridge v1.7):
          - camelCase ASCII only — NO underscores even though XML allows them
          - must start with a letter, all chars alnum
          - pluginProps keys (and state IDs) must not begin with `_`
        """
        if name in self._STATE_ID_OVERRIDES:
            return self._STATE_ID_OVERRIDES[name]
        parts = [p for p in re.split(r"[^A-Za-z0-9]+", name or "") if p]
        if not parts:
            return ""
        out = parts[0][0].lower() + parts[0][1:] if parts[0] else ""
        for p in parts[1:]:
            if not p:
                continue
            out += p[0].upper() + p[1:].lower() if len(p) > 1 else p.upper()
        out = "".join(c for c in out if c.isascii() and c.isalnum())
        if not out or not out[0].isalpha():
            out = "x" + out
        return out

    def _allocate_state_id(self, base, used_ids, needs_level=False, suffixes=None):
        """Pick a free state ID for an entity.

        Reserved native names get a sensible substitute first (a "Battery Level"
        sensor becomes `battery`, never the reserved `batteryLevel`), then any
        remaining clash is settled with a numeric suffix. `suffixes` are the
        extra IDs the entity writes beside its own ("Level", "Volume"...), which
        must be free too; needs_level=True is the old spelling of ("Level",).
        """
        suffixes = tuple(suffixes or ()) + (("Level",) if needs_level and "Level" not in (suffixes or ()) else ())

        def _clashes(cid):
            return cid in used_ids or any(cid + sfx in used_ids for sfx in suffixes)

        candidate = base
        if candidate in RESERVED_NATIVE_STATE_IDS:
            remapped = RESERVED_STATE_ID_REMAP.get(candidate)
            if remapped and not _clashes(remapped):
                return remapped
        n = 2
        while _clashes(candidate):
            candidate = f"{base}{n}"
            n += 1
        return candidate

    def _format_seconds(self, secs):
        """Format an integer seconds value as 'Xd Xh Xm Xs', matching the
        style Athom's text-uptime sensor uses ('3h 5m 2s'). Days only show
        if >= 1, hours only if >= 1 or days present, etc. Always shows
        seconds so values < 60s aren't blank."""
        try:
            secs = int(secs)
        except (TypeError, ValueError):
            return str(secs)
        d, rem = divmod(secs, 86400)
        h, rem = divmod(rem, 3600)
        m, s   = divmod(rem, 60)
        parts = []
        if d:
            parts.append(f"{d}d")
        if h or d:
            parts.append(f"{h}h")
        if m or h or d:
            parts.append(f"{m}m")
        parts.append(f"{s}s")
        return " ".join(parts)

    def _classify_node_type(self, entities):
        """Pick the Indigo deviceTypeId for a node from its entities.

        Returns (type_id, primary_entity_or_None).

        A genuine control wins by priority (Lock > Climate > Switch > Light >
        Fan > Cover) — EXCEPT a status-LED Light is demoted (see
        light_is_status_only) so a relay-less power-monitor plug isn't taken
        for a dimmer. With no genuine control, a node with numeric sensors
        becomes an esphomeSensor (its headline value drives the native
        sensorValue); otherwise a plain info esphomeNode.
        """
        from aioesphomeapi import (
            SwitchInfo, LightInfo, FanInfo, CoverInfo,
            ClimateInfo, LockInfo,
        )
        type_class_map = {
            "LockInfo":    LockInfo,
            "ClimateInfo": ClimateInfo,
            "SwitchInfo":  SwitchInfo,
            "LightInfo":   LightInfo,
            "FanInfo":     FanInfo,
            "CoverInfo":   CoverInfo,
        }
        # A CONFIG or DIAGNOSTIC control, or one the firmware hides by default
        # (a "restart" or "factory reset" switch, say), is the node's purpose
        # only when it has no ordinary control at all. Picking it first by list
        # order put a config switch behind the node device's On/Off.
        for screen in (True, False):
            for cls_name, type_id in self._PRIMARY_TYPE_PRIORITY:
                cls = type_class_map[cls_name]
                for e in entities:
                    if isinstance(e, cls):
                        if cls is LightInfo and light_is_status_only(e, entities):
                            continue   # status LED — not the node's purpose
                        if screen and _is_secondary_control(e):
                            continue
                        return type_id, e
        headline = pick_headline_sensor(entities)
        if headline is not None:
            return "esphomeSensor", headline
        return "esphomeNode", None

    def _build_entity_key_map(self, entities, primary_entity):
        """Build the entityKeyMap (stored in pluginProps as JSON).

        Maps state_id -> {key, kind, name, unit, ...} where kind is one of the
        kinds in ENTITY_KINDS_ORIGINAL and ENTITY_KINDS_ADDED. Extra fields:
        options (select), min/max/step (number), eventTypes (event), tones
        (siren), requiresCode (alarm), supportsStop (cover, valve).

        The PRIMARY entity is also included so action callbacks can find
        its key under a known state_id (`primary`).

        The original twelve kinds are mapped first and the 0.11.0 kinds after
        them, so an existing node keeps the state IDs it already had.
        """
        primary_key = getattr(primary_entity, "key", None) if primary_entity else None
        out = {}
        # Seed the taken set with everything a dynamic state must not shadow:
        # the states declared in Devices.xml and Indigo's reserved native
        # property names.
        used_ids = set(DECLARED_STATE_IDS) | set(RESERVED_NATIVE_STATE_IDS)
        # The primary entity gets state_id="primary" — actions look it up here.
        if primary_entity is not None:
            out["primary"] = {
                "key":  int(primary_entity.key),
                "kind": entity_kind(primary_entity, ENTITY_KINDS_ORIGINAL) or "node",
                "name": primary_entity.name or primary_entity.object_id or "",
                "unit": getattr(primary_entity, "unit_of_measurement", "") or "",
            }
            if int(getattr(primary_entity, "device_id", 0) or 0):
                out["primary"]["deviceId"] = int(primary_entity.device_id)
            used_ids.add("primary")
        for kinds in (ENTITY_KINDS_ORIGINAL, ENTITY_KINDS_ADDED):
            for e in entities:
                # Skip the primary itself, and only it: a key is unique only
                # within one platform, so a binary sensor sharing the primary
                # switch's key is a different entity and gets its own state.
                if (primary_key is not None and getattr(e, "key", None) == primary_key
                        and esphome_platform(e) == esphome_platform(primary_entity)):
                    continue
                kind = entity_kind(e, kinds)
                if kind is None:
                    continue
                base = self._to_state_id(e.name or e.object_id or "")
                if not base:
                    continue
                suffixes = STATE_SUFFIXES.get(kind, ())
                state_id = self._allocate_state_id(base, used_ids, suffixes=suffixes)
                used_ids.add(state_id)
                for sfx in suffixes:
                    used_ids.add(state_id + sfx)
                info = {
                    "key":  int(e.key),
                    "kind": kind,
                    "name": e.name or e.object_id or "",
                    "unit": getattr(e, "unit_of_measurement", "") or "",
                }
                # W2 (finding 10): the ESPHome sub-device, only when not the node itself.
                if int(getattr(e, "device_id", 0) or 0):
                    info["deviceId"] = int(e.device_id)
                if kind == "select":
                    info["options"] = list(getattr(e, "options", []) or [])
                elif kind == "number":
                    info["min"]  = float(getattr(e, "min_value", 0) or 0)
                    info["max"]  = float(getattr(e, "max_value", 0) or 0)
                    info["step"] = float(getattr(e, "step",      1) or 1)
                elif kind == "event":
                    info["eventTypes"] = [str(t) for t in (getattr(e, "event_types", []) or [])]
                elif kind == "siren":
                    info["tones"] = [str(t) for t in (getattr(e, "tones", []) or [])]
                elif kind == "alarm":
                    info["requiresCode"] = bool(getattr(e, "requires_code", False))
                elif kind in ("cover", "valve"):
                    info["supportsStop"] = bool(getattr(e, "supports_stop", False))
                    info["supportsPosition"] = bool(getattr(e, "supports_position", False))
                elif kind == "fan":
                    info["speedLevels"] = str(getattr(e, "supported_speed_count", 0) or 0)
                elif kind == "media":
                    info["supportsPause"] = bool(getattr(e, "supports_pause", False))
                elif kind == "textinput":
                    info["min"] = int(getattr(e, "min_length", 0) or 0)
                    info["max"] = int(getattr(e, "max_length", 255) or 255)
                out[state_id] = info
        return out

    # Node-info states that the plugin populates itself from mDNS /
    # device_info (not from any ESPHome entity). Always added unless
    # the firmware also exposes a same-named entity (avoids duplicates).
    _NODE_INFO_STATES = ("ipAddress", "macAddress", "boardModel", "esphomeVersion")

    def getDeviceStateList(self, dev):
        """Add dynamic states declared in pluginProps.entityKeyMap to the
        base state list from Devices.xml. Per Indigo's gotcha rules
        (Zigbee2MQTTBridge v1.7 lesson): always make a COPY of the base
        list before appending — the parser returns a live reference and
        mutating it permanently corrupts subsequent reads.
        """
        state_list = list(indigo.PluginBase.getDeviceStateList(self, dev) or [])
        if dev.deviceTypeId not in self._OUR_DEVICE_TYPES:
            return state_list
        try:
            em = json.loads(dev.pluginProps.get("entityKeyMap", "") or "{}")
        except Exception:
            em = {}
        # Add node-info states (ipAddress, macAddress, etc.) unless the
        # firmware exposes its own same-named entity that would conflict.
        for sid in self._NODE_INFO_STATES:
            if sid in em:
                continue
            state_list.append(self.getDeviceStateDictForStringType(sid, sid, sid))
        for sid, info in em.items():
            if sid == "primary":
                continue  # primary's data goes to native states (onOffState etc)
            kind = info.get("kind", "sensor")
            label = info.get("name", sid)
            if kind in ("sensor", "number"):
                state_list.append(self.getDeviceStateDictForNumberType(sid, label, label))
            elif kind in ("text", "select"):
                state_list.append(self.getDeviceStateDictForStringType(sid, label, label))
            elif kind == "binary":
                state_list.append(self.getDeviceStateDictForBoolOnOffType(sid, label, label))
            elif kind in ("switch", "light", "fan", "cover", "lock", "valve", "siren"):
                # Secondary control entities show here as on/off (plus a level for
                # light/fan/cover/valve). Since 0.11.0 each one also gets an Indigo
                # device of its own, which is where it is controlled.
                state_list.append(self.getDeviceStateDictForBoolOnOffType(sid, label, label))
                if "Level" in STATE_SUFFIXES.get(kind, ()):
                    state_list.append(self.getDeviceStateDictForNumberType(
                        sid + "Level", label + " Level", label + " Level"))
            elif kind in ("textinput", "event", "date", "time", "datetime", "alarm"):
                state_list.append(self.getDeviceStateDictForStringType(sid, label, label))
            elif kind == "media":
                state_list.append(self.getDeviceStateDictForStringType(sid, label, label))
                state_list.append(self.getDeviceStateDictForNumberType(
                    sid + "Volume", label + " Volume", label + " Volume"))
            elif kind == "update":
                state_list.append(self.getDeviceStateDictForStringType(sid, label, label))
                state_list.append(self.getDeviceStateDictForBoolOnOffType(
                    sid + "Available", label + " Available", label + " Available"))
        # v0.11.0: what the node last asked of the controller (homeassistant.event
        # / homeassistant.action), so a Node Sent a Call trigger can read it.
        for sid, label in (("lastNodeCall", "Last Node Call"),
                           ("lastNodeCallData", "Last Node Call Data")):
            state_list.append(self.getDeviceStateDictForStringType(sid, label, label))
        return state_list

    def shutdown(self):
        """Stop the asyncio side cleanly.

        _async_main ends on its stop event, and on the way out cancels the
        connect tasks, disconnects every client in parallel, closes zeroconf and
        marks the node devices Disconnected. loop.stop() is never used: it left
        the connect tasks pending, and one could read the clean stop as a drop
        and fire Device Went Offline.
        """
        self._stopping = True
        loop = self.async_loop
        if loop is not None and loop.is_running() and self._loop_stop_event is not None:
            try:
                loop.call_soon_threadsafe(self._loop_stop_event.set)
            except RuntimeError:
                pass   # the loop closed between the check and the call
        if self.async_thread and self.async_thread.is_alive():
            self.async_thread.join(timeout=SHUTDOWN_JOIN_SECONDS)

    def _run_async_loop(self):
        asyncio.set_event_loop(self.async_loop)
        try:
            self.async_loop.run_until_complete(self._async_main())
        except Exception:
            self.logger.exception("asyncio loop crashed")
        finally:
            self._finish_loop(self.async_loop)

    @staticmethod
    def _finish_loop(loop):
        """Cancel whatever is still pending, let it unwind, then close the loop."""
        try:
            pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
            for t in pending:
                t.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
        except Exception:
            pass
        try:
            loop.close()
        except Exception:
            pass

    def runConcurrentThread(self):
        """Watch the asyncio thread. Everything else happens on that thread."""
        try:
            while True:
                self.sleep(60)
                self._check_async_thread()
        except self.StopThread:
            pass

    def _check_async_thread(self):
        """If the asyncio thread came up and has since ended while the plugin
        is still running, say so once and mark the node devices disconnected:
        otherwise the plugin looks started while nothing is being updated."""
        if not self._async_good_start or self._stopping or self._async_death_reported:
            return False
        thread = self.async_thread
        if thread is not None and thread.is_alive():
            return False
        self._async_death_reported = True
        self.logger.error(
            "The plugin's network thread has stopped, so no ESPHome device is being "
            "updated. Restart the plugin (Plugins > ESPHome Bridge > Reload)."
        )
        try:
            for dev in indigo.devices.iter("self"):
                if dev.deviceTypeId not in self._OUR_DEVICE_TYPES:
                    continue
                try:
                    dev.updateStatesOnServer([
                        {"key": "connected", "value": False},
                        {"key": "status",    "value": "Disconnected"},
                    ])
                except Exception as exc:
                    self.logger.debug(f"{dev.name}: status write failed: {exc}")
        except Exception as exc:
            self.logger.debug(f"could not mark node devices disconnected: {exc}")
        return True

    # --------------------------------------------------------
    # Async core
    # --------------------------------------------------------

    async def _wait_for_stop(self, timeout):
        """Sleep up to timeout seconds; True if the plugin is stopping."""
        event = self._loop_stop_event
        if event is None:
            await asyncio.sleep(timeout)
            return self._stopping
        try:
            await asyncio.wait_for(event.wait(), timeout)
            return True
        except asyncio.TimeoutError:
            return self._stopping

    async def _async_main(self):
        """Main async entry point. Starts mDNS browsing and runs until stopped.

        The browser start is retried with back-off: zeroconf can fail on a
        network that isn't up yet, and a single failure used to leave the
        plugin alive but permanently blind. It ends when shutdown() sets the
        stop event, after the clean stop in _async_shutdown.
        """
        self._loop_stop_event = asyncio.Event()
        self.async_started.set()
        backoff = RECONNECT_BACKOFF_INITIAL
        try:
            while not self._stopping:
                try:
                    await self._start_mdns_browser()
                    break
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.logger.warning(
                        f"mDNS browser failed to start ({exc}); retrying in {backoff}s"
                    )
                    if await self._wait_for_stop(backoff):
                        break
                    backoff = min(backoff * 2, RECONNECT_BACKOFF_MAX)
            # Work happens via mDNS callbacks and per-device connection tasks
            # spawned by them; the loop itself only sweeps parked nodes.
            while not self._stopping:
                if await self._wait_for_stop(60):
                    break
                try:
                    self._sweep_parked()
                except Exception:
                    self.logger.exception("parked-node sweep failed")
        except asyncio.CancelledError:
            pass
        except Exception:
            self.logger.exception("async main loop failed")
        finally:
            if self._stopping:
                try:
                    await self._async_shutdown()
                except Exception as exc:
                    self.logger.debug(f"async shutdown error: {exc}")

    def _spawn_task(self, coro, label):
        """Create a task, keep a strong reference, and log any exception.

        asyncio only holds a weak reference to a running task, so one nobody
        keeps can be collected mid-flight. An unretrieved exception is also
        invisible — this logs it.
        """
        task = asyncio.create_task(coro)
        self._connect_tasks.add(task)

        def _done(t):
            self._connect_tasks.discard(t)
            if t.cancelled():
                return
            exc = t.exception()
            if exc is not None:
                self.logger.error(f"{label} task failed: {exc}")

        task.add_done_callback(_done)
        return task

    async def _disconnect_client(self, client):
        """Say goodbye to one node within CLIENT_DISCONNECT_TIMEOUT, then drop it."""
        try:
            await asyncio.wait_for(client.disconnect(), CLIENT_DISCONNECT_TIMEOUT)
            return
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        try:
            await client.disconnect(force=True)
        except Exception:
            pass

    async def _async_shutdown(self):
        """Stop every connection cleanly. Runs on the loop, from _async_main.

        Order matters: the stopping flag first, then the connect tasks are
        cancelled before any client is disconnected under them, so none of them
        reads the stop as the node dropping. Clients are disconnected in
        parallel, each with its own short limit, so one slow node cannot use up
        the time Indigo allows for a stop.
        """
        self._stopping = True
        macs = list(self.connections)
        current = asyncio.current_task()
        tasks = [t for t in list(self._connect_tasks) if t is not current and not t.done()]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=CLIENT_DISCONNECT_TIMEOUT + 1)
        clients = [c.get("client") for c in list(self.connections.values())]
        clients = [c for c in clients if c is not None]
        if clients:
            await asyncio.gather(*(self._disconnect_client(c) for c in clients),
                                 return_exceptions=True)
        await self._close_zeroconf()
        for mac in macs:
            try:
                self._update_node_status(mac, connected=False, status="Disconnected")
            except Exception as exc:
                self.logger.debug(f"{mac}: could not mark it disconnected: {exc}")

    async def _close_zeroconf(self):
        browser, self._zc_browser = self._zc_browser, None
        if browser is not None:
            try:
                await browser.async_cancel()
            except Exception:
                pass
        zc, self._zc = self._zc, None
        if zc is not None:
            try:
                await zc.async_close()
            except Exception:
                pass

    # --------------------------------------------------------
    # mDNS discovery
    # --------------------------------------------------------

    async def _start_mdns_browser(self):
        """Set up zeroconf (once) and an AsyncServiceBrowser for _esphomelib._tcp.

        A rescan replaces only the browser. A new AsyncZeroconf per rescan left
        the old engine and its port 5353 sockets open until the plugin
        restarted, on a Mac where 5353 is already contested.
        """
        from zeroconf import IPVersion
        from zeroconf.asyncio import AsyncZeroconf, AsyncServiceBrowser

        old_browser, self._zc_browser = self._zc_browser, None
        if old_browser is not None:
            try:
                await old_browser.async_cancel()
            except Exception:
                pass
        made_here = False
        if self._zc is None:
            self._zc = AsyncZeroconf(ip_version=IPVersion.V4Only)
            made_here = True
        try:
            self._zc_browser = AsyncServiceBrowser(
                self._zc.zeroconf,
                MDNS_SERVICE_TYPE,
                handlers=[self._on_mdns_service_state_change],
            )
        except Exception:
            if made_here:
                # A half-built engine is closed, not left holding its sockets.
                zc, self._zc = self._zc, None
                try:
                    await zc.async_close()
                except Exception:
                    pass
            raise
        self.logger.info(f"mDNS browser started (service type {MDNS_SERVICE_TYPE})")

    def _on_mdns_service_state_change(self, zeroconf, service_type, name, state_change):
        """zeroconf callback. Called from zeroconf's own thread.
        Schedule the actual handler on the asyncio loop."""
        from zeroconf import ServiceStateChange
        # Updated matters as much as Added: it is how a node that has moved to
        # a new address (DHCP) is re-learnt without waiting for Removed/Added.
        if state_change not in (ServiceStateChange.Added, ServiceStateChange.Updated):
            return
        loop = self.async_loop
        if loop is None or not loop.is_running() or self._stopping:
            return
        coro = self._handle_mdns_added(zeroconf, service_type, name)
        try:
            asyncio.run_coroutine_threadsafe(coro, loop)
        except RuntimeError:
            coro.close()   # the loop closed between the check and the call

    async def _handle_mdns_added(self, zeroconf, service_type, name):
        """Wrapper so one bad advertisement can't take discovery down silently."""
        try:
            await self._handle_mdns_added_inner(zeroconf, service_type, name)
        except asyncio.CancelledError:
            raise
        except Exception:
            self.logger.exception(f"mDNS handler failed for {name}")

    async def _handle_mdns_added_inner(self, zeroconf, service_type, name):
        from zeroconf.asyncio import AsyncServiceInfo
        info = AsyncServiceInfo(service_type, name)
        if not await info.async_request(zeroconf, timeout=3000):
            self.logger.debug(f"mDNS info request failed for {name}")
            return

        # Extract device details. IPv4 only: the connection is made over
        # IPv4, and an advertisement carrying only an AAAA record must not
        # replace a working IPv4 address with a link-local IPv6 one.
        from zeroconf import IPVersion
        addresses = info.parsed_addresses(IPVersion.V4Only) or []
        ip   = addresses[0] if addresses else ""
        port = info.port or DEFAULT_API_PORT
        # ESPHome's mDNS TXT record carries 'mac', 'version', 'platform'.
        # Decoded leniently: one bad byte in a TXT record used to raise on
        # every re-advertisement and fill the log with tracebacks.
        props = {
            _txt_text(k): _txt_text(v)
            for k, v in (info.properties or {}).items()
        }
        mac      = normalise_mac(props.get("mac", ""))
        hostname = name.split(".")[0]

        if not mac:
            # Fall back to hostname-derived ID if mac TXT absent
            self.logger.debug(f"mDNS service {name} has no mac TXT; skipping")
            return

        prev   = self.discovered.get(mac)
        if not ip and prev is not None:
            # No IPv4 address in this update: keep the one we had.
            ip = prev.get("ip", "")
        # W2: an entry seeded from the device's own settings is not a sighting.
        is_new = prev is None or prev.get("source") == "device"
        moved  = (not is_new
                  and (prev.get("ip"), prev.get("port")) != (ip, port)
                  and ip != "")
        self.discovered[mac] = {
            "hostname":  hostname,
            "ip":        ip,
            "port":      port,
            "version":   props.get("version", ""),
            "platform":  props.get("platform", ""),
            "board":     props.get("board", ""),
            "first_seen": prev.get("first_seen", time.time()) if prev else time.time(),
        }

        if self._is_ignored(mac, hostname=hostname, ip=ip):
            # On the Configure dialog's ignore list: keep the discovery details
            # so List Discovered Devices can show it, but never probe, park or warn.
            self.parked.pop(mac, None)
            if is_new:
                self.logger.debug(
                    f"{mac} ({hostname} at {ip}): on the ignore list; not connecting"
                )
            node = self._find_node_device(mac)
            if node is not None and mac not in self._ignore_conflict_warned:
                self._ignore_conflict_warned.add(mac)
                self.logger.warning(
                    f"{mac} is on the ignore list but Indigo device '{node.name}' "
                    "exists for it — the ignore list wins and the device will stay "
                    "disconnected. Remove one or the other to clear this warning."
                )
            return

        if is_new:
            self.logger.info(
                f"Discovered ESPHome device {mac}: {hostname} at {ip}:{port} "
                f"(esphome {props.get('version','?')}, board {props.get('board','?')})"
            )
            self._fire_event("newDeviceDiscovered", mac)
            # A node first reached at the address in its settings may have
            # parked because that address was dead. Its first announcement
            # proves it is alive, so retry it now rather than in an hour.
            entry = self.parked.get(mac)
            if (prev is not None and prev.get("source") == "device"
                    and entry is not None and entry.get("reason") != PARK_NEEDS_KEY):
                self._unpark(mac, "found by its announcements")
        elif moved:
            # The connect loop reads the discovery entry afresh on every attempt,
            # so a running connection picks the new address up on its next try.
            self.logger.info(
                f"{mac} ({hostname}) has moved to {ip}:{port} "
                f"(was {prev.get('ip', '?')}:{prev.get('port', '?')})"
            )
            entry = self.parked.get(mac)
            if entry is not None and entry.get("reason") != PARK_NEEDS_KEY:
                # It may have been parked BECAUSE the old address was dead.
                self._unpark(mac, "it has moved address")

        # Auto-connect (creates the Indigo node device too if auto-create is on)
        if self._should_connect(mac):
            self._start_connection(mac)

    def _is_ignored(self, mac, hostname="", ip=""):
        """Is this node on the Configure dialog's ignore list?

        Matches by MAC, hostname (with or without .local) or IP. When the
        caller has no hostname/ip to hand, the discovery cache fills them in.
        """
        if not self.ignored_tokens:
            return False
        d = self.discovered.get(mac, {})
        hostname = (hostname or d.get("hostname", "")).lower().rstrip(".")
        if hostname.endswith(".local"):
            hostname = hostname[: -len(".local")]
        ip = ip or d.get("ip", "")
        return (mac in self.ignored_tokens
                or (hostname != "" and hostname in self.ignored_tokens)
                or (ip != "" and ip in self.ignored_tokens))

    def _should_connect(self, mac):
        """Should an mDNS announcement start a connection attempt?

        No if the node is on the ignore list, no if a connection is already
        running, and no if the node is parked: mDNS re-advertises every few
        minutes, so connecting on every announcement would undo the back-off
        completely and bring the warning storm back.
        """
        if self._is_ignored(mac):
            return False
        if mac in self.connections:
            return False
        if self._node_is_disabled(mac):
            self.logger.debug(f"{mac}: its Indigo device is disabled; not connecting")
            return False
        if mac in self.parked:
            self.logger.debug(f"{mac}: re-advertised but parked; leaving it alone")
            return False
        if not self.auto_create_nodes and self._find_node_device(mac) is None:
            # With auto-create off nothing is made for it, so a session would
            # only take one of the node's few API client slots for nothing.
            # Adding a device for it connects it (deviceStartComm).
            self.logger.debug(f"{mac}: auto-create is off and it has no Indigo device; not connecting")
            return False
        return True

    # --------------------------------------------------------
    # Per-device connection
    # --------------------------------------------------------

    def _release_connection(self, mac):
        """Drop the client reference for a connection we've stopped running.

        Leaving a disconnected client in place made actions look sendable when
        nothing could reach the device.
        """
        conn = self.connections.get(mac)
        if conn is not None:
            conn["client"] = None

    def _park_connection(self, mac, reason, failures, retry_after=None):
        """Stop retrying a node, and record why so it can be picked up later.

        retry_after: seconds before the sweep tries it again (default
        PARKED_RETRY_AFTER). Never raises: it is the last step of every way out
        of a connect task, and a raise here would leave the slot taken.
        """
        self._release_connection(mac)
        self.connections.pop(mac, None)
        try:
            dev = self._find_node_device(mac)
        except Exception:
            dev = None
        entry = {
            "reason":    reason,
            "since":     time.time(),
            "failures":  failures,
            "device_id": dev.id if dev is not None else None,
        }
        if retry_after is not None:
            entry["retry_after"] = retry_after
        self.parked[mac] = entry

    def _start_connection(self, mac, quiet=False):
        """Claim the node's connection slot NOW, then start its connect task.

        The task only fills self.connections once it first runs, which is too
        late: an mDNS Added and Updated arriving together could both pass
        _should_connect in the same tick and start two connections to one node.
        Asyncio thread only.
        """
        self.connections[mac] = {"client": None, "info": None, "entities": {}, "states": {}}
        self._spawn_task(self._connect_to_device(mac, quiet=quiet), f"connect {mac}")

    def _unpark(self, mac, why, quiet=False):
        """Retry a parked node now. Safe to call from the asyncio thread only.

        quiet: the node has already been reported dead once, so a retry that
        fails the same way is logged at DEBUG rather than warned about again.
        """
        if mac not in self.parked:
            return False
        if mac in self.connections:
            return False
        if mac not in self.discovered:
            return False
        self.parked.pop(mac, None)
        if quiet:
            self.logger.debug(f"{mac}: retrying connection ({why})")
        else:
            self.logger.info(f"{mac}: retrying connection ({why})")
        self._start_connection(mac, quiet=quiet)
        return True

    def _connect_if_idle(self, mac, why):
        """Connect a discovered node that has nothing running. Asyncio thread only."""
        if mac not in self.discovered or not self._should_connect(mac):
            return False
        self.logger.debug(f"{mac}: connecting ({why})")
        self._start_connection(mac)
        return True

    def request_connect(self, mac, why):
        """Ask the asyncio thread to connect an idle node. Callable from any thread."""
        loop = self.async_loop
        if loop is None or not loop.is_running():
            return
        loop.call_soon_threadsafe(self._connect_if_idle, mac, why)

    def _node_is_disabled(self, mac):
        """Does this node have an Indigo device, all of them disabled?"""
        if self._find_node_device(mac) is not None:
            return False
        return self._find_node_device(mac, include_disabled=True) is not None

    def _stop_if_disabled(self, mac):
        """After deviceStopComm: if the node's device was DISABLED (not merely
        restarted, deleted, or the plugin stopping), drop its connection so
        nothing more is written to it. Re-enabling reconnects via deviceStartComm.
        Asyncio thread only."""
        if not self._node_is_disabled(mac):
            return
        self.parked.pop(mac, None)
        conn = self.connections.get(mac)
        if conn is None:
            return
        self.logger.info(f"{mac}: its Indigo device is disabled; disconnecting")
        client = conn.get("client")
        if client is not None:
            # The connect task sees the drop, finds the device disabled and ends.
            self._spawn_task(client.disconnect(), f"disconnect {mac}")

    def request_retry(self, mac, why):
        """Ask the asyncio thread to retry a parked node. Callable from any thread."""
        loop = self.async_loop
        if loop is None or not loop.is_running():
            return
        loop.call_soon_threadsafe(self._unpark, mac, why)

    def _sweep_parked(self):
        """Periodic recovery: a parked node gets one more go once it has been
        quiet for PARKED_RETRY_AFTER, or straight away once the user adds a
        matching Indigo device."""
        now = time.time()
        for mac, entry in list(self.parked.items()):
            if self._is_ignored(mac):
                # Newly ignored via the Configure dialog — drop it for good.
                self.parked.pop(mac, None)
                continue
            if entry.get("reason") == PARK_NEEDS_KEY:
                # Waiting on the user, not on time or on a device existing. An
                # automatic retry here would fail identically and — because the
                # device-exists branch below fires on EVERY sweep — would turn a
                # single bad key into a reconnect/fail/park storm once a minute.
                continue
            if self._node_is_disabled(mac):
                continue
            dev = self._find_node_device(mac)
            if dev is not None and dev.id != entry.get("device_id"):
                # Only a device that is NEW since the park. The one that existed
                # all along is no reason to retry, and treating it as one woke a
                # dead adopted node on every 60 s sweep, two warnings each time.
                self._unpark(mac, "an Indigo device now exists for it")
            elif now - entry.get("since", 0) >= entry.get("retry_after", PARKED_RETRY_AFTER):
                self._unpark(mac, "back-off elapsed", quiet=True)
        # A discovered node with nothing running and not parked: most often one
        # passed over while auto-create was off, which the user has since turned
        # on. _should_connect still says no to anything that should stay idle.
        for mac in list(self.discovered):
            if mac not in self.connections and mac not in self.parked:
                self._connect_if_idle(mac, "found idle by the periodic sweep")

    def retry_nodes_awaiting_key(self, why):
        """Wake every node parked for want of a usable encryption key.

        Called when the user supplies one — either on a device (deviceStartComm,
        via didDeviceCommPropertyChange) or as the plugin-wide default
        (closedPrefsConfigUi). Safe from any thread.
        """
        for mac, entry in list(self.parked.items()):
            if entry.get("reason") == PARK_NEEDS_KEY:
                self.request_retry(mac, why)

    @staticmethod
    def _client_is_connected(client):
        """Is this aioesphomeapi client still connected?

        `_connection` is a private attribute, so a library upgrade could remove
        it. When it can't be read we assume the connection is up rather than
        spinning through a reconnect every ten seconds — a genuine drop still
        surfaces as an exception on the next call.
        """
        try:
            conn = client._connection
        except AttributeError:
            return True
        if conn is None:
            return False
        return bool(getattr(conn, "is_connected", True))

    def _resolve_key(self, mac, node_dev):
        """(key, source) for a node, ignoring any plaintext decision.

        source is "device", "migration" or "default", or "" with key None.
        The migration snapshot matters because the node device may not exist
        yet at first connect, but a key preserved across the v0.4.0 migration
        must still apply.
        """
        key = node_dev.pluginProps.get("encryptionKey", "") if node_dev else ""
        if key:
            return key, "device"
        key = self._migration_saved_keys().get(mac, "")
        if key:
            return key, "migration"
        if self.default_encryption_key:
            return self.default_encryption_key, "default"
        return None, ""

    def _classify_connect_error(self, exc):
        """What a failed connection attempt means, by the library's own classes.

        Returns "bad_key", "plaintext", "needs_key" or "ordinary". By class
        first, because aioesphomeapi 45.x raises a wrong Noise key as
        InvalidEncryptionKeyAPIError ("<name>: Invalid encryption key:
        received_name=..., received_mac=...") and a malformed key the same way
        ("Malformed PSK"), neither of which is an InvalidAuthAPIError nor
        contains the words the old text test looked for. The text tests stay as
        a fallback for an older library that lacks a class.
        """
        import aioesphomeapi as _api
        try:
            from aioesphomeapi import core as _core
        except ImportError:
            _core = None

        def _cls(name):
            # Some (EncryptionErrorAPIError in 45.6.0) live only in core.
            return getattr(_api, name, None) or getattr(_core, name, None)

        msg = str(exc).lower()
        invalid_auth   = _cls("InvalidAuthAPIError")
        invalid_key    = _cls("InvalidEncryptionKeyAPIError")
        frame_error    = _cls("EncryptionErrorAPIError")
        plaintext      = _cls("EncryptionPlaintextAPIError")
        requires_key   = _cls("RequiresEncryptionAPIError")

        def _is(cls):
            return cls is not None and isinstance(exc, cls)

        # EncryptionErrorAPIError subclasses InvalidEncryptionKeyAPIError but is
        # raised for a bad frame AFTER a good handshake: the key was right.
        if _is(frame_error):
            return "ordinary"
        if (_is(invalid_auth) or _is(invalid_key)
                or "invalid encryption key" in msg or "malformed psk" in msg):
            return "bad_key"
        if _is(plaintext) or "using plaintext" in msg or "plaintext protocol" in msg:
            return "plaintext"
        if (_is(requires_key) or "requires encryption" in msg
                or ("encryption" in msg and "wrong" in msg)):
            return "needs_key"
        return "ordinary"

    def _safely(self, label, fn, *args, **kwargs):
        """Call an Indigo-facing step of the connect loop; log and carry on if it
        raises. One raise there used to end the connect task and leave the
        node's slot taken until the plugin restarted."""
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            self.logger.warning(f"{label} failed: {exc}")
            return None

    def _check_node_identity(self, mac, device_info):
        """Warn once if the node reports a different MAC from its advertisement.

        Only a warning: a MAC cannot tell a second network port from an
        imitator, and refusing on it would silence a genuine node.
        """
        reported = normalise_mac(getattr(device_info, "mac_address", "") or "")
        if not reported or reported == mac:
            return True
        if mac not in self._identity_warned:
            self._identity_warned.add(mac)
            self.logger.warning(
                f"{mac}: the node at {self.discovered.get(mac, {}).get('ip', '?')} reports "
                f"its MAC as {reported}, not the {mac} it advertises. It is treated as "
                f"{mac}; if that is wrong, put one of them on the ignore list."
            )
        return False

    async def _connect_to_device(self, mac, quiet=False):
        """Run one node's connection for as long as it should run.

        Whatever ends it, the node's connection slot is given back: either
        parked (so the sweep or a device change can wake it) or released. An
        error of the plugin's own used to end the task and leave the slot
        taken, and every way of connecting again refused while it was there.
        """
        slot = self.connections.get(mac)
        if slot is None:
            slot = {"client": None, "info": None, "entities": {}, "states": {}}
            self.connections[mac] = slot
        try:
            await self._connect_loop(mac, slot, quiet=quiet)
        except asyncio.CancelledError:
            self.logger.debug(f"{mac}: connection task cancelled")
            raise
        except Exception as exc:
            self.logger.error(
                f"{mac}: its connection stopped on an internal error ({exc}). "
                f"It will be tried again in about {INTERNAL_ERROR_RETRY_AFTER} seconds."
            )
            if self.connections.get(mac) is slot and not self._stopping:
                self._park_connection(mac, f"internal error: {exc}", 0,
                                      retry_after=INTERNAL_ERROR_RETRY_AFTER)
        finally:
            if self.connections.get(mac) is slot:
                slot["client"] = None
                self.connections.pop(mac, None)

    async def _connect_loop(self, mac, slot, quiet=False):
        """Open a persistent aioesphomeapi connection to one ESPHome device.
        Auto-reconnects with backoff on disconnect. A fresh APIClient is
        created on each reconnect attempt to avoid 'Already connected' errors
        from a stale client whose internal state survived the previous failure.

        quiet: a retry of a node already reported dead — failures go to DEBUG
        until it connects again.

        A session must last STABLE_SESSION_SECONDS to count as the node being
        back. A shorter one is a failure: backed off, counted towards the park
        limit, and its warning and online/offline events come once per run of
        such flaps rather than every few seconds.
        """
        from aioesphomeapi import APIClient

        d = self.discovered.get(mac)
        if not d or self._is_ignored(mac):
            # Give back the slot _start_connection claimed for us.
            self.connections.pop(mac, None)
            return

        # "states" holds the last state object each entity sent ((kind, key,
        # sub-device) -> state), so a Status Request can re-write them without
        # re-subscribing.
        slot.update({"client": None, "info": None, "entities": {}, "states": {}})
        self.parked.pop(mac, None)
        backoff    = RECONNECT_BACKOFF_INITIAL
        failures   = 0
        flaps      = 0        # sessions in a row shorter than STABLE_SESSION_SECONDS
        announced  = False    # deviceOnline fired and not yet matched by deviceOffline
        last_error = ""

        while True:
            if self._stopping:
                return
            if self._node_is_disabled(mac):
                # Disabled in Indigo while we were waiting to retry.
                self.logger.debug(f"{mac}: Indigo device disabled; stopping connection attempts")
                self.connections.pop(mac, None)
                return
            if self._is_ignored(mac):
                # Put on the ignore list during the back-off wait.
                self.logger.info(f"{mac}: on the ignore list — stopping connection attempts")
                self.connections.pop(mac, None)
                return

            # Read the discovery entry afresh on every attempt: a node that has
            # moved (DHCP) is re-learnt by mDNS, and dialling the address we
            # started with would fail for ever.
            current = self.discovered.get(mac)
            if current is not None and current is not d:
                if (current.get("ip"), current.get("port")) != (d.get("ip"), d.get("port")):
                    self.logger.debug(
                        f"{mac}: dialling its new address {current.get('ip')}:"
                        f"{current.get('port')} (was {d.get('ip')}:{d.get('port')})"
                    )
                d = current

            # Resolve the encryption key fresh on each iteration, so a key
            # cleared or typed in takes effect on the next try. A node known to
            # speak plaintext is offered no key from any source.
            node_dev = self._find_node_device(mac)
            if mac in self.plaintext_nodes:
                encryption_key, key_source = None, ""
            else:
                encryption_key, key_source = self._resolve_key(mac, node_dev)
            # The last attempt's node details go before this one starts: until
            # this node answers, nothing may read the previous one's as its own.
            slot["info"] = None
            client = APIClient(
                d["ip"], d["port"], password=None,
                noise_psk=encryption_key,
                client_info=f"Indigo ESPHomeBridge {PLUGIN_VERSION}",
            )
            slot["client"] = client

            unsubscribe   = None
            session_start = None
            outcome       = None   # None, or the _classify_connect_error result
            failure_exc   = None
            try:
                # Say it once per run; every back-off retry repeating it at INFO
                # was ten lines an hour for a node that is simply switched off.
                if failures == 0 and not quiet:
                    self.logger.info(f"Connecting to {mac} at {d['ip']}:{d['port']}...")
                else:
                    self.logger.debug(f"Connecting to {mac} at {d['ip']}:{d['port']}...")
                await client.connect(login=True)
                if flaps == 0:
                    self.logger.info(f"Connected to {mac}")
                else:
                    self.logger.debug(f"Connected to {mac} (after {flaps} short session(s))")

                # Fetch device info + entity list
                device_info = await client.device_info()
                # W2: an address typed in the device's settings (not seen by
                # mDNS) may by now belong to another node. Refuse it rather
                # than write that node's states here or send it commands.
                if (self.discovered.get(mac) or {}).get("source") == "device":
                    got = normalise_mac(getattr(device_info, "mac_address", "") or "")
                    if got and got != mac:
                        from aioesphomeapi import APIConnectionError
                        raise APIConnectionError(
                            f"the node at {d['ip']} is {got}, not {mac}; "
                            "check the IP address in the device's settings")
                self._check_node_identity(mac, device_info)
                entities, services = await client.list_entities_services()
                slot["info"]     = device_info
                slot["entities"] = {e.key: e for e in entities}
                slot["services"] = {
                    getattr(svc, "name", ""): svc for svc in (services or [])
                    if getattr(svc, "name", "")
                }

                self.logger.info(
                    f"{mac} ({device_info.name}): {len(entities)} entities, "
                    f"esphome {device_info.esphome_version}, model {device_info.model}"
                )

                # v0.4.0: one Indigo device per node. The auto-create preference
                # gates only making a NEW device: an existing one (made earlier,
                # or by hand) is always brought up to date, or with auto-create
                # off a hand-made device got no entity map and no readings.
                node_dev = self._ensure_node_device(
                    mac, device_info, entities, allow_create=self.auto_create_nodes)
                if node_dev is None:
                    self._update_node_status(mac, connected=True, status="Online")
                elif self.create_entity_devices:
                    self._ensure_entity_devices(mac, node_dev, entities,
                                                allow_create=self.auto_create_nodes)
                self._store_node_actions(mac, services)
                self._set_entity_devices_connected(mac, True)
                session_start = self._monotonic()
                if flaps == 0:
                    announced = True
                    self._fire_event("deviceOnline", mac)

                # subscribe_states is SYNCHRONOUS in aioesphomeapi (takes a
                # callback, returns an unsubscribe callable). No await.
                def _state_callback(state):
                    self._on_entity_state(mac, state)
                unsubscribe = client.subscribe_states(_state_callback)

                # v0.11.0: the node's homeassistant.event / .action calls, and
                # its log if the device asks for it. Neither may stop the
                # connection coming up.
                self._subscribe_node_calls(mac, client)
                self._apply_log_subscription(mac)

                quiet = False     # it works again: the next drop is news

                # Hold the connection open. aioesphomeapi exposes no
                # disconnect-waiter, so poll. A session that has lasted long
                # enough announces the node back if a run of flaps held that back.
                while (self._client_is_connected(client) and not self._stopping
                       and not self._node_is_disabled(mac) and not self._is_ignored(mac)):
                    await asyncio.sleep(HOLD_POLL_SECONDS)
                    if (not announced and session_start is not None
                            and self._monotonic() - session_start >= STABLE_SESSION_SECONDS):
                        announced = True
                        self._fire_event("deviceOnline", mac)

            except asyncio.CancelledError:
                # The finally block below does the unsubscribe + disconnect;
                # repeating them here just raises CancelledError again.
                self.logger.debug(f"{mac}: connection task cancelled")
                return
            except Exception as exc:
                failure_exc = exc
                outcome = self._classify_connect_error(exc)
            finally:
                if unsubscribe:
                    try:
                        unsubscribe()
                    except Exception:
                        pass
                self._safely(f"{mac}: dropping the log subscription",
                             self._drop_log_subscription, mac)
                await self._disconnect_client(client)
                # The client is dead now: never leave it where an action would
                # take it for a live one during the back-off wait.
                if slot.get("client") is client:
                    slot["client"] = None

            if self._stopping:
                return

            # --- a key problem ends the run until the user acts ---
            if outcome == "bad_key":
                self.logger.error(
                    f"{mac}: the API encryption key was refused ({failure_exc}). Set the "
                    "correct key in the device's Configure dialog, or in the plugin's "
                    "default key, and it will reconnect straight away."
                )
                self._safely(f"{mac}: status update", self._update_node_status,
                             mac, connected=False, status="Bad key")
                if announced:
                    self._safely(f"{mac}: Device Went Offline trigger",
                                 self._fire_event, "deviceOffline", mac)
                # PARK, don't just null the client: a zombie entry in
                # self.connections blocks every recovery route.
                self._park_connection(mac, PARK_NEEDS_KEY, failures)
                return
            if outcome == "plaintext" and encryption_key is not None:
                # Device is plaintext but we sent an encryption handshake.
                # Record that, so NO key source is offered to it again, and
                # retry once straight away. Clearing only the device key used to
                # hand the next attempt the migration or default key, which
                # failed the same way, round and round with no back-off.
                self.plaintext_nodes.add(mac)
                if key_source == "device":
                    # A key typed on a plaintext node is a real mistake —
                    # this self-heals the freezer-plug case.
                    self.logger.warning(
                        f"{mac}: device is plaintext but had an encryption key set. "
                        "Clearing the key and connecting without encryption."
                    )
                    if node_dev:
                        try:
                            props = dict(node_dev.pluginProps)
                            props["encryptionKey"] = ""
                            node_dev.replacePluginPropsOnServer(props)
                        except Exception as clear_exc:
                            self.logger.debug(f"failed to clear key: {clear_exc}")
                else:
                    # A plugin-wide or migrated key simply does not apply to
                    # this node. Expected, so not a warning.
                    self.logger.info(
                        f"{mac}: device does not use encryption; connecting "
                        f"without the {key_source} key."
                    )
                backoff = RECONNECT_BACKOFF_INITIAL
                continue   # one immediate retry; from now on no key is offered
            if outcome == "needs_key":
                # 'Connection requires encryption' = device has API encryption
                # set but we have no key for it.
                stop_for_key = True
                if mac in self.plaintext_nodes:
                    # Re-flashed with encryption since we decided it was
                    # plaintext. Lift that, and if any key is on hand let the
                    # next attempt use it — counted and backed off like any
                    # other failure, so this can never spin.
                    self.plaintext_nodes.discard(mac)
                    if self._resolve_key(mac, node_dev)[0] is not None:
                        stop_for_key = False
                if stop_for_key:
                    if node_dev:
                        # Configured Indigo device without a usable key — actionable.
                        self.logger.error(
                            f"{mac}: {failure_exc}. No usable encryption key. Set one in the "
                            "device's Configure dialog and it will reconnect straight away."
                        )
                        self._safely(f"{mac}: status update", self._update_node_status,
                                     mac, connected=False, status="Needs encryption key")
                    else:
                        # Discovered on the network but not set up in Indigo — an
                        # expected state, not an error. INFO keeps the log clean.
                        self.logger.info(
                            f"{mac} at {d['ip']}: encrypted ESPHome device not set up "
                            "in Indigo — add it and set its API encryption key to use it. "
                            "Ignoring until then."
                        )
                    if announced:
                        self._safely(f"{mac}: Device Went Offline trigger",
                                     self._fire_event, "deviceOffline", mac)
                    self._park_connection(mac, PARK_NEEDS_KEY, failures)
                    return
            if failure_exc is not None:
                last_error = str(failure_exc) or failure_exc.__class__.__name__
                known = (OSError, ConnectionError, asyncio.TimeoutError)
                try:
                    from aioesphomeapi import APIConnectionError
                    known = known + (APIConnectionError,)
                except ImportError:
                    pass
                if not isinstance(failure_exc, known) and failures == 0:
                    self.logger.error(
                        f"{mac}: unexpected connection error: {last_error}",
                        exc_info=failure_exc,
                    )

            # --- the connection is down; decide whether to try again ---
            # Whatever happens next, the node's entity devices are offline now.
            self._safely(f"{mac}: entity device status", self._set_entity_devices_connected, mac, False)
            if self._is_ignored(mac):
                # Added to the ignore list while this task was running.
                self.logger.info(f"{mac}: on the ignore list — stopping connection attempts")
                if announced:
                    self._safely(f"{mac}: Device Went Offline trigger",
                                 self._fire_event, "deviceOffline", mac)
                self.connections.pop(mac, None)
                return
            if self._node_is_disabled(mac):
                # Disabled in Indigo: _stop_if_disabled dropped us on purpose.
                self.logger.debug(f"{mac}: Indigo device disabled; stopping connection attempts")
                self.connections.pop(mac, None)
                return

            node = self._safely(f"{mac}: device lookup", self._find_node_device, mac)
            dropped = session_start is not None and failure_exc is None
            already_said = False
            if session_start is not None:
                lasted = self._monotonic() - session_start
                if announced:
                    announced = False
                    self._safely(f"{mac}: Device Went Offline trigger",
                                 self._fire_event, "deviceOffline", mac)
                if lasted >= STABLE_SESSION_SECONDS:
                    # A drop after a good session isn't evidence the node is
                    # bogus, so the failure count starts again from scratch.
                    flaps    = 0
                    failures = 0
                    backoff  = RECONNECT_BACKOFF_INITIAL
                    if dropped:
                        last_error = "the connection dropped"
                        if self._is_flashing(mac):
                            # W2: dropped for the firmware upload started from the menu.
                            self.logger.info(f"{mac}: disconnected for its firmware upload")
                        else:
                            self.logger.warning(f"{mac}: connection dropped")
                        already_said = True
                else:
                    flaps += 1
                    if dropped:
                        last_error = f"the connection dropped after {int(lasted)} s"
                    if flaps == 1 and not quiet and self._is_flashing(mac):
                        self.logger.info(f"{mac}: disconnected for its firmware upload")
                        already_said = True
                    elif flaps == 1 and not quiet:
                        self.logger.warning(
                            f"{mac}: connection dropped after only {int(lasted)} s; "
                            "treated as a failure and retried with back-off until it stays up"
                        )
                        already_said = True
            failures += 1
            if node:
                self._safely(f"{mac}: status update", node.updateStatesOnServer, [
                    {"key": "connected", "value": False},
                    {"key": "status",    "value": "Disconnected"},
                ])

            # Adaptive logging: say it plainly once, then go quiet. A quiet run
            # is the hourly retry of a node already reported dead.
            if failures == 1 and not quiet and not already_said:
                self.logger.warning(
                    f"{mac} at {d['ip']}: connection failed: {last_error}. "
                    f"Retrying quietly with back-off."
                )
            else:
                self.logger.debug(
                    f"{mac}: connection failed ({failures}): {last_error}; "
                    f"reconnect in {backoff}s"
                )

            limit = MAX_CONNECT_FAILURES_ADOPTED if node else MAX_CONNECT_FAILURES_UNADOPTED
            if failures >= limit:
                if quiet:
                    self.logger.debug(
                        f"{mac} at {d['ip']}: still unreachable after {failures} "
                        f"attempts ({last_error}); next try in "
                        f"{PARKED_RETRY_AFTER // 60} minutes"
                    )
                elif node:
                    self.logger.warning(
                        f"{mac} at {d['ip']}: gave up after {failures} failed connections "
                        f"({last_error}); this Indigo device stays disconnected. "
                        f"Trying again in {PARKED_RETRY_AFTER // 60} minutes, or "
                        "straight away if it re-appears at a new address."
                    )
                else:
                    self.logger.warning(
                        f"{mac} at {d['ip']}: gave up after {failures} failed connections "
                        f"({last_error}); no matching Indigo device — it may not be an "
                        f"ESPHome node at all. No further attempts for "
                        f"{PARKED_RETRY_AFTER // 60} minutes. Adding it as an Indigo device "
                        "retries straight away."
                    )
                self._park_connection(mac, last_error, failures)
                return

            if await self._wait_for_stop(backoff):
                return
            backoff = min(backoff * 2, RECONNECT_BACKOFF_MAX)

    def _node_device_for_state(self, mac):
        """_find_node_device for the state-packet path, with a short negative
        cache: a node with no Indigo device used to cost a walk of the whole
        device list for every packet it sent."""
        until = self._no_node_until.get(mac)
        if until is not None and mac not in self.nodes_by_mac:
            if self._monotonic() < until:
                return None
            self._no_node_until.pop(mac, None)
        dev = self._find_node_device(mac)
        if dev is None:
            self._no_node_until[mac] = self._monotonic() + NO_NODE_DEVICE_CACHE_SECONDS
        else:
            self._no_node_until.pop(mac, None)
        return dev

    def _entity_map_of(self, mac, dev):
        """The node device's entityKeyMap, parsed once per change of its text."""
        text = dev.pluginProps.get("entityKeyMap", "") or "{}"
        cached = self._em_cache.get(mac)
        if cached is not None and cached[0] == text:
            return cached[1]
        try:
            em = json.loads(text)
            if not isinstance(em, dict):
                em = {}
        except Exception:
            em = {}
        self._em_cache[mac] = (text, em)
        return em

    def _on_entity_state(self, mac, state, replay=False):
        """v0.4.0: state updates land on the SINGLE node device for this
        MAC. Look up which state_id this entity_key maps to via the
        device's entityKeyMap, then route the write either to native
        states (if this is the primary entity) or to the corresponding
        custom state.

        v0.11.0: a further control that has an Indigo device of its own gets
        the update there too, and an event entity's event fires the Node Event
        Received triggers. An event is never cached, so a Status Request
        (replay=True) cannot fire a trigger a second time.
        """
        key = getattr(state, "key", None)
        if key is None:
            return
        is_event = self._is_event_state(state)
        conn = self.connections.get(mac)
        # A key is unique only within one platform, so a binary sensor can
        # share its key with a switch. Match the state's own kind as well, or
        # the sensor's reading landed in the switch's onOffState.
        skind = state_kind(state)
        if conn is not None and not is_event:
            # Cached by kind, key and sub-device: keyed by the key alone, a
            # binary sensor's reading replaced the switch's that shares its key,
            # and Toggle then read the sensor to choose which way to go.
            conn.setdefault("states", {})[self._state_cache_key(state, skind)] = state
        dev = self._node_device_for_state(mac)
        if dev is not None:
            em = self._entity_map_of(mac, dev)
            # Find which state_id this entity belongs to (key + kind -> state_id)
            state_id = None
            info = None
            for sid, einfo in em.items():
                try:
                    if int(einfo.get("key", -1)) != int(key):
                        continue
                except (TypeError, ValueError, AttributeError):
                    continue
                ekind = einfo.get("kind")
                if skind is not None and ekind and ekind != "node" and ekind != skind:
                    continue
                state_id = sid
                info = einfo
                break
            # An entity not in the map was added after the device was last
            # updated; the map is rebuilt on the next connect.
            if state_id is not None:
                try:
                    self._apply_v040_state(dev, state, state_id, info)
                    dev.updateStateOnServer("lastSeen", datetime.now().isoformat(timespec="seconds"))
                except Exception:
                    self.logger.exception(f"Failed to apply state to {dev.name} ({state_id})")
                if is_event and not replay:
                    self._fire_node_event(dev, state_id, str(getattr(state, "event_type", "") or ""))
        edev = self._find_entity_device(mac, key, getattr(state, "device_id", 0))
        if edev is not None and skind is not None \
                and KIND_FOR_DEVICE_TYPE.get(edev.deviceTypeId, skind) != skind:
            edev = None   # another platform's entity with the same key
        if edev is not None:
            try:
                self._apply_state_to_device(edev, state)
            except Exception:
                self.logger.exception(f"Failed to apply state to {edev.name}")

    @staticmethod
    def _is_event_state(state):
        try:
            from aioesphomeapi.model import Event
        except ImportError:
            return False
        return isinstance(state, Event)

    # ESPHome ClimateMode enum (protobuf int) -> Indigo HvacMode
    # See aioesphomeapi.model.ClimateMode for the ESPHome int values.
    # Indigo HvacMode ints: 0=Off, 1=Heat, 2=Cool, 3=HeatCool (Auto).
    _CLIMATE_MODE_ESPHOME_TO_INDIGO = {
        0: 0,    # OFF        -> Off
        1: 3,    # HEAT_COOL  -> HeatCool
        2: 2,    # COOL       -> Cool
        3: 1,    # HEAT       -> Heat
        4: 0,    # FAN_ONLY   -> Off (Indigo has no native FanOnly mode)
        5: 0,    # DRY        -> Off (no native Indigo mode)
        6: 3,    # AUTO       -> HeatCool
    }

    _CLIMATE_MODE_INDIGO_TO_ESPHOME = {
        0: 0,    # Off       -> ESPHome OFF
        1: 3,    # Heat      -> ESPHome HEAT
        2: 2,    # Cool      -> ESPHome COOL
        3: 1,    # HeatCool  -> ESPHome HEAT_COOL
    }

    def _apply_v040_state(self, dev, state, state_id, info):
        """v0.4.0 state writer.

        If state_id == "primary" we're getting an update for the entity
        that backs the node's Indigo device type (Lock/Climate/Switch/
        Light/Fan/Cover). Route into the native Indigo states for that
        device type (onOffState, brightnessLevel, hvacOperationMode, etc.)
        by delegating to the existing v0.3.x _apply_state_to_device logic
        — that handler is unchanged because the writes it makes (e.g.
        onOffState, brightnessLevel) are correct for the new model too.

        Otherwise this is a secondary entity that lives as a custom
        state on the device — write the value into that state.
        """
        from aioesphomeapi import (
            SwitchState, SensorState, BinarySensorState, LightState,
            TextSensorState, FanState, CoverState, LockEntityState, NumberState, SelectState,
        )
        if state_id == "primary":
            # A sensor node routes its headline reading into the native
            # sensorValue (with unit in the .ui). Every other node type
            # delegates to the legacy handler, whose writes target the right
            # native states (onOffState, brightnessLevel, hvacOperationMode…).
            if dev.deviceTypeId == "esphomeSensor":
                self._apply_sensor_headline(dev, state, info)
                return
            self._apply_state_to_device(dev, state)
            return

        # v0.11.0 kinds are routed by the kind recorded in the map.
        kind = (info or {}).get("kind", "")
        if kind in _ADDED_KIND_NAMES:
            self._apply_added_kind_state(dev, state, state_id, kind)
            return

        # Secondary entity — write to the dynamic state.
        if isinstance(state, SensorState):
            if getattr(state, "missing_state", False):
                return
            try:
                raw = float(state.state)
                unit = info.get("unit", "")
                if not math.isfinite(raw):
                    # ESPHome reports an unavailable reading as NaN. Writing that
                    # into a Number state poisons the state, the SQL Logger row
                    # and anything that compares against it — drop it instead and
                    # leave the last good value in place.
                    self.logger.debug(
                        f"{dev.name}: ignoring non-finite reading for '{state_id}'"
                    )
                    return
                if unit == "s":
                    # Sensor reports seconds (uptime, runtime, etc). Keep
                    # the raw stored value as integer seconds — useful for
                    # script logic ("uptime > 86400") — but show a
                    # human-readable Xd Xh Xm Xs in the .ui.
                    val = int(round(raw))
                    ui  = self._format_seconds(val)
                else:
                    # Round the RAW stored value to 2dp. Indigo's Custom
                    # States panel displays the raw state, not the .ui
                    # suffix — so for clean readings (33.60 kWh, not
                    # 33.59825134277344) the raw itself has to be rounded.
                    val = round(raw, 2)
                    ui  = f"{val:.2f} {unit}".rstrip() if unit else f"{val:.2f}"
                    if unit == "V" and within_deadband(
                            dev.states.get(state_id), val,
                            getattr(self, "voltage_deadband", DEFAULT_VOLTAGE_DEADBAND)):
                        return          # v0.9.0: mains wobble, not a change
                dev.updateStateOnServer(state_id, val, uiValue=ui)
            except (TypeError, ValueError):
                dev.updateStateOnServer(state_id, str(state.state))
        elif isinstance(state, TextSensorState):
            if getattr(state, "missing_state", False):
                return
            dev.updateStateOnServer(state_id, str(state.state))
        elif isinstance(state, BinarySensorState):
            dev.updateStateOnServer(state_id, bool(state.state))
        elif isinstance(state, NumberState):
            if getattr(state, "missing_state", False):
                return
            try:
                num = float(state.state)
            except (TypeError, ValueError):
                return
            if not math.isfinite(num):
                return
            dev.updateStateOnServer(state_id, num)
        elif isinstance(state, SelectState):
            if getattr(state, "missing_state", False):
                return
            dev.updateStateOnServer(state_id, str(state.state))
        elif isinstance(state, SwitchState):
            dev.updateStateOnServer(state_id, bool(state.state))
        elif isinstance(state, LightState):
            # Secondary light (e.g. Athom Status LED) — bool + Level
            dev.updateStatesOnServer([
                {"key": state_id,            "value": bool(state.state)},
                {"key": state_id + "Level",  "value": int(round((getattr(state, "brightness", 0) or 0) * 100))},
            ])
        elif isinstance(state, FanState):
            dev.updateStateOnServer(state_id, bool(state.state))
        elif isinstance(state, CoverState):
            pos = getattr(state, "position", None)
            updates = [{"key": state_id, "value": pos is not None and pos > 0}]
            if pos is not None:
                updates.append({"key": state_id + "Level", "value": int(round(pos * 100))})
            dev.updateStatesOnServer(updates)
        elif isinstance(state, LockEntityState):
            try:
                lock_int = int(state.state) if state.state is not None else 0
            except (TypeError, ValueError):
                lock_int = 0
            dev.updateStateOnServer(state_id, lock_int in (1, 4, 5))  # LOCKED-ish

    def _apply_added_kind_state(self, dev, state, state_id, kind):
        """Write a 0.11.0-kind entity's state to its custom state(s) on the
        node device. Every value has been checked to be the shape the kind
        sends; anything else is left alone rather than guessed at."""
        if getattr(state, "missing_state", False):
            return
        if kind == "valve":
            pos = getattr(state, "position", None)
            try:
                pct = int(round(float(pos) * 100)) if pos is not None else None
            except (TypeError, ValueError):
                pct = None
            if pct is None:
                return
            dev.updateStatesOnServer([
                {"key": state_id,           "value": pct > 0},
                {"key": state_id + "Level", "value": pct},
            ])
        elif kind == "siren":
            dev.updateStateOnServer(state_id, bool(getattr(state, "state", False)))
        elif kind == "alarm":
            from aioesphomeapi import AlarmControlPanelState
            dev.updateStateOnServer(
                state_id, enum_name(getattr(state, "state", None), AlarmControlPanelState).lower())
        elif kind == "media":
            from aioesphomeapi import MediaPlayerState
            updates = [{"key": state_id, "value": enum_name(
                getattr(state, "state", None), MediaPlayerState).lower()}]
            vol = getattr(state, "volume", None)
            try:
                if vol is not None and math.isfinite(float(vol)):
                    updates.append({"key": state_id + "Volume",
                                    "value": int(round(float(vol) * 100))})
            except (TypeError, ValueError):
                pass
            dev.updateStatesOnServer(updates)
        elif kind == "textinput":
            dev.updateStateOnServer(state_id, str(getattr(state, "state", "") or ""))
        elif kind == "event":
            dev.updateStateOnServer(state_id, str(getattr(state, "event_type", "") or ""))
        elif kind == "update":
            dev.updateStatesOnServer([
                {"key": state_id,               "value": update_status_text(state)},
                {"key": state_id + "Available", "value": update_is_available(state)},
            ])
        elif kind == "date":
            text = date_text(state)
            if text:
                dev.updateStateOnServer(state_id, text)
        elif kind == "time":
            text = time_text(state)
            if text:
                dev.updateStateOnServer(state_id, text)
        elif kind == "datetime":
            text = datetime_text(state)
            if text:
                dev.updateStateOnServer(state_id, text)

    def _apply_added_device_state(self, dev, state, kind):
        """Native and custom states for a valve, siren, alarm panel or media
        player entity device."""
        if kind == "valve":
            pos = getattr(state, "position", None)
            try:
                pct = int(round(float(pos) * 100)) if pos is not None else None
            except (TypeError, ValueError):
                pct = None
            updates = []
            if pct is not None:
                updates += [{"key": "onOffState",      "value": pct > 0},
                            {"key": "brightnessLevel", "value": pct}]
            op = getattr(state, "current_operation", None)
            if op is not None:
                try:
                    op_label = {0: "idle", 1: "opening", 2: "closing"}.get(int(op), "idle")
                except (TypeError, ValueError):
                    op_label = "idle"
                updates.append({"key": "currentOperation", "value": op_label})
            if updates:
                dev.updateStatesOnServer(updates)
        elif kind == "siren":
            dev.updateStateOnServer("onOffState", bool(getattr(state, "state", False)))
        elif kind == "alarm":
            from aioesphomeapi import AlarmControlPanelState
            name = enum_name(getattr(state, "state", None), AlarmControlPanelState).lower()
            dev.updateStatesOnServer([
                {"key": "alarmState", "value": name},
                {"key": "armed",      "value": name.startswith("armed")},
                {"key": "triggered",  "value": name == "triggered"},
            ])
        elif kind == "media":
            from aioesphomeapi import MediaPlayerState
            name = enum_name(getattr(state, "state", None), MediaPlayerState).lower()
            updates = [
                {"key": "onOffState",  "value": name in ("playing", "announcing")},
                {"key": "playerState", "value": name},
            ]
            vol = getattr(state, "volume", None)
            try:
                if vol is not None and math.isfinite(float(vol)):
                    updates.append({"key": "volume", "value": int(round(float(vol) * 100))})
            except (TypeError, ValueError):
                pass
            muted = getattr(state, "muted", None)
            if muted is not None:
                updates.append({"key": "muted", "value": bool(muted)})
            dev.updateStatesOnServer(updates)

    def _apply_sensor_headline(self, dev, state, info):
        """Write a sensor node's primary (headline) reading into the native
        Indigo sensorValue, rounded, with the unit shown in the .ui suffix."""
        from aioesphomeapi import SensorState, TextSensorState
        if isinstance(state, SensorState):
            if getattr(state, "missing_state", False):
                return
            try:
                raw = float(state.state)
            except (TypeError, ValueError):
                return
            unit = (info or {}).get("unit", "")
            if not math.isfinite(raw):
                # See _apply_v040_state — a NaN never reaches sensorValue.
                self.logger.debug(f"{dev.name}: ignoring non-finite headline reading")
                return
            if unit == "s":
                val = int(round(raw))
                ui  = self._format_seconds(val)
            else:
                val = round(raw, 2)
                ui  = f"{val:.2f} {unit}".rstrip() if unit else f"{val:.2f}"
            try:
                dev.updateStateOnServer("sensorValue", val, uiValue=ui)
            except Exception as exc:
                self.logger.debug(f"sensorValue write failed on {dev.name}: {exc}")
        elif isinstance(state, TextSensorState):
            # A text headline can't be a numeric sensorValue — surface it in the .ui.
            if getattr(state, "missing_state", False):
                return
            try:
                dev.updateStateOnServer("sensorValue", 0, uiValue=str(state.state))
            except Exception:
                pass

    def _apply_state_to_device(self, dev, state):
        """Translate an ESPHome state object into Indigo state writes."""
        from aioesphomeapi import (
            SwitchState, SensorState, BinarySensorState, LightState,
            TextSensorState, FanState, CoverState, ClimateState,
            LockEntityState, NumberState, SelectState,
        )
        # v0.11.0 kinds, which only ever reach an entity device of their own.
        kind = KIND_FOR_DEVICE_TYPE.get(getattr(dev, "deviceTypeId", ""), "")
        if kind in ("valve", "siren", "alarm", "media"):
            self._apply_added_device_state(dev, state, kind)
            return
        if isinstance(state, SwitchState):
            dev.updateStateOnServer("onOffState", bool(state.state))
        elif isinstance(state, BinarySensorState):
            dev.updateStateOnServer("onOffState", bool(state.state))
        elif isinstance(state, SensorState):
            if state.missing_state:
                return
            try:
                val = float(state.state)
            except (TypeError, ValueError):
                dev.updateStateOnServer("valueText", str(state.state))
                return
            if math.isfinite(val):
                dev.updateStateOnServer("value", val)
        elif isinstance(state, TextSensorState):
            if state.missing_state:
                return
            dev.updateStateOnServer("valueText", str(state.state))
        elif isinstance(state, LightState):
            on = bool(state.state)
            # When off, force brightnessLevel to 0. Indigo's dimmer
            # semantics auto-correct onOffState based on brightness, so
            # writing brightness=75 while onState=False would leave
            # onState=True. Keep both in lockstep.
            if on and state.brightness is not None:
                level = int(round(state.brightness * 100))
                updates = [
                    {"key": "onOffState",      "value": True},
                    {"key": "brightnessLevel", "value": level},
                ]
                # Remember the level for the next Turn On, which restores it as
                # Indigo's own dimmers do (the off sends brightness 0, which the
                # node takes as "come back at full").
                if level > 0 and dev.states.get("lastOnLevel") != level:
                    updates.append({"key": "lastOnLevel", "value": level})
                dev.updateStatesOnServer(updates)
            elif on:
                dev.updateStateOnServer("onOffState", True)
            else:
                dev.updateStatesOnServer([
                    {"key": "onOffState",      "value": False},
                    {"key": "brightnessLevel", "value": 0},
                ])
            if hasattr(state, "color_temperature") and state.color_temperature:
                dev.updateStateOnServer("colorTemp", int(state.color_temperature))
            # RGB - only write if the device actually supports color. ESPHome
            # populates state.red/green/blue even on monochromatic lights
            # (defaults of 1.0), so we can't gate on attribute presence.
            supports_rgb = bool(dev.pluginProps.get("SupportsRGB", False))
            if supports_rgb:
                if hasattr(state, "red") and state.red is not None:
                    dev.updateStateOnServer("redLevel",   int(round(state.red   * 100)))
                if hasattr(state, "green") and state.green is not None:
                    dev.updateStateOnServer("greenLevel", int(round(state.green * 100)))
                if hasattr(state, "blue") and state.blue is not None:
                    dev.updateStateOnServer("blueLevel",  int(round(state.blue  * 100)))

        elif isinstance(state, FanState):
            # ESPHome fan: state (bool), speed_level (int 0..N), oscillating,
            # direction. Map speed_level / supports_speed_levels to 0-100
            # for Indigo's brightness slider.
            on = bool(state.state)
            speed = getattr(state, "speed_level", None)
            try:
                max_speed = int((dev.pluginProps.get("speedLevels") or "0"))
            except (TypeError, ValueError):
                max_speed = 0
            if not on:
                dev.updateStatesOnServer([
                    {"key": "onOffState",      "value": False},
                    {"key": "brightnessLevel", "value": 0},
                ])
            elif speed is not None and max_speed > 0:
                pct = max(1, min(100, int(round(speed * 100 / max_speed))))
                dev.updateStatesOnServer([
                    {"key": "onOffState",      "value": True},
                    {"key": "brightnessLevel", "value": pct},
                ])
            else:
                # A fan with no speed levels: on is full, so Brighten By and Dim
                # By do not start from the 0 the last off wrote.
                dev.updateStatesOnServer([
                    {"key": "onOffState",      "value": True},
                    {"key": "brightnessLevel", "value": 100},
                ])
            if hasattr(state, "oscillating") and state.oscillating is not None:
                dev.updateStateOnServer("oscillating", bool(state.oscillating))
            if hasattr(state, "direction") and state.direction is not None:
                # ESPHome FanDirection int: 0=forward, 1=reverse
                dev.updateStateOnServer("direction",
                    "reverse" if int(state.direction) == 1 else "forward")

        elif isinstance(state, LockEntityState):
            # LockState enum: 0=NONE, 1=LOCKED, 2=UNLOCKED, 3=JAMMED,
            # 4=LOCKING, 5=UNLOCKING, 6=OPENING, 7=OPEN
            try:
                lock_int = int(state.state) if state.state is not None else 0
            except (TypeError, ValueError):
                lock_int = 0
            label_map = {0:"unknown", 1:"locked", 2:"unlocked", 3:"jammed",
                         4:"locking", 5:"unlocking", 6:"opening", 7:"open"}
            label = label_map.get(lock_int, "unknown")
            # onOffState mirrors LOCKED (treat in-transit states as still effectively locked)
            on = lock_int in (1, 4, 5)   # LOCKED, LOCKING, UNLOCKING
            dev.updateStatesOnServer([
                {"key": "onOffState", "value": on},
                {"key": "lockState",  "value": label},
            ])

        elif isinstance(state, NumberState):
            if getattr(state, "missing_state", False):
                return
            try:
                num = float(state.state)
            except (TypeError, ValueError):
                return
            if math.isfinite(num):
                dev.updateStateOnServer("value", num)

        elif isinstance(state, SelectState):
            if getattr(state, "missing_state", False):
                return
            dev.updateStateOnServer("selected", str(state.state))

        elif isinstance(state, ClimateState):
            # Convert ESPHome mode int to Indigo HvacMode int
            esp_mode = int(getattr(state, "mode", 0) or 0)
            indigo_mode = self._CLIMATE_MODE_ESPHOME_TO_INDIGO.get(esp_mode, 0)

            updates = [{"key": "hvacOperationMode", "value": indigo_mode}]

            # Current temperature (single sensor: temperatureInput1)
            cur = getattr(state, "current_temperature", None)
            if cur is not None:
                updates.append({"key": "temperatureInput1", "value": float(cur),
                                "uiValue": f"{float(cur):.1f}"})

            # Setpoints. Two-point devices use target_temperature_low/high.
            # Single-point devices put their target in target_temperature.
            if dev.pluginProps.get("twoPoint", False):
                lo = getattr(state, "target_temperature_low", None)
                hi = getattr(state, "target_temperature_high", None)
                if lo is not None:
                    updates.append({"key": "setpointHeat", "value": float(lo)})
                if hi is not None:
                    updates.append({"key": "setpointCool", "value": float(hi)})
            else:
                tgt = getattr(state, "target_temperature", None)
                if tgt is not None:
                    # Map single-point setpoint to whichever side the mode is on
                    if indigo_mode == 1:    # Heat
                        updates.append({"key": "setpointHeat", "value": float(tgt)})
                    elif indigo_mode == 2:  # Cool
                        updates.append({"key": "setpointCool", "value": float(tgt)})
                    else:
                        # Auto / Off - report on both
                        updates.append({"key": "setpointHeat", "value": float(tgt)})
                        updates.append({"key": "setpointCool", "value": float(tgt)})

            # Current HVAC action (heating / cooling / idle). By member name:
            # str() of the IntEnum is the digit, which is what used to be written.
            from aioesphomeapi import ClimateAction, ClimatePreset
            action_raw = getattr(state, "action", None)
            if action_raw is not None:
                updates.append({"key": "action",
                                "value": enum_name(action_raw, ClimateAction).lower()})

            # Preset. A custom preset, when the node uses one, says more than the
            # NONE the standard field then carries. The old isinstance(int) test
            # skipped every standard preset, because an IntEnum IS an int.
            custom = getattr(state, "custom_preset", "") or ""
            preset_raw = getattr(state, "preset", None)
            if custom:
                updates.append({"key": "preset", "value": str(custom)})
            elif preset_raw is not None:
                updates.append({"key": "preset",
                                "value": enum_name(preset_raw, ClimatePreset).lower()})

            # Fan mode, where the unit has one. Indigo knows only Auto and
            # Always On: ESPHome's AUTO and OFF read as Auto, every running mode
            # (ON, LOW, HIGH...) as Always On.
            if as_bool(dev.pluginProps.get("SupportsHvacFanMode", False)):
                fan_raw = getattr(state, "fan_mode", None)
                if fan_raw is not None:
                    from aioesphomeapi import ClimateFanMode
                    fan_name = enum_name(fan_raw, ClimateFanMode).upper()
                    fan_mode = indigo.kFanMode.Auto if fan_name in ("AUTO", "OFF") \
                        else indigo.kFanMode.AlwaysOn
                    updates.append({"key": "hvacFanMode", "value": fan_mode})

            try:
                dev.updateStatesOnServer(updates)
            except Exception as exc:
                self.logger.debug(f"Climate state write failed on {dev.name}: {exc}")

        elif isinstance(state, CoverState):
            # ESPHome cover: position (0.0-1.0), current_operation (0/1/2),
            # tilt (0.0-1.0). Map position to brightness 0-100; 0=closed,
            # 100=open. onOffState True if position > 0.
            pos = getattr(state, "position", None)
            op  = getattr(state, "current_operation", 0)
            if pos is not None:
                pct = int(round(pos * 100))
                dev.updateStatesOnServer([
                    {"key": "onOffState",      "value": pct > 0},
                    {"key": "brightnessLevel", "value": pct},
                ])
            op_map = {0: "idle", 1: "opening", 2: "closing"}
            dev.updateStateOnServer("currentOperation", op_map.get(int(op), str(op)))

    # --------------------------------------------------------
    # Indigo device lifecycle
    # --------------------------------------------------------

    def _ensure_device_folder(self, name):
        for folder in indigo.devices.folders:
            if folder.name == name:
                return folder.id
        new_folder = indigo.devices.folder.create(name)
        self.logger.info(f"Created device folder: '{name}'")
        return new_folder.id

    def _update_node_status(self, mac, connected, status):
        """Update the esphomeNode device's connection-status states."""
        self._set_entity_devices_connected(mac, connected)
        node = self._find_node_device(mac)
        if not node:
            return
        try:
            node.updateStatesOnServer([
                {"key": "connected", "value": bool(connected)},
                {"key": "status",    "value": str(status)},
            ])
        except Exception as exc:
            self.logger.debug(f"node status update failed for {mac}: {exc}")

    def _find_node_device(self, mac, include_disabled=False):
        """v0.4.0: there is now exactly one Indigo device per MAC, of one
        of several types (esphomeNode/Switch/Light/Fan/Cover/Climate/Lock)
        depending on the node's primary entity. Address is always the MAC.

        A DISABLED device is not returned unless include_disabled: disabling a
        device is the user saying "leave it alone", so its states must stop
        being written. Only the creator asks for disabled ones too, so it never
        makes a second device beside one the user has switched off.
        """
        cached = self.nodes_by_mac.get(mac)
        if cached is not None:
            # Re-fetch: an Indigo device object is a snapshot, and the cached
            # one goes stale the moment the user saves the Configure dialog —
            # which is exactly where the encryption key gets changed.
            try:
                fresh = indigo.devices[cached.id]
            except Exception:
                fresh = None
            if fresh is not None and fresh.enabled:
                self.nodes_by_mac[mac] = fresh
                return fresh
            self.nodes_by_mac.pop(mac, None)
        disabled = None
        for d in indigo.devices.iter("self"):
            # Normalised: a MAC typed by hand as "aa:bb:..." is the same node.
            if normalise_mac(d.address) == mac and d.deviceTypeId in self._OUR_DEVICE_TYPES:
                if d.enabled:
                    self.nodes_by_mac[mac] = d
                    return d
                if disabled is None:
                    disabled = d
        return disabled if include_disabled else None

    # Props a node device keeps when it has to be made again as another type.
    # Capability props are left behind on purpose: a sensor's SupportsSensorValue
    # carried onto a relay would give the relay a sensor value.
    _CARRIED_NODE_PROPS = ("encryptionKey", "forwardLogs", "nodeLogLevel",
                           "nodeActions", "entityDevicesMade")

    def _pinned_primary(self, existing, entities):
        """The existing device's primary entity, if the node still has it.

        Matched by key AND kind (a key is unique only within one platform).
        Returns the entity, or None when the device had no primary or it has
        gone. Keeping it means a firmware change that adds or reorders switches
        can never move an existing device, and every automation on it, onto
        another relay.
        """
        try:
            em = json.loads(existing.pluginProps.get("entityKeyMap", "") or "{}")
            old = em.get("primary") if isinstance(em, dict) else None
            old_key = int(old.get("key")) if isinstance(old, dict) else None
        except (TypeError, ValueError, AttributeError):
            old, old_key = None, None
        if old_key is None:
            return None
        old_kind = old.get("kind") or KIND_FOR_DEVICE_TYPE.get(existing.deviceTypeId)
        if existing.deviceTypeId == "esphomeSensor":
            old_kind = old_kind or "sensor"
        for e in entities:
            try:
                if int(getattr(e, "key", -1)) != old_key:
                    continue
            except (TypeError, ValueError):
                continue
            if old_kind and old_kind != "node" and entity_kind(e, ENTITY_KINDS_ORIGINAL) != old_kind:
                continue
            return e
        return None

    @staticmethod
    def _entity_label(entity):
        if entity is None:
            return "none"
        return f"'{entity.name or getattr(entity, 'object_id', '') or entity.key}'"

    def _free_device_name(self, wanted):
        """wanted, or wanted with " 2", " 3"... if an Indigo device already has
        that name. Indigo refuses a taken name and adds no suffix itself."""
        try:
            taken = {d.name for d in indigo.devices.iter()}
        except Exception:
            return wanted
        if wanted not in taken:
            return wanted
        n = 2
        while f"{wanted} {n}" in taken:
            n += 1
        return f"{wanted} {n}"

    def _forget_migration_key(self, mac):
        """The v0.4.0 snapshot's key for this MAC has done its job once a device
        exists for it: drop it, so a key the user clears later is not offered
        back to the node from the snapshot."""
        saved = self._migration_saved_keys()
        if mac not in saved:
            return
        saved.pop(mac, None)
        try:
            self.pluginPrefs["migration_v040_saved_keys"] = json.dumps(saved)
        except Exception as exc:
            self.logger.debug(f"{mac}: could not prune the saved migration key: {exc}")

    def _ensure_node_device(self, mac, device_info, entities, allow_create=True):
        """v0.4.0 one-device-per-node creator and updater.

        Picks the Indigo device type from the entity list (Lock > Climate >
        Switch > Light > Fan > Cover > else esphomeNode), builds the
        entityKeyMap describing every entity's state ID + kind, and
        creates or updates the single Indigo device for this node.

        An existing device keeps its type and primary entity for as long as
        the node still has that entity. Only when it has gone is the primary
        chosen again (with a WARNING), and only a change of type makes the
        device again, which loses its id: that is logged as a WARNING naming
        what goes with it, and if the old device cannot be deleted nothing new
        is made beside it.

        allow_create: the auto-create preference. With it off an existing
        device is still brought up to date; only a new one is not made.

        On create, looks up any saved encryption key from the v0.4.0
        migration snapshot and applies it so encrypted-rig style nodes
        don't need their key re-entered after the upgrade.
        """
        ip   = self.discovered[mac]["ip"]
        port = self.discovered[mac]["port"]
        host = self.discovered[mac]["hostname"]
        board = getattr(device_info, "model", "") or ""
        esp_v = getattr(device_info, "esphome_version", "") or ""

        existing = self._find_node_device(mac, include_disabled=True)
        if existing and not existing.enabled:
            # The user has switched it off. Neither update it nor create a
            # second device beside it.
            self.logger.debug(f"{mac}: Indigo device '{existing.name}' is disabled; leaving it alone")
            return None
        if existing is None and not allow_create:
            return None

        carried = {}
        if existing and not entities:
            # An empty entity list says nothing about what the node is: keep
            # the type and the map it already has.
            self.logger.debug(f"{mac}: the node listed no entities; keeping its device as it is")
            type_id = existing.deviceTypeId
            try:
                entity_key_map = json.loads(existing.pluginProps.get("entityKeyMap", "") or "{}")
            except Exception:
                entity_key_map = {}
            extra_props = {}
        else:
            pinned = self._pinned_primary(existing, entities) if existing else None
            if pinned is not None:
                type_id, primary_entity = existing.deviceTypeId, pinned
            else:
                type_id, primary_entity = self._classify_node_type(entities)
            entity_key_map = self._build_entity_key_map(entities, primary_entity)
            # Per-type extra pluginProps (capabilities derived from primary entity)
            extra_props = self._props_for_primary(type_id, primary_entity)

            if existing and pinned is None and existing.deviceTypeId == type_id:
                old_name = None
                try:
                    old = json.loads(existing.pluginProps.get("entityKeyMap", "") or "{}").get("primary")
                    old_name = old.get("name") if isinstance(old, dict) else None
                except Exception:
                    old_name = None
                if old_name is not None or primary_entity is not None:
                    self.logger.warning(
                        f"{existing.name} ({mac}): the entity it controlled "
                        f"('{old_name}') is no longer on the node, so it now controls "
                        f"{self._entity_label(primary_entity)}. Check any schedule, "
                        "trigger or HomeKit accessory that uses this device."
                    )

        if existing and existing.deviceTypeId != type_id:
            # Indigo forbids a deviceTypeId change, so it has to be made again.
            self.logger.warning(
                f"{existing.name} ({mac}, id {existing.id}): the node is now a "
                f"{type_id}, not a {existing.deviceTypeId}, so the device is being made "
                "again. Its id changes: triggers that watch it are deleted with it, and "
                "schedules, action groups, control pages and HomeKit accessories that use "
                "it need pointing at the new one."
            )
            try:
                indigo.device.delete(existing.id)
            except Exception as exc:
                self.logger.warning(
                    f"{existing.name} ({mac}): could not delete the old device ({exc}); "
                    "leaving it as it is rather than making a second device beside it."
                )
                self.nodes_by_mac.pop(mac, None)
                return None
            self.nodes_by_mac.pop(mac, None)
            carried = {k: existing.pluginProps.get(k) for k in self._CARRIED_NODE_PROPS
                       if existing.pluginProps.get(k) not in (None, "")}
            carried["_name"]     = existing.name
            carried["_folderId"] = getattr(existing, "folderId", 0) or 0
            carried["_oldId"]    = existing.id
            existing = None

        if existing:
            props = dict(existing.pluginProps)
            props.update({
                "ip":             ip,
                "port":           str(port),
                "hostname":       host,
                "boardModel":     board,
                "esphomeVersion": esp_v,
                "entityKeyMap":   json.dumps(entity_key_map),
            })
            props.update(extra_props)
            try:
                existing.replacePluginPropsOnServer(props)
                existing = indigo.devices[existing.id]   # re-fetch — stale
                existing.stateListOrDisplayStateIdChanged()
                existing.updateStateOnServer("connected", True)
                existing.updateStateOnServer("status",    "Online")
                self._write_node_info_states(existing, mac, ip, board, esp_v, entity_key_map)
            except Exception as exc:
                self.logger.debug(f"props/state update failed for {mac}: {exc}")
            self.nodes_by_mac[mac] = existing
            self._forget_migration_key(mac)
            return existing

        # Create new device
        name = None
        try:
            folder_id = carried.pop("_folderId", 0) or self._ensure_device_folder(DEVICE_FOLDER_NAME)
            old_name  = carried.pop("_name", None)
            old_id    = carried.pop("_oldId", None)
            props = {
                "address":        mac,
                "hostname":       host,
                "ip":             ip,
                "port":           str(port),
                "boardModel":     board,
                "esphomeVersion": esp_v,
                "entityKeyMap":   json.dumps(entity_key_map),
            }
            # Restore any preserved encryption key for this MAC
            saved = self._migration_saved_keys()
            if mac in saved:
                props["encryptionKey"] = saved[mac]
            props.update(carried)
            props.update(extra_props)
            name = self._free_device_name(old_name or host or getattr(device_info, "name", "") or mac)
            dev = indigo.device.create(
                protocol=indigo.kProtocol.Plugin,
                pluginId=self.pluginId,
                address=mac,
                name=name,
                deviceTypeId=type_id,
                props=props,
                folder=folder_id,
            )
            dev.subModel = f"{ip} - {board}" if board else ip
            dev.replaceOnServer()
            dev = indigo.devices[dev.id]                     # re-fetch
            dev.stateListOrDisplayStateIdChanged()
            dev.updateStateOnServer("connected", True)
            dev.updateStateOnServer("status",    "Online")
            self._write_node_info_states(dev, mac, ip, board, esp_v, entity_key_map)
            self.nodes_by_mac[mac] = dev
            self._no_node_until.pop(mac, None)
            self._forget_migration_key(mac)
            if old_id is not None:
                self.logger.warning(
                    f"Made {dev.name} ({mac}) again as a {type_id}: new id {dev.id}, "
                    f"replacing id {old_id}."
                )
            else:
                self.logger.info(
                    f"Created Indigo device: {dev.name} ({mac}) type={type_id} "
                    f"with {len(entity_key_map)} entities mapped to states "
                    f"in folder '{DEVICE_FOLDER_NAME}'"
                )
            return dev
        except Exception as exc:
            if "NameNotUnique" in f"{type(exc).__name__} {exc}":
                # The name was taken between the check and the create. Say it
                # once, without a traceback; the next connect tries again.
                if mac not in self._name_clash_warned:
                    self._name_clash_warned.add(mac)
                    self.logger.warning(
                        f"{mac}: could not create its Indigo device because the name "
                        f"'{name}' is already taken. Rename the other device, or add this "
                        "one by hand."
                    )
                return None
            self.logger.exception(f"Failed to create node device for {mac}")
            return None

    def _props_for_primary(self, type_id, primary_entity):
        """Capability flags / metadata derived from the primary entity for
        each Indigo device type. These mirror the per-entity extra_props
        used in the v0.3.x model (light SupportsRGB, fan speedLevels,
        climate visualMin/Max, etc.) so the dimmer / thermostat / etc.
        controls in Indigo's UI work natively."""
        if primary_entity is None:
            return {}
        if type_id == "esphomeSensor":
            # Sensor-class node: the native sensorValue must exist, so set
            # SupportsSensorValue in props at creation (hidden XML defaults are
            # NOT applied by indigo.device.create — reserved-state gotcha).
            return {
                "SupportsSensorValue": True,
                "SupportsOnState":     False,
                "unit": getattr(primary_entity, "unit_of_measurement", "") or "",
            }
        from aioesphomeapi import (
            LightInfo, FanInfo, CoverInfo, ClimateInfo, LockInfo,
        )
        # Node devices and 0.11.0 entity devices share these capability props.
        kind = KIND_FOR_DEVICE_TYPE.get(type_id, "")
        if kind in ("valve", "siren", "alarm", "media"):
            return self._props_for_added_kind(kind, primary_entity)
        if isinstance(primary_entity, LightInfo) and kind == "light":
            return light_capability_props(
                getattr(primary_entity, "supported_color_modes", []) or [],
                getattr(primary_entity, "min_mireds", 0),
                getattr(primary_entity, "max_mireds", 0),
            )
        if isinstance(primary_entity, FanInfo) and kind == "fan":
            return {
                "speedLevels":         str(getattr(primary_entity, "supported_speed_count", 0) or 0),
                "supportsOscillation": bool(getattr(primary_entity, "supports_oscillation", False)),
                "supportsDirection":   bool(getattr(primary_entity, "supports_direction", False)),
            }
        if isinstance(primary_entity, CoverInfo) and kind == "cover":
            return {
                "supportsPosition": bool(getattr(primary_entity, "supports_position", True)),
                "supportsTilt":     bool(getattr(primary_entity, "supports_tilt", False)),
                "supportsStop":     bool(getattr(primary_entity, "supports_stop", False)),
                "deviceClass":      getattr(primary_entity, "device_class", "") or "",
            }
        if isinstance(primary_entity, LockInfo) and kind == "lock":
            return {
                "supportsOpen": bool(getattr(primary_entity, "supports_open", False)),
                "requiresCode": bool(getattr(primary_entity, "requires_code", False)),
            }
        if isinstance(primary_entity, ClimateInfo) and kind == "climate":
            from aioesphomeapi import ClimateMode
            modes      = list(getattr(primary_entity, "supported_modes", []) or [])
            # By member name, never str(): str() of the IntEnum is the digit.
            mode_names = [enum_name(m, ClimateMode).upper() for m in modes]
            has_heat   = any("HEAT" in n for n in mode_names)   # HEAT, HEAT_COOL
            has_cool   = any("COOL" in n for n in mode_names)   # COOL, HEAT_COOL
            two_point  = bool(getattr(primary_entity, "supports_two_point_target_temperature", False))
            from aioesphomeapi import ClimateFanMode
            fan_modes  = [enum_name(m, ClimateFanMode).upper()
                          for m in (getattr(primary_entity, "supported_fan_modes", []) or [])]
            return {
                "visualMin":               str(getattr(primary_entity, "visual_min_temperature", 0) or 0),
                "visualMax":               str(getattr(primary_entity, "visual_max_temperature", 0) or 0),
                "supportedModes":          ", ".join(mode_names),
                "twoPoint":                two_point,
                "NumTemperatureInputs":    "1" if getattr(primary_entity, "supports_current_temperature", False) else "0",
                "SupportsHeatSetpoint":    has_heat or two_point,
                "SupportsCoolSetpoint":    has_cool or two_point,
                "SupportsHvacOperationMode": True,
                # Indigo's fan control has Auto and Always On only, so it is
                # offered when the unit has at least one of those two.
                "SupportsHvacFanMode":     bool({"AUTO", "ON"} & set(fan_modes)),
                "supportedFanModes":       ", ".join(fan_modes),
            }
        return {}

    @staticmethod
    def _props_for_added_kind(kind, entity):
        """Capability props for a valve, siren, alarm panel or media player."""
        if kind == "valve":
            return {
                "supportsPosition": bool(getattr(entity, "supports_position", False)),
                "supportsStop":     bool(getattr(entity, "supports_stop", False)),
                "deviceClass":      getattr(entity, "device_class", "") or "",
            }
        if kind == "siren":
            return {
                "tones":            ", ".join(str(t) for t in (getattr(entity, "tones", []) or [])),
                "supportsVolume":   bool(getattr(entity, "supports_volume", False)),
                "supportsDuration": bool(getattr(entity, "supports_duration", False)),
            }
        if kind == "alarm":
            try:
                features = int(getattr(entity, "supported_features", 0) or 0)
            except (TypeError, ValueError):
                features = 0
            return {
                "requiresCode":      bool(getattr(entity, "requires_code", False)),
                "requiresCodeToArm": bool(getattr(entity, "requires_code_to_arm", False)),
                "supportedFeatures": str(features),
            }
        if kind == "media":
            return {"supportsPause": bool(getattr(entity, "supports_pause", False))}
        return {}

    # --------------------------------------------------------
    # v0.11.0: one Indigo device for every further control
    # --------------------------------------------------------

    def _entity_device_kind(self, entity, entities, primary_key):
        """The kind of a further control that should get a device of its own,
        or None. Skipped: the node's primary entity (the node device already
        controls it), config and diagnostic entities, entities the firmware
        hides by default, and a plug's status LED."""
        kind = entity_kind(entity)
        if kind not in ENTITY_DEVICE_TYPE_FOR_KIND:
            return None
        if primary_key is not None and getattr(entity, "key", None) == primary_key:
            return None
        if _entity_category_int(entity) != 0:
            return None
        if getattr(entity, "disabled_by_default", False):
            return None
        if kind == "light" and light_is_status_only(entity, entities):
            return None
        return kind

    @staticmethod
    def _entity_device_id_of(dev):
        """The ESPHome sub-device id an entity device belongs to (0: the node)."""
        try:
            return int(dev.pluginProps.get("deviceId", 0) or 0)
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _made_token(key, device_id=0):
        """How an entity is listed in the node's entityDevicesMade: the bare key
        for the node itself (as every list before 0.12.0 holds), "key@id" for a
        sub-device."""
        return f"{int(key)}@{int(device_id)}" if device_id else int(key)

    @staticmethod
    def _parse_made(text):
        made = set()
        try:
            items = json.loads(text or "[]")
        except (TypeError, ValueError):
            return made
        for item in items if isinstance(items, list) else []:
            if isinstance(item, str) and "@" in item:
                made.add(item)
                continue
            try:
                made.add(int(item))
            except (TypeError, ValueError):
                continue
        return made

    def _scan_entity_devices(self, mac):
        """{slot: device} for every entity device of this node, disabled ones
        too. Where two devices claim one slot an enabled one wins, so a
        disabled copy cannot hide the working device."""
        found = {}
        for d in indigo.devices.iter("self"):
            if d.deviceTypeId not in ENTITY_DEVICE_TYPES:
                continue
            props = d.pluginProps
            if normalise_mac(props.get("nodeMac", "")) != mac:
                continue
            try:
                key = int(props.get("entityKey", 0))
            except (TypeError, ValueError):
                continue
            slot = entity_slot(mac, key, self._entity_device_id_of(d))
            held = found.get(slot)
            if held is None or (not getattr(held, "enabled", True) and getattr(d, "enabled", True)):
                found[slot] = d
        return found

    def _ensure_entity_devices(self, mac, node_dev, entities, allow_create=True):
        """Make an Indigo device for every further control on the node that
        has none, and keep the capability props of those that exist current.

        A device the user deleted is not made again: the keys already made are
        remembered on the node device (entityDevicesMade), and only the menu
        item Make Devices for Every Control brings them back. A disabled one is
        left alone. Asyncio thread only.
        """
        # The primary the node device actually holds (W1: it is kept across
        # firmware changes, so classifying afresh here could disagree with it).
        primary = self._pinned_primary(node_dev, entities)
        if primary is None and '"primary"' not in (node_dev.pluginProps.get("entityKeyMap", "") or ""):
            # No stored primary to keep (a device from before the map, or one
            # made by hand): fall back to choosing it as a new node would.
            _, primary = self._classify_node_type(entities)
        primary_key = getattr(primary, "key", None) if primary is not None else None
        made = self._parse_made(node_dev.pluginProps.get("entityDevicesMade", ""))
        made_before = set(made)
        existing = self._scan_entity_devices(mac)
        force = mac in self._remake_entity_devices
        self._remake_entity_devices.discard(mac)
        created = 0
        for e in entities:
            kind = self._entity_device_kind(e, entities, primary_key)
            if kind is None:
                continue
            key = int(e.key)
            device_id = int(getattr(e, "device_id", 0) or 0)
            slot = entity_slot(mac, key, device_id)
            token = self._made_token(key, device_id)
            type_id = ENTITY_DEVICE_TYPE_FOR_KIND[kind]
            dev = existing.get(slot)
            if dev is not None:
                made.add(token)
                if not dev.enabled:
                    continue
                self.entity_devs[slot] = dev.id
                self._refresh_entity_device_props(dev, type_id, e)
                continue
            if token in made and not force:
                continue        # the user deleted it; leave it deleted
            if not allow_create:
                continue        # auto-create is off: keep only what exists
            dev = self._create_entity_device(mac, node_dev, e, type_id)
            if dev is not None:
                made.add(token)
                created += 1
        if made != made_before:
            try:
                fresh = indigo.devices[node_dev.id]
                props = dict(fresh.pluginProps)
                props["entityDevicesMade"] = json.dumps(sorted(made, key=str))
                fresh.replacePluginPropsOnServer(props)
                self.nodes_by_mac[mac] = indigo.devices[node_dev.id]
            except Exception as exc:
                self.logger.debug(f"{mac}: could not record the entity devices made: {exc}")
        return created

    def _entity_device_props(self, mac, entity, type_id):
        props = {
            "nodeMac":    mac,
            "entityKey":  str(int(entity.key)),
            "entityName": entity.name or entity.object_id or "",
            "objectId":   getattr(entity, "object_id", "") or "",
        }
        # Only a sub-device's entity carries it, so a device made before 0.12.0
        # is not rewritten (a props write restarts the device).
        if int(getattr(entity, "device_id", 0) or 0):
            props["deviceId"] = str(int(entity.device_id))
        props.update(self._props_for_primary(type_id, entity))
        return props

    def _refresh_entity_device_props(self, dev, type_id, entity):
        """Bring capability props up to date after a firmware change. Writes
        only when something differs, because a props write restarts the device."""
        mac = normalise_mac(dev.pluginProps.get("nodeMac", ""))
        wanted = self._entity_device_props(mac, entity, type_id)
        current = dict(dev.pluginProps)
        if all(current.get(k) == v for k, v in wanted.items()):
            return
        current.update(wanted)
        try:
            dev.replacePluginPropsOnServer(current)
        except Exception as exc:
            self.logger.debug(f"{dev.name}: props refresh failed: {exc}")

    @staticmethod
    def _name_is_taken(exc):
        """Indigo refuses a name already in use with NameNotUniqueError (it adds
        no -1 of its own), raised as a ValueError whose text names it."""
        return "NameNotUnique" in f"{type(exc).__name__} {exc}"

    def _create_entity_device(self, mac, node_dev, entity, type_id):
        """Create one entity device, grouped with the node device where Indigo
        allows it, in the node device's folder.

        A taken name is tried again with the kind, then the entity key, added;
        a creation that still fails is reported once per entity per run, not
        at every reconnect."""
        label = entity.name or entity.object_id or str(entity.key)
        base = f"{node_dev.name} - {label}"
        kind = KIND_FOR_DEVICE_TYPE.get(type_id, "")
        key = int(entity.key)
        device_id = int(getattr(entity, "device_id", 0) or 0)
        slot = entity_slot(mac, key, device_id)
        names = [base, f"{base} ({kind})" if kind else None, f"{base} ({key})"]
        props = self._entity_device_props(mac, entity, type_id)
        folder_id = getattr(node_dev, "folderId", 0) or 0
        if not folder_id:
            try:
                folder_id = self._ensure_device_folder(DEVICE_FOLDER_NAME)
            except Exception:
                folder_id = 0
        address = f"{mac}-{key}" if not device_id else f"{mac}-{key}-{device_id}"
        dev = None
        last_exc = None
        for name in [n for n in names if n]:
            kwargs = dict(
                protocol=indigo.kProtocol.Plugin,
                pluginId=self.pluginId,
                address=address,
                name=name,
                deviceTypeId=type_id,
                props=props,
                folder=folder_id,
            )
            try:
                try:
                    dev = indigo.device.create(groupWithDevice=node_dev.id, **kwargs)
                except TypeError:
                    # A host without device grouping: the device is still made, ungrouped.
                    dev = indigo.device.create(**kwargs)
                break
            except Exception as exc:
                last_exc = exc
                dev = None
                if self._name_is_taken(exc):
                    continue
                break
        if dev is None:
            if slot in self._entity_create_failed:
                self.logger.debug(f"Still cannot create a device for '{label}' on "
                                  f"{node_dev.name}: {last_exc}")
            else:
                self._entity_create_failed.add(slot)
                self.logger.error(
                    f"Failed to create a device for '{label}' on {node_dev.name}: {last_exc}. "
                    "Tried again at the next connection, without logging this again until "
                    "the plugin restarts."
                )
            return None
        self._entity_create_failed.discard(slot)
        try:
            dev = indigo.devices[dev.id]
            dev.stateListOrDisplayStateIdChanged()
            self.entity_devs[slot] = dev.id
            # Only ever made while the node is connected.
            dev.updateStateOnServer("connected", True)
            self.logger.info(f"Created Indigo device: {dev.name} for '{label}' on {node_dev.name}")
            if type_id in UNPROVEN_ENTITY_DEVICE_TYPES:
                self.logger.info(
                    f"{dev.name}: this kind of device is built from the ESPHome documents and "
                    "has not yet been proven on real hardware. If it works (or does not) for "
                    "you, please say so on the plugin's GitHub page."
                )
        except Exception:
            self.logger.exception(f"Made a device for '{label}' on {node_dev.name}, "
                                  "but could not set it up")
            return dev
        # Made from the menu after the node's states have gone by: show the
        # entity as it is now rather than Off until it next changes.
        self._schedule_replay(mac, dev.name, slot, kind)
        return dev

    def _schedule_replay(self, mac, name, slot, kind=None):
        """Re-apply the cached state of one entity (slot, of platform kind) on
        the asyncio thread, quietly, when the node is live. Reads only: it
        never sends a command."""
        loop = self.async_loop
        if loop is None or not loop.is_running() or not self._node_is_live(mac):
            return
        loop.call_soon_threadsafe(self._replay_cached_states, mac, name, slot, True, kind)

    def _find_entity_device(self, mac, key, device_id=0):
        """The enabled entity device for this entity, or None. Cache only: the
        cache is filled by deviceStartComm and by creation, so an entity with
        no device costs nothing per state update."""
        slot = entity_slot(mac, key, device_id)
        return self._device_in_slot(slot)

    def _device_in_slot(self, slot):
        dev_id = self.entity_devs.get(slot)
        if dev_id is None:
            return None
        try:
            dev = indigo.devices[dev_id]
        except Exception:
            self.entity_devs.pop(slot, None)
            return None
        if not getattr(dev, "enabled", True):
            return None
        return dev

    def _set_entity_devices_connected(self, mac, connected):
        """Mirror the node's connection onto each of its entity devices."""
        for slot in list(self.entity_devs):
            if slot[0] != mac:
                continue
            dev = self._device_in_slot(slot)
            if dev is None or dev.states.get("connected") == bool(connected):
                continue
            try:
                dev.updateStateOnServer("connected", bool(connected))
            except Exception as exc:
                self.logger.debug(f"{dev.name}: connected state write failed: {exc}")

    def _store_node_actions(self, mac, services):
        """Keep the node's API actions (name and typed arguments) on the node
        device, so the Run Node Action dialog can list them while it is offline."""
        node = self._find_node_device(mac)
        if node is None:
            return
        spec = []
        for svc in services or []:
            name = getattr(svc, "name", "")
            if not name:
                continue
            spec.append({
                "name": name,
                "args": [{"name": getattr(a, "name", ""),
                          "type": node_action_arg_type(getattr(a, "type", None))}
                         for a in (getattr(svc, "args", []) or [])],
            })
        spec.sort(key=lambda x: x["name"].lower())
        text = json.dumps(spec)
        if (node.pluginProps.get("nodeActions", "") or "[]") == text:
            return
        try:
            props = dict(node.pluginProps)
            props["nodeActions"] = text
            node.replacePluginPropsOnServer(props)
            self.nodes_by_mac[mac] = indigo.devices[node.id]
        except Exception as exc:
            self.logger.debug(f"{mac}: could not store the node's actions: {exc}")

    def _write_node_info_states(self, dev, mac, ip, board, esp_v, entity_key_map):
        """Populate the plugin-supplied node info states (ipAddress,
        macAddress, boardModel, esphomeVersion). These mirror what the
        Athom firmware exposes via dedicated entities but apply to any
        node regardless of what its YAML chose to expose.

        If the firmware does export an entity with the same state_id
        (e.g. Athom's IP Address text sensor maps to "ipAddress"), the
        entity write will overwrite ours on the next state update —
        which is what we want (the entity might be more up-to-date if
        the device gets a new DHCP lease).
        """
        # Format the bare MAC ("8CCE4E574F8D") as the colon-separated
        # form humans expect ("8C:CE:4E:57:4F:8D")
        formatted_mac = ":".join(mac[i:i+2] for i in range(0, len(mac), 2)) if mac else ""
        updates = []
        for sid, val in (
            ("ipAddress",      ip or ""),
            ("macAddress",     formatted_mac),
            ("boardModel",     board or ""),
            ("esphomeVersion", esp_v or ""),
        ):
            if sid in entity_key_map:
                continue   # firmware-driven entity wins
            updates.append({"key": sid, "value": str(val)})
        if updates:
            try:
                dev.updateStatesOnServer(updates)
            except Exception as exc:
                self.logger.debug(f"node info state write failed for {mac}: {exc}")

    def _migration_saved_keys(self):
        """Read the v0.4.0 migration's saved encryption-key snapshot."""
        try:
            return json.loads(self.pluginPrefs.get("migration_v040_saved_keys", "") or "{}")
        except Exception:
            return {}


    # --------------------------------------------------------
    # Indigo native control callbacks
    # --------------------------------------------------------

    @staticmethod
    def _node_mac(dev):
        """A node device's MAC in the plugin's form (12 upper-case hex digits).
        An address typed by hand as aa:bb:... still finds its node; one that is
        not a MAC at all is used as it stands."""
        address = getattr(dev, "address", "") or ""
        mac = normalise_mac(address)
        return mac if len(mac) == 12 else address

    def _target(self, dev):
        """(mac, entity key, kind, sub-device id) behind a node device or an
        entity device.

        A node device is addressed by its MAC and controls its primary entity
        (entityKeyMap "primary"); an entity device carries nodeMac, entityKey
        and, on an ESPHome sub-device, deviceId in its props. key is 0 when it
        cannot be read.
        """
        kind = KIND_FOR_DEVICE_TYPE.get(dev.deviceTypeId, "")
        if dev.deviceTypeId in ENTITY_DEVICE_TYPES:
            mac = normalise_mac(dev.pluginProps.get("nodeMac", ""))
            try:
                key = int(dev.pluginProps.get("entityKey", 0) or 0)
            except (TypeError, ValueError):
                key = 0
            return mac, key, kind, self._entity_device_id_of(dev)
        try:
            primary = json.loads(dev.pluginProps.get("entityKeyMap", "") or "{}").get("primary", {})
            key = int(primary.get("key", 0))
            device_id = int(primary.get("deviceId", 0) or 0)
        except Exception:
            key, device_id = 0, 0
        return self._node_mac(dev), key, kind, device_id

    def _target_of(self, dev):
        """(mac, entity key, kind): _target without the sub-device id."""
        return self._target(dev)[:3]

    @staticmethod
    def _state_cache_key(state, kind=None):
        """The states cache key for a state packet: (kind, key, sub-device id).
        kind is "" when the platform is not known."""
        if kind is None:
            kind = state_kind(state)
        try:
            device_id = int(getattr(state, "device_id", 0) or 0)
        except (TypeError, ValueError):
            device_id = 0
        return (kind or "", int(getattr(state, "key", 0) or 0), device_id)

    def _cached_state(self, mac, key, device_id=0, kind=None):
        """The last state object the entity sent, or None.

        kind picks the platform; a key is unique only within one. With no kind
        the one cached state with that key and sub-device is returned, and
        None when two platforms share the key (it cannot tell which)."""
        states = (self.connections.get(mac) or {}).get("states") or {}
        try:
            key = int(key)
            device_id = int(device_id or 0)
        except (TypeError, ValueError):
            return None
        if kind:
            return states.get((kind, key, device_id))
        found = [st for (k, ky, di), st in list(states.items())
                 if ky == key and di == device_id]
        return found[0] if len(found) == 1 else None

    def _is_on_now(self, mac, key, kind, device_id=0, fallback=None):
        """Is the entity on? The device's own last report first, and the
        Indigo state (fallback) only when the device has sent nothing. A
        report that says neither (a jammed lock, say) is None: unknown."""
        state = self._cached_state(mac, key, device_id, kind)
        if state is None:
            return fallback
        return entity_is_on(kind, state)

    @staticmethod
    def _restore_level(dev):
        """The brightness a light last had while on (1-100), or None."""
        level = finite_float(dev.states.get("lastOnLevel"))
        if level is None:
            return None
        level = int(round(level))
        return level if 1 <= level <= 100 else None

    @staticmethod
    def _action_level(action):
        """Indigo's actionValue as a whole number, or None when it is not one."""
        value = finite_float(getattr(action, "actionValue", None))
        return None if value is None else int(round(value))

    def actionControlUniversal(self, action, dev):
        """Status Request (and the other universal actions) for every device
        class. Indigo sends Send Status Request here; a relay or dimmer may
        also get it through actionControlDevice."""
        ua = getattr(action, "deviceAction", None)
        if ua == indigo.kUniversalAction.RequestStatus:
            self._request_status(dev)
            return
        self.logger.debug(f"Unhandled universal action {ua} on {dev.name}")

    def actionControlDevice(self, action, dev):
        """Single Indigo dispatcher for both relay and dimmer actions.

        v0.4.0: dev is now the SINGLE node device, and the primary
        entity's ESPHome key lives in pluginProps["entityKeyMap"]
        under state_id "primary". v0.11.0: dev may also be an entity device,
        which carries its node's MAC and its entity key in its props.
        Dispatch is by the kind of entity behind the device.

        Every command is checked against a live connection and sent once, on
        the connection thread (_send_command). None is ever re-sent.
        """
        # Indigo's own examples name Status Request both ways; accept either.
        if action.deviceAction in (indigo.kDeviceAction.RequestStatus,
                                   indigo.kUniversalAction.RequestStatus):
            self._request_status(dev)
            return
        mac, key, kind, device_id = self._target(dev)
        if not key:
            self.logger.warning(f"{dev.name}: no entity key found, so there is nothing to control")
            return
        if kind == "climate":
            # Indigo routes thermostat actions to actionControlThermostat.
            self.logger.debug(f"Climate device on actionControlDevice path: {action.deviceAction}")
            return
        call = self._native_command(dev, action, mac, key, kind, device_id)
        if call is None:
            return
        client = self._live_client(dev, mac)
        if client is None:
            return
        method, kwargs = call
        if device_id:
            kwargs["device_id"] = device_id
        self._send_command(dev.name, client, method, kwargs)

    def _native_command(self, dev, action, mac, key, kind, device_id):
        """(method, kwargs) for an Indigo relay or dimmer action, or None
        (logged) when there is nothing to send."""
        da = action.deviceAction
        is_on = None
        if da == indigo.kDeviceAction.Toggle:
            # The device's own last report decides, not a possibly stale Indigo state.
            is_on = self._is_on_now(mac, key, kind, device_id, fallback=bool(dev.onState))

        if kind in ("switch", "siren"):
            method = "switch_command" if kind == "switch" else "siren_command"
            if da == indigo.kDeviceAction.TurnOn:
                return method, {"key": key, "state": True}
            if da == indigo.kDeviceAction.TurnOff:
                return method, {"key": key, "state": False}
            if da == indigo.kDeviceAction.Toggle:
                return method, {"key": key, "state": not is_on}
            self.logger.debug(f"Unhandled {kind} action {da} on {dev.name}")
            return None

        if kind == "light":
            # Empirically, ESPHome's light_command(state=False) without
            # an explicit brightness can be silently dropped on some
            # light types (monochromatic + default_transition_length).
            # Always send brightness alongside state for unambiguous intent.
            # Turn On restores the level the light last had while on, as
            # Indigo's own dimmers do; with none known the node decides.
            if da == indigo.kDeviceAction.Toggle:
                da = indigo.kDeviceAction.TurnOff if is_on else indigo.kDeviceAction.TurnOn
            if da == indigo.kDeviceAction.TurnOn:
                kwargs = {"key": key, "state": True}
                level = self._restore_level(dev)
                if level is not None:
                    kwargs["brightness"] = level / 100.0
                return "light_command", kwargs
            if da == indigo.kDeviceAction.TurnOff:
                return "light_command", {"key": key, "state": False, "brightness": 0.0}
            if da == indigo.kDeviceAction.SetBrightness:
                level = self._action_level(action)
                if level is None:
                    self.logger.warning(f"{dev.name}: the brightness must be a number from 0 to 100")
                    return None
                level = max(0, min(100, level))
                return "light_command", {"key": key, "state": level > 0, "brightness": level / 100.0}
            if da in (indigo.kDeviceAction.BrightenBy, indigo.kDeviceAction.DimBy):
                delta = self._action_level(action)
                if delta is None:
                    self.logger.warning(f"{dev.name}: the step must be a number")
                    return None
                if da == indigo.kDeviceAction.DimBy:
                    delta = -delta
                new_level = max(0, min(100, (dev.brightness or 0) + delta))
                return "light_command", {"key": key, "state": new_level > 0,
                                         "brightness": new_level / 100.0}
            if da == indigo.kDeviceAction.SetColorLevels:
                colour = light_colour_kwargs(action.actionValue, dev.states)
                if not colour:
                    self.logger.warning(
                        f"{dev.name}: set colour carried no level this light can use"
                    )
                    return None
                kwargs = {"key": key, "state": True}
                kwargs.update(colour)
                # Keep the brightness it has, or the one it last had while on.
                level = dev.brightness or self._restore_level(dev)
                if level:
                    kwargs["brightness"] = max(int(level), 1) / 100.0
                return "light_command", kwargs
            self.logger.debug(f"Unhandled light action {da} on {dev.name}")
            return None

        if kind == "fan":
            try:
                max_speed = int((dev.pluginProps.get("speedLevels") or "0"))
            except (TypeError, ValueError):
                max_speed = 0
            if da == indigo.kDeviceAction.TurnOn:
                return "fan_command", {"key": key, "state": True}
            if da == indigo.kDeviceAction.TurnOff:
                return "fan_command", {"key": key, "state": False}
            if da == indigo.kDeviceAction.Toggle:
                return "fan_command", {"key": key, "state": not is_on}
            if da == indigo.kDeviceAction.SetBrightness:
                pct = self._action_level(action)
            elif da in (indigo.kDeviceAction.BrightenBy, indigo.kDeviceAction.DimBy):
                delta = self._action_level(action)
                if delta is not None and da == indigo.kDeviceAction.DimBy:
                    delta = -delta
                pct = None if delta is None else (dev.brightness or 0) + delta
            else:
                self.logger.debug(f"Unhandled fan action {da} on {dev.name}")
                return None
            if pct is None:
                self.logger.warning(f"{dev.name}: the speed must be a number from 0 to 100")
                return None
            pct = max(0, min(100, pct))
            kwargs = {"key": key, "state": pct > 0}
            if max_speed > 0 and pct > 0:
                kwargs["speed_level"] = max(1, min(max_speed, int(round(pct * max_speed / 100))))
            return "fan_command", kwargs

        if kind == "lock":
            from aioesphomeapi import LockCommand
            if da == indigo.kDeviceAction.TurnOn:
                cmd = LockCommand.LOCK
            elif da == indigo.kDeviceAction.TurnOff:
                cmd = LockCommand.UNLOCK
            elif da == indigo.kDeviceAction.Toggle:
                if is_on is None:
                    self.logger.warning(f"{dev.name}: the lock's state is not known, "
                                        "so Toggle cannot tell which way to go")
                    return None
                cmd = LockCommand.UNLOCK if is_on else LockCommand.LOCK
            else:
                self.logger.debug(f"Unhandled lock action {da} on {dev.name}")
                return None
            if as_bool(dev.pluginProps.get("requiresCode", False)):
                self.logger.warning(
                    f"{dev.name}: this lock needs a code, which Turn On and Turn Off cannot "
                    "carry. Use the action Lock or Unlock With a Code. Nothing was sent."
                )
                return None
            return "lock_command", {"key": key, "command": cmd}

        if kind == "cover":
            # Indigo's brightness 0-100 maps to position 0.0-1.0 (0=closed)
            if da == indigo.kDeviceAction.TurnOn:
                return "cover_command", {"key": key, "position": 1.0}     # fully open
            if da == indigo.kDeviceAction.TurnOff:
                return "cover_command", {"key": key, "position": 0.0}     # fully closed
            if da == indigo.kDeviceAction.Toggle:
                # Any open position counts as on, so Toggle closes it
                return "cover_command", {"key": key, "position": 0.0 if is_on else 1.0}
            if da == indigo.kDeviceAction.SetBrightness:
                pct = self._action_level(action)
            elif da in (indigo.kDeviceAction.BrightenBy, indigo.kDeviceAction.DimBy):
                delta = self._action_level(action)
                if delta is not None and da == indigo.kDeviceAction.DimBy:
                    delta = -delta
                pct = None if delta is None else (dev.brightness or 0) + delta
            else:
                self.logger.debug(f"Unhandled cover action {da} on {dev.name}")
                return None
            if pct is None:
                self.logger.warning(f"{dev.name}: the position must be a number from 0 to 100")
                return None
            return "cover_command", {"key": key, "position": max(0, min(100, pct)) / 100.0}

        if kind in ("valve", "media"):
            return self._added_kind_call(dev, action, kind, key, is_on)

        self.logger.debug(f"actionControlDevice: no handler for type {dev.deviceTypeId} on {dev.name}")
        return None

    def _added_kind_call(self, dev, action, kind, key, is_on):
        """Turn On / Off / Toggle (and brightness, for a valve) on a valve or
        media player entity device: (method, kwargs) or None."""
        da = action.deviceAction
        if da == indigo.kDeviceAction.TurnOn:
            op = "on"
        elif da == indigo.kDeviceAction.TurnOff:
            op = "off"
        elif da == indigo.kDeviceAction.Toggle:
            if is_on is None:
                self.logger.warning(f"{dev.name}: its state is not known, so Toggle "
                                    "cannot tell which way to go")
                return None
            op = "off" if is_on else "on"
        elif kind == "valve" and da == indigo.kDeviceAction.SetBrightness:
            op = ("level", self._action_level(action))
        elif kind == "valve" and da in (indigo.kDeviceAction.BrightenBy, indigo.kDeviceAction.DimBy):
            delta = self._action_level(action)
            if delta is None:
                op = ("level", None)
            else:
                if da == indigo.kDeviceAction.DimBy:
                    delta = -delta
                op = ("level", max(0, min(100, (dev.brightness or 0) + delta)))
        else:
            self.logger.debug(f"Unhandled {kind} action {da} on {dev.name}")
            return None
        call = entity_command(kind, key, op, dict(dev.pluginProps))
        if call is None:
            self.logger.warning(f"{dev.name}: that command does not apply to this {kind}")
        return call

    def _send_command(self, label, client, method, kwargs):
        """Run client.<method>(**kwargs) on the asyncio thread, logging a failure.
        A method that returns a coroutine (newer aioesphomeapi) is awaited.
        Sent once: nothing here ever sends it again."""
        loop = self.async_loop
        if loop is None or not loop.is_running():
            self.logger.warning(f"{label}: the plugin's connection thread is not running, "
                                "so the command was not sent")
            return

        def _do():
            try:
                result = getattr(client, method)(**kwargs)
                if asyncio.iscoroutine(result):
                    self._spawn_task(result, f"{method} for {label}")
            except Exception as exc:
                self.logger.warning(f"{label}: {method} was not sent ({exc})")
                self.logger.debug(f"{method} failed for {label}", exc_info=True)
        try:
            loop.call_soon_threadsafe(_do)
        except RuntimeError as exc:
            # The loop closed between the check and the call (plugin stopping).
            self.logger.warning(f"{label}: the command was not sent ({exc})")

    def _request_status(self, dev):
        """Status Request for a node device or an entity device.

        ESPHome has no "send me one entity's state" message: a node pushes
        every change while connected, and the plugin keeps the last one per
        entity. So a status request re-writes those, on the asyncio thread
        where every other state write for this node happens.
        """
        only_slot = None
        only_kind = None
        mac = self._node_mac(dev)
        if dev.deviceTypeId in ENTITY_DEVICE_TYPES:
            mac, key, only_kind, device_id = self._target(dev)
            only_slot = entity_slot(mac, key, device_id)
        if not self._node_is_live(mac):
            self.logger.warning(f"{dev.name}: not connected to {mac}")
            self._sync_connection_states(dev)
            return
        loop = self.async_loop
        if loop is None or not loop.is_running():
            self.logger.warning(f"{dev.name}: the plugin's connection thread is not running")
            return
        loop.call_soon_threadsafe(self._replay_cached_states, mac, dev.name, only_slot,
                                  False, only_kind)

    def _replay_cached_states(self, mac, name, only_slot=None, quiet=False, kind=None):
        """Re-apply the last state each entity sent (or only the entity in
        only_slot, from entity_slot(), of platform kind). Runs on the asyncio
        thread. Writes states only; it never sends a command. quiet: no log
        line (used when a device is made or re-enabled)."""
        states = (self.connections.get(mac) or {}).get("states") or {}
        if only_slot is not None:
            if isinstance(only_slot, tuple):
                key = only_slot[1]
                device_id = only_slot[2] if len(only_slot) > 2 else 0
            else:
                key, device_id = only_slot, 0
            state = self._cached_state(mac, key, device_id, kind)
            cached = [state] if state is not None else []
        else:
            cached = list(states.values())
        if not cached:
            if not quiet:
                self.logger.info(f"{name}: connected, but the device has sent no readings yet")
            return
        for state in cached:
            self._on_entity_state(mac, state, replay=True)
        if not quiet:
            self.logger.info(f"{name}: status refreshed from the latest readings the device sent")

    def actionControlSensor(self, action, dev):
        """Sensor-class devices (esphomeSensor) get their own action callback.

        Declaring type="sensor" obliges the plugin to implement this — without
        it Indigo logs 'plugin does not define method actionControlSensor' and
        drops the action. A Status Request re-writes the latest readings the
        node sent, as it does for every other device.
        """
        sa = getattr(action, "sensorAction", None)
        if sa == indigo.kSensorAction.RequestStatus:
            self._request_status(dev)
            return
        self.logger.debug(f"Unhandled sensor action {sa} on {dev.name}")

    # --------------------------------------------------------
    # Custom actions (Actions.xml)
    # --------------------------------------------------------

    # --- Which entity an action means ---

    @staticmethod
    def _entity_matches(info, key, device_id, kind):
        try:
            return (int(info.get("key", -1)) == key
                    and int(info.get("deviceId", 0) or 0) == device_id
                    and (not kind or info.get("kind") == kind))
        except (TypeError, ValueError, AttributeError):
            return False

    def _resolve_entity(self, dev, props, kinds=None, state_id=None):
        """(node, mac, state_id, info) for the entity an action names, or
        (None, mac, None, None) after logging why.

        From 0.12.0 a saved action also holds the entity's key, kind and
        sub-device (entityKey, entityKind, entityDeviceId, written when the
        dialog is saved). The state ID is re-allocated by entity order at every
        connect, so after a firmware change it can name a different entity: the
        key decides, the action follows its entity to a new state ID, and when
        the entity has gone nothing is sent. An action saved before 0.12.0 has
        no key and goes by the state ID, as it always did.
        """
        node, mac = self._node_for(dev)
        if node is None:
            self.logger.warning(f"{dev.name}: its node device was not found")
            return None, mac, None, None
        em = self._entity_map(node)
        sid = (state_id if state_id is not None else (props.get("entityStateId") or "")).strip()
        saved = str(props.get("entityKey", "") or "").strip()
        info = em.get(sid)
        if saved:
            try:
                key = int(saved)
                device_id = int(props.get("entityDeviceId", 0) or 0)
            except (TypeError, ValueError):
                key, device_id = None, 0
            kind = str(props.get("entityKind", "") or "")
            if key is not None and not (info and self._entity_matches(info, key, device_id, kind)):
                moved = [(s, i) for s, i in em.items() if self._entity_matches(i, key, device_id, kind)]
                if not moved:
                    self.logger.warning(
                        f"{dev.name}: the entity this action was set up for "
                        f"('{props.get('entityName') or sid}') is no longer on the node. "
                        "Open the action and choose again. Nothing was sent."
                    )
                    return None, mac, None, None
                sid, info = moved[0]
        if not info:
            self.logger.warning(f"{dev.name}: no entity chosen, or it is no longer on the node")
            return None, mac, None, None
        if kinds is not None and info.get("kind") not in kinds:
            self.logger.warning(f"{dev.name}: '{info.get('name', sid)}' is not the right kind "
                                "of entity for this action")
            return None, mac, None, None
        return node, mac, sid, info

    @staticmethod
    def _info_key(info):
        try:
            return int(info.get("key", 0)), int(info.get("deviceId", 0) or 0)
        except (TypeError, ValueError):
            return 0, 0

    def _send_entity(self, dev, mac, info, method, kwargs):
        """Send one command to an entity named in the node's map, with its
        sub-device id where it has one."""
        key, device_id = self._info_key(info)
        if not key:
            self.logger.warning(f"{dev.name}: no entity key found, so there is nothing to control")
            return
        client = self._live_client(dev, mac)
        if client is None:
            return
        kwargs = dict(kwargs, key=key)
        if device_id:
            kwargs["device_id"] = device_id
        self._send_command(f"{dev.name} ({info.get('name', '')})", client, method, kwargs)

    # --- Action ConfigUI list callbacks (entity dropdowns) ---

    def _list_entities_of_kind(self, dev_id, kind):
        """Return [(state_id, display_name), ...] for the node's entities of
        the given kind (the node of an entity device too)."""
        return self._list_entities_of_kinds(dev_id, {kind})

    def getNumberEntities(self, filter, valuesDict, typeId, targetId):
        return self._list_entities_of_kind(targetId, "number")

    def getSelectEntities(self, filter, valuesDict, typeId, targetId):
        return self._list_entities_of_kind(targetId, "select")

    def getButtonEntities(self, filter, valuesDict, typeId, targetId):
        return self._list_entities_of_kind(targetId, "button")

    # --- Custom action callbacks ---

    @staticmethod
    def _number_problem(value, info):
        """Why value cannot go to this number entity, or ''."""
        if value is None:
            return "must be a number"
        try:
            lo = float(info.get("min", 0) or 0)
            hi = float(info.get("max", 0) or 0)
        except (TypeError, ValueError):
            lo = hi = 0.0
        if hi > lo and not lo <= value <= hi:
            return f"must be from {lo:g} to {hi:g}"
        return ""

    def actionSetNumberValue(self, action, dev):
        """Set a Number entity on the node. entityStateId picks which one; the
        value must be a finite number within the entity's range."""
        node, mac, sid, info = self._resolve_entity(dev, action.props, {"number"})
        if info is None:
            return
        value = finite_float(self._substitute(str(action.props.get("value", "") or "")))
        problem = self._number_problem(value, info)
        if problem:
            self.logger.warning(f"{dev.name}: the value for '{info.get('name', sid)}' {problem}. "
                                "Nothing was sent.")
            return
        self._send_entity(dev, mac, info, "number_command", {"state": value})

    def actionSetSelectOption(self, action, dev):
        """Set a Select entity on the node. entityStateId picks which Select;
        option must be one of the entity's declared options."""
        node, mac, sid, info = self._resolve_entity(dev, action.props, {"select"})
        if info is None:
            return
        opt = self._substitute(action.props.get("option") or "").strip()
        if not opt:
            self.logger.warning(f"{dev.name}: select option not specified")
            return
        valid = info.get("options") or []
        if valid and opt not in valid:
            self.logger.warning(
                f"{dev.name}: '{opt}' not in available options ({', '.join(valid)})"
            )
            return
        self._send_entity(dev, mac, info, "select_command", {"state": opt})

    def _lock_target(self, dev):
        mac, key, kind, device_id = self._target(dev)
        if kind != "lock" or not key:
            self.logger.warning(f"{dev.name}: this action is for ESPHome locks")
            return None
        return mac, key, device_id

    def actionLockOpen(self, action, dev):
        """OPEN command (latch-release) for a lock that supports it, on a lock
        node device or a lock entity device."""
        target = self._lock_target(dev)
        if target is None:
            return
        if not as_bool(dev.pluginProps.get("supportsOpen", False)):
            self.logger.warning(f"{dev.name}: this lock does not offer Open (its YAML has no "
                                "supports_open). Nothing was sent.")
            return
        if as_bool(dev.pluginProps.get("requiresCode", False)):
            self.logger.warning(f"{dev.name}: this lock needs a code. Use the action Lock or "
                                "Unlock With a Code. Nothing was sent.")
            return
        self._send_lock(dev, target, "OPEN", None)

    def actionLockWithCode(self, action, dev):
        """Lock, unlock or open a lock, sending the code its YAML asks for."""
        target = self._lock_target(dev)
        if target is None:
            return
        name = (action.props.get("command") or "").strip().upper()
        if name not in ("LOCK", "UNLOCK", "OPEN"):
            self.logger.warning(f"{dev.name}: '{name.lower()}' is not a lock command")
            return
        if name == "OPEN" and not as_bool(dev.pluginProps.get("supportsOpen", False)):
            self.logger.warning(f"{dev.name}: this lock does not offer Open. Nothing was sent.")
            return
        code = self._substitute(action.props.get("code", "") or "").strip()
        if not code and as_bool(dev.pluginProps.get("requiresCode", False)):
            self.logger.warning(f"{dev.name}: this lock needs a code and the action has none. "
                                "Nothing was sent.")
            return
        self._send_lock(dev, target, name, code or None)

    def _send_lock(self, dev, target, command_name, code):
        from aioesphomeapi import LockCommand
        mac, key, device_id = target
        client = self._live_client(dev, mac)
        if client is None:
            return
        kwargs = {"key": key, "command": LockCommand[command_name]}
        if code is not None:
            kwargs["code"] = code
        if device_id:
            kwargs["device_id"] = device_id
        self._send_command(dev.name, client, "lock_command", kwargs)

    def actionPressButton(self, action, dev):
        """Press a Button entity on the node. entityStateId picks which button."""
        node, mac, sid, info = self._resolve_entity(dev, action.props, {"button"})
        if info is None:
            return
        self._send_entity(dev, mac, info, "button_command", {})

    # --------------------------------------------------------
    # v0.11.0: actions on every entity, node actions, siren, alarm, media
    # --------------------------------------------------------

    def _node_for(self, dev):
        """(node device, mac) for a node device or an entity device. The node
        device may be None for an entity device whose node device is gone."""
        if dev.deviceTypeId in ENTITY_DEVICE_TYPES:
            mac = normalise_mac(dev.pluginProps.get("nodeMac", ""))
            return self._find_node_device(mac), mac
        return dev, self._node_mac(dev)

    def _entity_map(self, dev):
        try:
            return json.loads(dev.pluginProps.get("entityKeyMap", "") or "{}")
        except Exception:
            return {}

    def _list_entities_of_kinds(self, dev_id, kinds, include_primary=False):
        """[(state_id, name)] of the node's entities of these kinds, for an
        action dialog menu. Works from an entity device too (lists its node's)."""
        try:
            dev = indigo.devices[int(dev_id)] if dev_id else None
        except Exception:
            return []
        if dev is None:
            return []
        node, _ = self._node_for(dev)
        if node is None:
            return []
        items = []
        for sid, info in self._entity_map(node).items():
            if info.get("kind") not in kinds:
                continue
            if sid == "primary" and not include_primary:
                continue
            label = info.get("name") or sid
            if sid == "primary":
                label = f"{label} (this device)"
            items.append((sid, label))
        items.sort(key=lambda x: x[1].lower())
        return items

    def getControllableEntities(self, filter, valuesDict, typeId, targetId):
        return self._list_entities_of_kinds(targetId, CONTROLLABLE_KINDS, include_primary=True)

    def getTextEntities(self, filter, valuesDict, typeId, targetId):
        return self._list_entities_of_kinds(targetId, {"textinput"})

    def getDateTimeEntities(self, filter, valuesDict, typeId, targetId):
        return self._list_entities_of_kinds(targetId, {"date", "time", "datetime"})

    def getUpdateEntities(self, filter, valuesDict, typeId, targetId):
        return self._list_entities_of_kinds(targetId, {"update"})

    def getNodeActions(self, filter, valuesDict, typeId, targetId):
        """The node's API actions, from the copy kept on the node device."""
        try:
            dev = indigo.devices[int(targetId)] if targetId else None
        except Exception:
            return []
        node = self._node_for(dev)[0] if dev is not None else None
        return [(a["name"], self._node_action_label(a)) for a in self._node_action_specs(node)]

    @staticmethod
    def _node_action_specs(node):
        if node is None:
            return []
        try:
            specs = json.loads(node.pluginProps.get("nodeActions", "") or "[]")
        except Exception:
            return []
        return [a for a in specs if isinstance(a, dict) and a.get("name")]

    @staticmethod
    def _node_action_label(spec):
        args = spec.get("args") or []
        if not args:
            return f"{spec['name']} (no arguments)"
        return f"{spec['name']} ({', '.join(a.get('name', '') + ' ' + a.get('type', '') for a in args)})"

    def nodeActionChosen(self, valuesDict, typeId, devId):
        """Dialog callback: show which arguments the chosen node action takes."""
        try:
            dev = indigo.devices[int(devId)]
        except Exception:
            return valuesDict
        node = self._node_for(dev)[0]
        name = valuesDict.get("nodeAction", "")
        for spec in self._node_action_specs(node):
            if spec["name"] != name:
                continue
            args = spec.get("args") or []
            if args:
                valuesDict["argsHelp"] = "; ".join(
                    f"{a.get('name', '')}=<{a.get('type', '')}>" for a in args)
            else:
                valuesDict["argsHelp"] = "No arguments"
            break
        return valuesDict

    def _substitute(self, text):
        """Indigo's %%v:ID%% / %%d:ID:state%% substitution, where the host offers it."""
        sub = getattr(self, "substitute", None)
        if not callable(sub) or "%%" not in (text or ""):
            return text or ""
        try:
            return sub(text)
        except Exception as exc:
            self.logger.warning(f"Could not substitute '{text}': {exc}")
            return text

    def _live_client(self, dev, mac):
        conn = self.connections.get(mac) or {}
        client = conn.get("client")
        if client is None or not self._node_is_live(mac):
            self.logger.warning(f"{dev.name}: not connected to {mac}, so the command was not sent")
            return None
        return client

    def actionRunNodeAction(self, action, dev):
        """Run one of the node's own API actions (an ESPHome `api: actions:`
        entry), with its arguments typed as the node declared them."""
        node, mac = self._node_for(dev)
        name = (action.props.get("nodeAction") or "").strip()
        if not name:
            self.logger.warning(f"{dev.name}: no node action chosen in the action's settings")
            return
        client = self._live_client(dev, mac)
        if client is None:
            return
        svc = ((self.connections.get(mac) or {}).get("services") or {}).get(name)
        if svc is None:
            self.logger.warning(f"{dev.name}: the node no longer offers an action called '{name}'")
            return
        specs = [{"name": getattr(a, "name", ""), "type": node_action_arg_type(getattr(a, "type", None))}
                 for a in (getattr(svc, "args", []) or [])]
        text = self._substitute(action.props.get("arguments", "") or "")
        values, errors = parse_node_action_args(text, specs)
        if errors:
            self.logger.warning(f"{dev.name}: node action '{name}' not run. {' '.join(errors)}")
            return
        loop = self.async_loop
        if loop is None or not loop.is_running():
            self.logger.warning(f"{dev.name}: the plugin's connection thread is not running, "
                                f"so node action '{name}' was not sent")
            return

        def _do():
            try:
                result = client.execute_service(svc, values)
                if asyncio.iscoroutine(result):
                    self._spawn_task(result, f"node action {name} on {dev.name}")
            except Exception:
                self.logger.exception(f"Node action '{name}' failed on {dev.name}")
                return
            # Sent, not proven run: the node does not answer an action call.
            self.logger.info(f"{dev.name}: sent node action '{name}'")

        loop.call_soon_threadsafe(_do)

    def actionControlEntity(self, action, dev):
        """Turn on, off or toggle, stop, or set the level of any controllable
        entity on the node, including config entities that have no device."""
        node, mac, sid, info = self._resolve_entity(dev, action.props)
        if info is None:
            return
        kind = info.get("kind", "")
        key, device_id = self._info_key(info)
        op = (action.props.get("operation") or "on").strip()
        if op == "toggle":
            current = node.onState if sid == "primary" else node.states.get(sid)
            is_on = self._is_on_now(mac, key, kind, device_id,
                                    fallback=entity_value_is_on(kind, current))
            if is_on is None:
                self.logger.warning(f"{dev.name}: the state of '{info.get('name', sid)}' is not "
                                    "known, so Toggle cannot tell which way to go")
                return
            op = "off" if is_on else "on"
        elif op == "level":
            level = finite_float(self._substitute(str(action.props.get("level", ""))))
            if level is None:
                self.logger.warning(f"{dev.name}: the level must be a number from 0 to 100")
                return
            op = ("level", level)
        props = {k: info[k] for k in ("supportsStop", "supportsPosition", "supportsPause",
                                      "speedLevels") if k in info}
        if sid == "primary":
            props.update({k: node.pluginProps.get(k) for k in
                          ("supportsStop", "supportsPosition", "supportsPause", "speedLevels")
                          if node.pluginProps.get(k) is not None})
        if kind == "lock" and sid == "primary" and as_bool(node.pluginProps.get("requiresCode", False)):
            self.logger.warning(f"{dev.name}: this lock needs a code. Use the action Lock or "
                                "Unlock With a Code. Nothing was sent.")
            return
        call = entity_command(kind, key, op, props, device_id=device_id)
        if call is None:
            self.logger.warning(f"{dev.name}: '{info.get('name', sid)}' cannot do that")
            return
        if kind == "light" and op == "on" and sid == "primary":
            # The node's own light: back to the level it last had while on.
            level = self._restore_level(node)
            if level is not None:
                call[1]["brightness"] = level / 100.0
        client = self._live_client(dev, mac)
        if client is None:
            return
        self._send_command(f"{dev.name} ({info.get('name', sid)})", client, *call)

    def actionStop(self, action, dev):
        """Stop a cover or valve where it is."""
        mac, key, kind, device_id = self._target(dev)
        if kind not in ("cover", "valve") or not key:
            self.logger.warning(f"{dev.name}: Stop is for covers and valves")
            return
        call = entity_command(kind, key, "stop", dict(dev.pluginProps), device_id=device_id)
        if call is None:
            self.logger.warning(f"{dev.name}: this {kind} cannot stop part-way")
            return
        client = self._live_client(dev, mac)
        if client is not None:
            self._send_command(dev.name, client, *call)

    def _entity_by_state_id(self, dev, props, kinds):
        node, mac, sid, info = self._resolve_entity(dev, props, kinds)
        return info, mac

    def actionSetTextValue(self, action, dev):
        info, mac = self._entity_by_state_id(dev, action.props, {"textinput"})
        if info is None:
            return
        text = self._substitute(action.props.get("value", "") or "")
        lo, hi = int(info.get("min", 0) or 0), int(info.get("max", 255) or 255)
        if not lo <= len(text) <= hi:
            self.logger.warning(f"{dev.name}: '{info.get('name')}' takes {lo} to {hi} characters, "
                                f"and the text has {len(text)}")
            return
        self._send_entity(dev, mac, info, "text_command", {"state": text})

    def actionSetDateTimeValue(self, action, dev):
        info, mac = self._entity_by_state_id(dev, action.props, {"date", "time", "datetime"})
        if info is None:
            return
        try:
            kwargs = parse_entity_date_time(info["kind"],
                                            self._substitute(action.props.get("value", "") or ""))
        except ValueError as exc:
            self.logger.warning(f"{dev.name}: {exc}")
            return
        self._send_entity(dev, mac, info, f"{info['kind']}_command", kwargs)

    def actionUpdateEntity(self, action, dev):
        """Install the update an update entity offers, or ask it to check.
        Only the two menu values are accepted: anything else sends nothing,
        because an install reboots the node."""
        info, mac = self._entity_by_state_id(dev, action.props, {"update"})
        if info is None:
            return
        from aioesphomeapi import UpdateCommand
        choice = str(action.props.get("command", "") or "").strip().lower()
        if choice not in ("install", "check"):
            self.logger.warning(f"{dev.name}: '{choice}' is not an update command (install or "
                                "check). Nothing was sent.")
            return
        cmd = UpdateCommand.CHECK if choice == "check" else UpdateCommand.INSTALL
        self._send_entity(dev, mac, info, "update_command", {"command": cmd})

    def _siren_kwargs(self, props):
        """(kwargs, problem) for the Sound Siren action's optional fields."""
        kwargs = {}
        tone = self._substitute(props.get("tone") or "").strip()
        if tone:
            kwargs["tone"] = tone
        for field, kw, scale in (("volume", "volume", 100.0), ("duration", "duration", None)):
            raw = self._substitute(str(props.get(field, "") or "")).strip()
            if not raw:
                continue
            value = finite_float(raw)
            if value is None:
                return None, f"the siren's {field} must be a number"
            kwargs[kw] = max(0.0, min(1.0, value / scale)) if scale else int(max(0, value))
        return kwargs, ""

    def actionSoundSiren(self, action, dev):
        mac, key, kind, device_id = self._target(dev)
        if kind != "siren" or not key:
            return
        extra, problem = self._siren_kwargs(action.props)
        if problem:
            self.logger.warning(f"{dev.name}: {problem}")
            return
        kwargs = {"key": key, "state": True}
        kwargs.update(extra)
        if device_id:
            kwargs["device_id"] = device_id
        client = self._live_client(dev, mac)
        if client is not None:
            self._send_command(dev.name, client, "siren_command", kwargs)

    _ALARM_COMMANDS = ("DISARM", "ARM_AWAY", "ARM_HOME", "ARM_NIGHT", "ARM_VACATION",
                       "ARM_CUSTOM_BYPASS", "TRIGGER")

    def actionAlarmCommand(self, action, dev):
        mac, key, kind, device_id = self._target(dev)
        if kind != "alarm" or not key:
            return
        from aioesphomeapi import AlarmControlPanelCommand
        name = (action.props.get("command") or "").strip().upper()
        if name not in self._ALARM_COMMANDS:
            self.logger.warning(f"{dev.name}: '{name.lower()}' is not an alarm panel command")
            return
        code = self._substitute(action.props.get("code", "") or "").strip()
        kwargs = {"key": key, "command": AlarmControlPanelCommand[name], "code": code or None}
        if device_id:
            kwargs["device_id"] = device_id
        client = self._live_client(dev, mac)
        if client is not None:
            self._send_command(dev.name, client, "alarm_control_panel_command", kwargs)

    _MEDIA_COMMANDS = ("PLAY", "PAUSE", "STOP", "MUTE", "UNMUTE", "TOGGLE",
                       "VOLUME_UP", "VOLUME_DOWN")

    def actionMediaPlayerCommand(self, action, dev):
        mac, key, kind, device_id = self._target(dev)
        if kind != "media" or not key:
            return
        from aioesphomeapi import MediaPlayerCommand
        name = (action.props.get("command") or "").strip().upper()
        kwargs = {"key": key}
        if name == "SET_VOLUME":
            volume = finite_float(self._substitute(str(action.props.get("volume", ""))))
            if volume is None:
                self.logger.warning(f"{dev.name}: the volume must be a number from 0 to 100")
                return
            kwargs["volume"] = max(0.0, min(1.0, volume / 100.0))
        elif name == "PLAY_URL":
            url = self._substitute(action.props.get("mediaUrl", "") or "").strip()
            if not url:
                self.logger.warning(f"{dev.name}: no address given to play")
                return
            kwargs["media_url"] = url
            if as_bool(action.props.get("announcement", False)):
                kwargs["announcement"] = True
        elif name in self._MEDIA_COMMANDS:
            kwargs["command"] = MediaPlayerCommand[name]
        else:
            self.logger.warning(f"{dev.name}: '{name.lower()}' is not a media player command")
            return
        if device_id:
            kwargs["device_id"] = device_id
        client = self._live_client(dev, mac)
        if client is not None:
            self._send_command(dev.name, client, "media_player_command", kwargs)

    # Actions whose dialog picks an entity on the node by its state ID.
    _ENTITY_PICKING_ACTIONS = {
        "controlEntity":    None,
        "setTextValue":     {"textinput"},
        "setDateTimeValue": {"date", "time", "datetime"},
        "updateEntity":     {"update"},
        "setNumberValue":   {"number"},
        "setSelectOption":  {"select"},
        "pressButton":      {"button"},
    }

    @staticmethod
    def _bad_number(raw, lo=None, hi=None):
        """True when raw (no substitution in it) is not a finite number in range."""
        value = finite_float(raw)
        if value is None:
            return True
        return (lo is not None and value < lo) or (hi is not None and value > hi)

    def validateActionConfigUi(self, valuesDict, typeId, devId):
        """Check every action's fields when the dialog is saved. A value that
        still holds an Indigo %%...%% substitution is only checked at run time.

        An action that picks an entity also saves that entity's key, kind and
        sub-device beside the state ID, so it keeps reaching the same entity
        after a firmware change re-allocates the state IDs."""
        errors = indigo.Dict()
        try:
            dev = indigo.devices[int(devId)]
        except Exception:
            dev = None
        node = self._node_for(dev)[0] if dev is not None else None
        em = self._entity_map(node) if node is not None else {}

        if typeId in self._ENTITY_PICKING_ACTIONS:
            sid = valuesDict.get("entityStateId", "") or ""
            info = em.get(sid)
            kinds = self._ENTITY_PICKING_ACTIONS[typeId]
            if not sid:
                errors["entityStateId"] = "Choose an entity."
            elif node is not None and info is None:
                errors["entityStateId"] = "That entity is no longer on the node. Choose again."
            elif info is not None and kinds is not None and info.get("kind") not in kinds:
                errors["entityStateId"] = "Choose an entity of the right kind."
            if info is not None:
                key, device_id = self._info_key(info)
                valuesDict["entityKey"] = str(key)
                valuesDict["entityKind"] = str(info.get("kind", ""))
                valuesDict["entityDeviceId"] = str(device_id)
                valuesDict["entityName"] = str(info.get("name", ""))

        if typeId == "runNodeAction":
            name = valuesDict.get("nodeAction", "")
            spec = next((a for a in self._node_action_specs(node) if a["name"] == name), None)
            if not name:
                errors["nodeAction"] = "Choose one of the node's actions."
            elif spec is not None:
                text = valuesDict.get("arguments", "") or ""
                _, problems = parse_node_action_args(text, spec.get("args") or [],
                                                     check_types="%%" not in text)
                if problems:
                    errors["arguments"] = " ".join(problems)
        elif typeId == "controlEntity":
            if valuesDict.get("operation") == "level":
                raw = str(valuesDict.get("level", "")).strip()
                if "%%" not in raw and self._bad_number(raw, 0, 100):
                    errors["level"] = "Enter a level from 0 to 100."
        elif typeId == "setDateTimeValue":
            info = em.get(valuesDict.get("entityStateId", "") or "")
            value = valuesDict.get("value", "") or ""
            if info and "%%" not in value:
                try:
                    parse_entity_date_time(info.get("kind", ""), value)
                except ValueError as exc:
                    errors["value"] = str(exc)
        elif typeId == "setTextValue":
            info = em.get(valuesDict.get("entityStateId", "") or "")
            text = valuesDict.get("value", "") or ""
            if info and "%%" not in text:
                lo, hi = int(info.get("min", 0) or 0), int(info.get("max", 255) or 255)
                if not lo <= len(text) <= hi:
                    errors["value"] = f"Give {lo} to {hi} characters."
        elif typeId == "setNumberValue":
            info = em.get(valuesDict.get("entityStateId", "") or "")
            raw = str(valuesDict.get("value", "")).strip()
            if "%%" not in raw:
                problem = self._number_problem(finite_float(raw), info or {})
                if problem:
                    errors["value"] = f"The value {problem}."
        elif typeId == "setSelectOption":
            info = em.get(valuesDict.get("entityStateId", "") or "")
            opt = str(valuesDict.get("option", "")).strip()
            valid = (info or {}).get("options") or []
            if not opt:
                errors["option"] = "Give one of the entity's options."
            elif "%%" not in opt and valid and opt not in valid:
                errors["option"] = f"Must be one of: {', '.join(valid)}."
        elif typeId == "updateEntity":
            if valuesDict.get("command") not in ("install", "check"):
                errors["command"] = "Choose Install or Check."
        elif typeId == "soundSiren":
            for field, hi in (("volume", 100), ("duration", None)):
                raw = str(valuesDict.get(field, "") or "").strip()
                if raw and "%%" not in raw and self._bad_number(raw, 0, hi):
                    errors[field] = ("Enter a volume from 0 to 100, or leave it blank."
                                     if field == "volume" else
                                     "Enter a number of seconds, or leave it blank.")
        elif typeId == "alarmCommand":
            if str(valuesDict.get("command", "")).strip().upper() not in self._ALARM_COMMANDS:
                errors["command"] = "Choose a command."
        elif typeId == "mediaPlayerCommand":
            cmd = str(valuesDict.get("command", "")).strip().upper()
            if cmd == "SET_VOLUME":
                raw = str(valuesDict.get("volume", "")).strip()
                if "%%" not in raw and self._bad_number(raw, 0, 100):
                    errors["volume"] = "Enter a volume from 0 to 100."
            elif cmd == "PLAY_URL":
                if not str(valuesDict.get("mediaUrl", "")).strip():
                    errors["mediaUrl"] = "Give the address to play."
            elif cmd not in self._MEDIA_COMMANDS:
                errors["command"] = "Choose a command."
        elif typeId == "lockWithCode":
            if str(valuesDict.get("command", "")).strip().lower() not in ("lock", "unlock", "open"):
                errors["command"] = "Choose Lock, Unlock or Open."
            elif (str(valuesDict.get("command", "")).strip().lower() == "open"
                  and dev is not None and not as_bool(dev.pluginProps.get("supportsOpen", False))):
                errors["command"] = "This lock does not offer Open."
        # lockOpen and stopMotion have no fields to check.
        if errors:
            return (False, valuesDict, errors)
        return (True, valuesDict)

    # --------------------------------------------------------
    # v0.11.0: node log forwarding
    # --------------------------------------------------------

    def _apply_log_subscription(self, mac):
        """Start, change or stop forwarding the node's log, to match its
        device's settings. Asyncio thread only; a no-op while not connected."""
        conn = self.connections.get(mac)
        if not conn or conn.get("client") is None or conn.get("info") is None:
            return
        client = conn["client"]
        node = self._find_node_device(mac)
        want = node is not None and as_bool(node.pluginProps.get("forwardLogs", False))
        level = node_log_level(node.pluginProps.get("nodeLogLevel")) if want else None
        if conn.get("log_level") == level:
            return
        had = conn.get("log_level") is not None
        self._drop_log_subscription(mac)
        try:
            from aioesphomeapi import LogLevel
        except ImportError:
            LogLevel = None
        try:
            if want:
                name = node.name

                def _on_log(msg):
                    self._on_node_log(name, msg)
                conn["log_unsub"] = client.subscribe_logs(
                    _on_log, log_level=LogLevel(level) if LogLevel else level)
                conn["log_level"] = level
                self.logger.info(f"{name}: forwarding the node's own log to this event log")
            elif had:
                # Unsubscribing only stops the callbacks; asking for level NONE
                # stops the node sending (aioesphomeapi's own advice).
                stop = client.subscribe_logs(
                    lambda _m: None, log_level=LogLevel(0) if LogLevel else 0)
                if callable(stop):
                    stop()
        except Exception as exc:
            self.logger.warning(f"{mac}: could not change the node's log forwarding: {exc}")

    def _drop_log_subscription(self, mac):
        conn = self.connections.get(mac) or {}
        unsub = conn.pop("log_unsub", None)
        conn["log_level"] = None
        if callable(unsub):
            try:
                unsub()
            except Exception:
                pass

    # Forwarded node log lines: a burst of this many, then this many a second.
    NODE_LOG_BURST      = 30
    NODE_LOG_PER_SECOND = 1.0

    def _on_node_log(self, name, msg):
        """One line of the node's own log into Indigo's, marked as the node's
        and limited per node, so a chatty node cannot flood the event log.
        A callback from aioesphomeapi: nothing may escape it."""
        try:
            line = node_log_line(getattr(msg, "message", ""))
            if not line:
                return
            now = time.monotonic()
            bucket = self._node_log_buckets.setdefault(
                name, {"tokens": float(self.NODE_LOG_BURST), "at": now, "dropped": 0})
            bucket["tokens"] = min(float(self.NODE_LOG_BURST),
                                   bucket["tokens"] + (now - bucket["at"]) * self.NODE_LOG_PER_SECOND)
            bucket["at"] = now
            if bucket["tokens"] < 1.0:
                bucket["dropped"] += 1
                return
            bucket["tokens"] -= 1.0
            if bucket["dropped"]:
                dropped, bucket["dropped"] = bucket["dropped"], 0
                self.logger.info(f"{name} [node log]: {dropped} further "
                                 f"line{'s' if dropped != 1 else ''} from the node were not shown")
            self.logger.log(indigo_level_for_node_log(getattr(msg, "level", 0)),
                            f"{name} [node log]: {line}")
        except Exception:
            self.logger.exception(f"{name}: could not forward a line of the node's log")

    # --------------------------------------------------------
    # v0.11.0: events and calls from the node -> triggers
    # --------------------------------------------------------

    def _subscribe_node_calls(self, mac, client):
        """Listen for the node's homeassistant.event / homeassistant.action calls."""
        sub = getattr(client, "subscribe_service_calls", None)
        if sub is None:
            return
        try:
            sub(lambda call: self._on_node_call(mac, call))
        except Exception as exc:
            self.logger.debug(f"{mac}: could not listen for the node's calls: {exc}")

    # The most of a node call's data kept in the lastNodeCallData state.
    NODE_CALL_DATA_MAX_CHARS = 2000

    @classmethod
    def _node_call_data_text(cls, call):
        """lastNodeCallData: the call's data, data_template and variables kept
        apart (so a key in one cannot hide the same key in another), empty ones
        left out, and capped in size."""
        out = {}
        for field in ("data", "data_template", "variables"):
            try:
                values = {str(k): str(v) for k, v in dict(getattr(call, field, {}) or {}).items()}
            except (TypeError, ValueError):
                continue
            if values:
                out[field] = values
        text = json.dumps(out, sort_keys=True)
        if len(text) > cls.NODE_CALL_DATA_MAX_CHARS:
            text = json.dumps({
                "note": f"too long to keep ({len(text)} characters)",
                "keys": {f: sorted(v)[:50] for f, v in out.items()},
            }, sort_keys=True)[:cls.NODE_CALL_DATA_MAX_CHARS]
        return text

    def _on_node_call(self, mac, call):
        """A node asked the controller to do something, or reported an event.
        Recorded on the node device, then the matching triggers fire.
        A callback from aioesphomeapi, whose own logger has no handler in a
        plugin host, so every failure is logged here."""
        try:
            service = str(getattr(call, "service", "") or "")
            if not service:
                return
            kind = "event" if getattr(call, "is_event", False) else "action"
            data_text = self._node_call_data_text(call)
            node = self._find_node_device(mac)
            if node is None:
                return
            try:
                node.updateStatesOnServer([
                    {"key": "lastNodeCall",     "value": f"{kind} {service}"},
                    {"key": "lastNodeCallData", "value": data_text},
                ])
            except Exception as exc:
                self.logger.debug(f"{node.name}: could not record the node's call: {exc}")
            self.logger.debug(f"{node.name}: node sent {kind} '{service}' {data_text}")
            for trigger in list(self.event_triggers.values()):
                if trigger.pluginTypeId != "nodeCallReceived":
                    continue
                props = trigger.pluginProps
                if not self._trigger_node_matches(props, node):
                    continue
                want_kind = (props.get("callKind") or "any").strip().lower()
                if want_kind not in ("", "any") and want_kind != kind:
                    continue
                want_name = (props.get("callName") or "").strip().lower()
                if want_name and want_name != service.lower():
                    continue
                self._execute_trigger(trigger)
        except Exception:
            self.logger.exception(f"{mac}: could not handle a call from the node")

    @staticmethod
    def _trigger_node_matches(props, node):
        """Does a trigger's Node choice take in this node device?

        From 0.12.0 the dialog also saves the node's MAC (nodeMac), which
        survives the device being made again when the node's main control
        changes; the device id is the fallback for triggers saved earlier."""
        want = str(props.get("nodeDeviceId", "") or "").strip()
        if want in ("", "any"):
            return True
        saved_mac = normalise_mac(str(props.get("nodeMac", "") or ""))
        if len(saved_mac) == 12:
            return saved_mac == normalise_mac(getattr(node, "address", "") or "")
        try:
            return int(want) == node.id
        except (TypeError, ValueError):
            return False

    def _fire_node_event(self, node, state_id, event_type):
        """An event entity on the node fired: run the matching triggers.

        A trigger saved from 0.12.0 holds the event entity's key, and is
        matched by it, so a firmware change that moves the state ID does not
        lose it. Nothing here may escape into aioesphomeapi's callback."""
        try:
            self.logger.debug(f"{node.name}: event '{event_type}' from '{state_id}'")
            info = self._entity_map(node).get(state_id) or {}
            key, device_id = self._info_key(info)
            for trigger in list(self.event_triggers.values()):
                if trigger.pluginTypeId != "nodeEventReceived":
                    continue
                props = trigger.pluginProps
                if not self._trigger_node_matches(props, node):
                    continue
                want_sid = str(props.get("entityStateId", "") or "").strip()
                if want_sid not in ("", "any"):
                    saved = str(props.get("entityKey", "") or "").strip()
                    if saved:
                        try:
                            same = (int(saved) == key and
                                    int(props.get("entityDeviceId", 0) or 0) == device_id)
                        except (TypeError, ValueError):
                            same = False
                        if not same:
                            continue
                    elif want_sid != state_id:
                        continue
                want_type = (props.get("eventType") or "").strip().lower()
                if want_type and want_type != event_type.lower():
                    continue
                self._execute_trigger(trigger)
        except Exception:
            self.logger.exception(f"{getattr(node, 'name', '?')}: could not run the event triggers")

    def getNodeDevicesForTrigger(self, filter="", valuesDict=None, typeId="", targetId=0):
        items = [("any", "Any ESPHome node")]
        nodes = [(str(d.id), d.name) for d in indigo.devices.iter("self")
                 if d.deviceTypeId in self._OUR_DEVICE_TYPES]
        return items + sorted(nodes, key=lambda x: x[1].lower())

    def getEventEntitiesForTrigger(self, filter="", valuesDict=None, typeId="", targetId=0):
        items = [("any", "Any event entity")]
        dev_id = (valuesDict or {}).get("nodeDeviceId", "")
        if dev_id and dev_id != "any":
            items += self._list_entities_of_kinds(dev_id, {"event"})
        return items

    def triggerNodeChanged(self, valuesDict, typeId, devId):
        """Dialog callback: the node menu changed, so the entity menu reloads,
        and the entity chosen for the old node no longer applies."""
        valuesDict["entityStateId"] = "any"
        return valuesDict

    def validateEventConfigUi(self, valuesDict, typeId, eventId):
        """Check a trigger's settings when its dialog is saved.

        Came Online / Went Offline: the MAC is blank or 12 hex digits, written
        back in the plugin's form. Node events and calls: the node's MAC is
        saved beside its device id, and the event entity's key beside its state
        ID, so the trigger survives the node device being made again and the
        state IDs moving after a firmware change."""
        errors = indigo.Dict()
        if typeId in ("deviceOnline", "deviceOffline"):
            raw = str(valuesDict.get("targetAddress", "") or "").strip()
            if raw:
                mac = normalise_mac(raw)
                hex_only = "".join(c for c in raw.upper() if c not in ":-. ")
                if len(mac) != 12 or len(hex_only) != 12:
                    errors["targetAddress"] = ("Give the node's MAC address, 12 hex digits such as "
                                               "AA:BB:CC:DD:EE:FF, or leave it blank for any node.")
                else:
                    valuesDict["targetAddress"] = mac
        elif typeId in ("nodeEventReceived", "nodeCallReceived"):
            want = str(valuesDict.get("nodeDeviceId", "") or "").strip()
            node = None
            if want not in ("", "any"):
                try:
                    node = indigo.devices[int(want)]
                except Exception:
                    errors["nodeDeviceId"] = "That node device no longer exists. Choose again."
            valuesDict["nodeMac"] = self._node_mac(node) if node is not None else ""
            if typeId == "nodeEventReceived":
                sid = str(valuesDict.get("entityStateId", "") or "any").strip()
                valuesDict["entityKey"] = ""
                valuesDict["entityDeviceId"] = ""
                if sid not in ("", "any") and node is not None:
                    info = self._entity_map(node).get(sid)
                    if not info or info.get("kind") != "event":
                        errors["entityStateId"] = "That is not an event entity on this node. Choose again."
                    else:
                        key, device_id = self._info_key(info)
                        valuesDict["entityKey"] = str(key)
                        valuesDict["entityDeviceId"] = str(device_id)
        if errors:
            return (False, valuesDict, errors)
        return (True, valuesDict)

    def menuRemakeEntityDevices(self, valuesDict=None, typeId=None):
        """Make a device again for every further control on every connected
        node, including ones deleted earlier."""
        loop = self.async_loop
        if loop is None or not loop.is_running():
            self.logger.warning("The plugin's connection thread is not running")
            return
        loop.call_soon_threadsafe(self._remake_entity_devices_now)
        self.logger.info("Making devices for every control on each connected node")

    def _remake_entity_devices_now(self):
        made = 0
        for mac, conn in list(self.connections.items()):
            entities = list((conn.get("entities") or {}).values())
            node = self._find_node_device(mac)
            if node is None or not entities or not self._node_is_live(mac):
                continue
            self._remake_entity_devices.add(mac)
            made += self._ensure_entity_devices(mac, node, entities) or 0
        self.logger.info(f"Made {made} new device{'s' if made != 1 else ''} "
                         "for controls on connected nodes")

    # --------------------------------------------------------
    # Thermostat actions
    # --------------------------------------------------------

    def actionControlThermostat(self, action, dev):
        """Indigo thermostat actions for esphomeClimate.

        Routes Indigo's kThermostatAction.* to ESPHome's climate_command(...),
        checked against a live connection and sent once (_send_command).
        """
        if dev.deviceTypeId not in ("esphomeClimate", "esphomeEntityClimate"):
            return

        ta = action.thermostatAction
        if ta in (indigo.kThermostatAction.RequestStatusAll,
                  getattr(indigo.kThermostatAction, "RequestMode", None),
                  getattr(indigo.kThermostatAction, "RequestEquipmentState", None),
                  getattr(indigo.kThermostatAction, "RequestTemperatures", None),
                  getattr(indigo.kThermostatAction, "RequestHumidities", None),
                  getattr(indigo.kThermostatAction, "RequestDeadbands", None),
                  getattr(indigo.kThermostatAction, "RequestSetpoints", None)):
            self._request_status(dev)
            return

        # v0.4.0: a node's primary entity key lives in entityKeyMap and its
        # address is the MAC; v0.11.0: an entity device carries both in props.
        mac, key, _, device_id = self._target(dev)
        if not key:
            self.logger.warning(f"{dev.name}: no climate entity key found")
            return

        kwargs = {"key": key}
        two_point = dev.pluginProps.get("twoPoint", False)

        def _setpoint(value, side):
            if value is None:
                self.logger.warning(f"{dev.name}: the setpoint must be a number")
                return False
            if two_point:
                kwargs["target_temperature_low" if side == "heat" else "target_temperature_high"] = value
            else:
                kwargs["target_temperature"] = value
            return True

        if ta == indigo.kThermostatAction.SetHvacMode:
            try:
                indigo_mode = int(action.actionMode)
            except (TypeError, ValueError):
                indigo_mode = None
            esp_mode = self._CLIMATE_MODE_INDIGO_TO_ESPHOME.get(indigo_mode)
            if esp_mode is None:
                self.logger.warning(f"{dev.name}: unsupported HVAC mode {action.actionMode}")
                return
            kwargs["mode"] = esp_mode

        elif ta == indigo.kThermostatAction.SetHeatSetpoint:
            if not _setpoint(finite_float(action.actionValue), "heat"):
                return

        elif ta == indigo.kThermostatAction.SetCoolSetpoint:
            if not _setpoint(finite_float(action.actionValue), "cool"):
                return

        elif ta in (indigo.kThermostatAction.IncreaseHeatSetpoint, indigo.kThermostatAction.DecreaseHeatSetpoint):
            delta = finite_float(action.actionValue)
            if delta is not None and ta == indigo.kThermostatAction.DecreaseHeatSetpoint:
                delta = -delta
            # A setpoint of 0 is a real setpoint; only a missing one falls back.
            current = finite_float(dev.heatSetpoint)
            current = 20.0 if current is None else current
            if not _setpoint(None if delta is None else current + delta, "heat"):
                return

        elif ta in (indigo.kThermostatAction.IncreaseCoolSetpoint, indigo.kThermostatAction.DecreaseCoolSetpoint):
            delta = finite_float(action.actionValue)
            if delta is not None and ta == indigo.kThermostatAction.DecreaseCoolSetpoint:
                delta = -delta
            current = finite_float(dev.coolSetpoint)
            current = 24.0 if current is None else current
            if not _setpoint(None if delta is None else current + delta, "cool"):
                return

        elif ta == indigo.kThermostatAction.SetFanMode:
            from aioesphomeapi import ClimateFanMode
            supported = {m.strip().upper() for m in
                         str(dev.pluginProps.get("supportedFanModes", "") or "").split(",") if m.strip()}
            wanted = "AUTO" if action.actionMode == indigo.kFanMode.Auto else "ON"
            if wanted not in supported:
                self.logger.warning(
                    f"{dev.name}: the unit does not offer fan mode "
                    f"{'Auto' if wanted == 'AUTO' else 'Always On'} "
                    f"(it offers {', '.join(sorted(supported)) or 'none'}). Nothing was sent."
                )
                return
            kwargs["fan_mode"] = ClimateFanMode[wanted]

        else:
            self.logger.warning(f"{dev.name}: the thermostat action {ta} is not handled, "
                                "so nothing was sent")
            return

        if device_id:
            kwargs["device_id"] = device_id
        client = self._live_client(dev, mac)
        if client is None:
            return
        self._send_command(dev.name, client, "climate_command", kwargs)

    # --------------------------------------------------------
    # Trigger lifecycle
    # --------------------------------------------------------

    def triggerStartProcessing(self, trigger):
        self.event_triggers[trigger.id] = trigger

    def triggerStopProcessing(self, trigger):
        self.event_triggers.pop(trigger.id, None)

    def _execute_trigger(self, trigger):
        """Run one trigger. A failure is reported and goes no further: it must
        never stop the connection code, or the other triggers, that fired it."""
        try:
            indigo.trigger.execute(trigger)
        except Exception as exc:
            self.logger.warning(
                f"Trigger '{getattr(trigger, 'name', trigger)}' could not be run: {exc}"
            )

    def _fire_event(self, event_type, mac):
        """Fire Came Online, Went Offline or New Device Discovered. Reads a copy
        of the trigger table (Indigo's thread adds and removes triggers while
        this runs on the connection thread) and never raises."""
        if event_type in ("deviceOffline", "deviceOnline") and self._is_flashing(mac):
            # Being flashed over the air from the menu: the drop and the return
            # are expected, so neither fires. Back online ends the mark.
            if event_type == "deviceOnline":
                self._ota_flashing.pop(mac, None)
            self.logger.debug(f"{mac}: {event_type} while its firmware is uploaded; "
                              "triggers not fired")
            return
        try:
            for trigger in list(self.event_triggers.values()):
                if trigger.pluginTypeId != event_type:
                    continue
                target = (trigger.pluginProps.get("targetAddress") or "").strip()
                if target and normalise_mac(target) != mac:
                    continue
                self._execute_trigger(trigger)
        except Exception:
            self.logger.exception(f"{mac}: could not run the {event_type} triggers")

    # How long after an OTA upload starts its node counts as being flashed.
    OTA_FLASH_WINDOW = 300

    def _is_flashing(self, mac):
        """Is this node being flashed from the Upload Firmware menu? The mark
        clears when it connects again or after OTA_FLASH_WINDOW seconds."""
        began = self._ota_flashing.get(mac)
        if began is None:
            return False
        if time.time() - began > self.OTA_FLASH_WINDOW:
            self._ota_flashing.pop(mac, None)
            return False
        return True

    # --------------------------------------------------------
    # Menu callbacks
    # --------------------------------------------------------

    def menuDiscoverDevices(self, valuesDict=None, typeId=None):
        """Force a fresh mDNS query by restarting the browser (re-scans LAN).

        Only the browser is replaced; the one zeroconf engine is kept.
        """
        loop = self.async_loop
        if loop is None or not loop.is_running():
            self.logger.error(
                "Cannot discover devices: the plugin's network side is not running. "
                "Look earlier in the event log for a dependency or start-up error, "
                "then reload the plugin."
            )
            return
        try:
            asyncio.run_coroutine_threadsafe(self._start_mdns_browser(), loop)
        except RuntimeError as exc:
            self.logger.error(f"Cannot discover devices: {exc}")
            return
        self.logger.info("mDNS browser restarted - any retained advertisements will replay")

    def menuListSeenDevices(self, valuesDict=None, typeId=None):
        """List every node seen via mDNS, with what the plugin made of each.

        Tags: CONNECTED (talking to us), ADOPTED (has an Indigo device),
        DISABLED (its Indigo device is disabled, so it is left alone),
        DISCOVERED (seen, no Indigo device), PARKED (stopped retrying — most
        often something that isn't an ESPHome node but shares the mDNS
        service type, such as a SMLIGHT Zigbee coordinator), IGNORED (on the
        Configure dialog's ignore list — never probed).
        """
        if not self.discovered:
            indigo.server.log("No ESPHome devices discovered yet")
            return
        for mac, d in sorted(self.discovered.items()):
            if self._is_ignored(mac):
                tag = "[IGNORED]"
            elif mac in self.parked:
                tag = "[PARKED]"
            elif mac in self.connections and self.connections[mac].get("info"):
                tag = "[CONNECTED]"
            elif self._node_is_disabled(mac):
                tag = "[DISABLED]"
            elif self._find_node_device(mac) is not None:
                tag = "[ADOPTED]"
            else:
                tag = "[DISCOVERED]"
            indigo.server.log(
                f"  {tag:<13} {mac}  {d['hostname']:<25} {d['ip']:<16} "
                f"esphome {d.get('version','?')} board={d.get('board','?')}"
            )
        for mac, entry in sorted(self.parked.items()):
            mins = int((time.time() - entry.get("since", 0)) // 60)
            indigo.server.log(
                f"  PARKED {mac} for {mins} min after {entry.get('failures', 0)} "
                f"failed connections: {entry.get('reason', 'unknown')}"
            )
        if self.parked:
            indigo.server.log(
                "  A parked node is retried automatically once the back-off "
                "elapses, or straight away if you add it as an Indigo device."
            )

    def menuDumpEntities(self, valuesDict=None, typeId=None):
        for mac, conn in sorted(self.connections.items()):
            info = conn.get("info")
            entities = conn.get("entities", {})
            indigo.server.log(f"=== {mac} ({info.name if info else '?'}) ===")
            for key, e in sorted(entities.items()):
                indigo.server.log(
                    f"  key={key:>8}  {type(e).__name__:<20} "
                    f"name={e.name!r:<30} object_id={getattr(e,'object_id','')!r}"
                )

    # --- OTA firmware upload (menu) ---

    def getOurDevicesForMenu(self, filter, valuesDict, typeId, targetId):
        """List callback for the OTA-upload menu's Target Device dropdown.
        Includes BOTH adopted Indigo devices AND mDNS-discovered nodes
        that haven't been adopted yet (e.g. encryption-locked nodes that
        still need the new firmware). The picker value is the IP so the
        upload only needs that, not a device lookup."""
        items = []
        seen_ips = set()
        # Indigo devices first
        for dev in indigo.devices.iter(self.pluginId):
            if dev.deviceTypeId not in self._OUR_DEVICE_TYPES:
                continue
            ip = dev.pluginProps.get("ip", "")
            if not ip:
                continue
            label = f"{dev.name} ({ip})"
            items.append((ip, label))
            seen_ips.add(ip)
        # Then any mDNS-discovered nodes not yet adopted (e.g. those
        # locked out by an unknown encryption key)
        for mac, d in list(self.discovered.items()):
            ip = d.get("ip", "")
            if not ip or ip in seen_ips:
                continue
            host = d.get("hostname", mac)
            items.append((ip, f"{host} ({ip}) — discovered, not adopted"))
            seen_ips.add(ip)
        items.sort(key=lambda x: x[1].lower())
        return items

    def menuOtaUpload(self, valuesDict, typeId):
        """Submit handler for the OTA-upload menu. Validates the firmware
        path + IP, then kicks off the actual upload in a background
        thread (the upload takes ~5-30s depending on size and won't fit
        inside Indigo's ~30s UI-callback budget).
        """
        errors = indigo.Dict()
        ip   = (valuesDict.get("targetDeviceId") or "").strip()
        path = (valuesDict.get("firmwarePath") or "").strip()
        # Strip quotes that Finder's Copy-as-Pathname adds
        path = path.strip('"').strip("'")
        if not ip:
            errors["targetDeviceId"] = "Pick a target device."
        if not path:
            errors["firmwarePath"] = "Provide a path to the firmware .bin file."
        elif not os.path.isfile(path):
            errors["firmwarePath"] = f"File not found: {path}"
        elif os.path.getsize(path) < 100_000:
            errors["firmwarePath"] = (
                f"File looks too small ({os.path.getsize(path)} bytes). "
                "ESPHome firmware .bin files are typically 600 KB-1.5 MB."
            )
        else:
            problem = ota_image_problem(path)
            if problem:
                errors["firmwarePath"] = problem
        if errors:
            return (False, valuesDict, errors)
        # Find a friendly name + dev_id for logging (best-effort)
        dev_name = ip
        dev_id   = None
        for dev in indigo.devices.iter(self.pluginId):
            if dev.pluginProps.get("ip") == ip:
                dev_name = dev.name
                dev_id   = dev.id
                break
        # Fire and forget — worker reports progress + outcome to the log
        threading.Thread(
            target=self._ota_upload_worker,
            args=(dev_id, dev_name, ip, path),
            name=f"OTA-{ip}",
            daemon=True,
        ).start()
        self.logger.info(
            f"OTA upload started: {dev_name} <- {os.path.basename(path)} "
            f"({os.path.getsize(path):,} bytes). Watch this log for progress."
        )
        return (True, valuesDict)

    def _ota_upload_worker(self, dev_id, dev_name, ip, path):
        """Background worker: POST the .bin to the device's /update endpoint.

        The ESPHome web_server v3 OTA endpoint is multipart/form-data:
          - file:        the firmware bytes (field name 'update' or 'file')
          - Response:    200 + 'OK' on success; on success the device
                         reboots itself ~1-2s after the response.

        We disconnect the API client before uploading so the ESP doesn't
        kill our connection mid-flight — but we let it reconnect via the
        existing reconnect loop after the device comes back up.
        """
        import requests
        url = f"http://{ip}/update"
        size = os.path.getsize(path)
        self.logger.info(f"OTA {dev_name}: POST {url} ({size:,} bytes)...")
        # Best-effort: stop the API client so it doesn't fight the upload.
        # The reconnect loop will pick it back up automatically once the
        # device finishes flashing and reboots.
        mac = ""
        if dev_id is not None:
            for m, d in list(self.nodes_by_mac.items()):
                if d.id == dev_id:
                    mac = m
                    break
        if not mac:
            for m, d in list(self.discovered.items()):
                if d.get("ip") == ip:
                    mac = m
                    break
        if mac:
            # The drop and the return that follow are the upload, not news:
            # no "connection dropped" warning and no Went Offline trigger.
            self._ota_flashing[mac] = time.time()
        if mac and mac in self.connections:
            client = self.connections[mac].get("client")
            if client:
                try:
                    self.async_loop.call_soon_threadsafe(
                        lambda: asyncio.create_task(client.disconnect())
                    )
                    time.sleep(1)
                except Exception as exc:
                    self.logger.debug(f"OTA {dev_name}: client disconnect raised: {exc}")
        # Upload — the ESPHome /update endpoint accepts the file under a
        # form field. Different ESPHome web_server versions have used
        # 'update' and 'file'; we just try the modern one.
        t0 = time.time()
        try:
            with open(path, "rb") as f:
                resp = requests.post(
                    url,
                    files={"file": (os.path.basename(path), f, "application/octet-stream")},
                    timeout=180,
                )
        except requests.exceptions.RequestException as exc:
            self.logger.error(f"OTA {dev_name}: upload failed: {exc}")
            self._ota_flashing.pop(mac, None)
            return
        dt = time.time() - t0
        if 200 <= resp.status_code < 300:
            self.logger.info(
                f"OTA {dev_name}: upload complete in {dt:.1f}s "
                f"(HTTP {resp.status_code}). Device is rebooting; "
                "plugin will reconnect on next mDNS announcement."
            )
        else:
            self._ota_flashing.pop(mac, None)
            self.logger.error(
                f"OTA {dev_name}: device returned HTTP {resp.status_code}: "
                f"{resp.text[:200]}"
            )

    def showPluginInfo(self, valuesDict=None, typeId=None):
        connected = sum(1 for c in list(self.connections.values()) if c.get("info"))
        extras = [
            ("Discovered:",        str(len(self.discovered))),
            ("Connected:",         str(connected)),
            ("Indigo nodes:",      str(len(self.nodes_by_mac))),
            ("Entity devices:",    str(len(self.entity_devs))),
            ("Parked nodes:",      str(len(self.parked))),
            ("Timestamps in Log:", "ON" if self.timestamp_enabled else "OFF"),
        ]
        if log_startup_banner:
            log_startup_banner(self.pluginId, self.pluginDisplayName, self.pluginVersion, extras=extras)
        else:
            indigo.server.log(f"{self.pluginDisplayName} v{self.pluginVersion}")
            for label, value in extras:
                indigo.server.log(f"  {label} {value}")

    def menuToggleTimestamps(self):
        self.timestamp_enabled = not self.timestamp_enabled
        self.pluginPrefs["timestampEnabled"] = self.timestamp_enabled
        if self._ts_filter:
            self._ts_filter.enabled = self.timestamp_enabled
        state = "ON" if self.timestamp_enabled else "OFF"
        indigo.server.log(f"[{self.pluginDisplayName}] Timestamps in Log -> {state}")

    # --------------------------------------------------------
    # Device lifecycle
    # --------------------------------------------------------

    def getDeviceDisplayStateId(self, dev):
        """v0.4.0: device list display column.

        For info-only nodes (esphomeNode) we want the 'status' string
        (Online/Disconnected/Bad key). For nodes with a primary control
        entity (relay/dimmer/thermostat/etc.) Indigo's default native
        state (onOffState, brightnessLevel, hvacOperationMode) is the
        right pick — defer to PluginBase.
        """
        if dev.deviceTypeId == "esphomeNode":
            return "status"
        return indigo.PluginBase.getDeviceDisplayStateId(self, dev)

    def _warn_duplicate_once(self, dev, other_id, what):
        """Say once per run that dev copies another device of the plugin, and
        mark it in error, so its frozen state is not taken as the real one."""
        token = (dev.id, other_id)
        if token not in self._duplicate_warned:
            self._duplicate_warned.add(token)
            try:
                other = indigo.devices[other_id].name
            except Exception:
                other = str(other_id)
            self.logger.warning(
                f"{dev.name}: {what} as '{other}', which already follows it. This copy "
                "is not updated. Delete one of the two, or disable it."
            )
        setter = getattr(dev, "setErrorStateOnServer", None)
        if callable(setter):
            try:
                setter("duplicate")
            except Exception as exc:
                self.logger.debug(f"{dev.name}: error state not set: {exc}")

    def _promote(self, dev):
        """A device kept out as a duplicate is now the one in use: clear the
        error state set on it and let it be warned about again later."""
        self._duplicate_warned = {t for t in self._duplicate_warned if t[0] != dev.id}
        setter = getattr(dev, "setErrorStateOnServer", None)
        if callable(setter) and getattr(dev, "errorState", "") == "duplicate":
            try:
                setter(None)
            except Exception as exc:
                self.logger.debug(f"{dev.name}: error state not cleared: {exc}")

    def _slot_owner(self, slot, dev_id):
        """The id of another enabled device that already holds slot, or None."""
        other = self.entity_devs.get(slot)
        if other is None or other == dev_id:
            return None
        try:
            other_dev = indigo.devices[other]
        except Exception:
            return None
        return other if getattr(other_dev, "enabled", True) else None

    # How long mDNS has to find an adopted node before its typed address is used.
    SEED_AFTER_SECONDS = 60

    def _schedule_seed(self, mac, dev_id):
        loop = self.async_loop
        if loop is None or not loop.is_running():
            return
        def _later():
            try:
                dev = indigo.devices[dev_id]
            except Exception:
                return
            if getattr(dev, "enabled", True) and self._seed_address_from_props(mac, dev):
                self._connect_if_idle(mac, "address from the device's settings")
        try:
            loop.call_soon_threadsafe(loop.call_later, self.SEED_AFTER_SECONDS, _later)
        except RuntimeError:
            pass

    def _seed_address_from_props(self, mac, dev):
        """A node mDNS has not seen (another VLAN, say) is dialled at the IP
        address and port in its device's dialog. mDNS, when it does see the
        node, takes over from this; the connection checks the node's own MAC
        before using an address that came from here. Returns True when it
        seeded one."""
        if mac in self.discovered:
            return False
        ip = str(dev.pluginProps.get("ip", "") or "").strip()
        if not ip:
            return False
        try:
            port = int(str(dev.pluginProps.get("port", "") or "6053").strip())
        except (TypeError, ValueError):
            port = 6053
        if not 1 <= port <= 65535:
            port = 6053
        self.discovered[mac] = {
            "ip":       ip,
            "port":     port,
            "hostname": str(dev.pluginProps.get("hostname", "") or "") or mac,
            "version":  str(dev.pluginProps.get("esphomeVersion", "") or "?"),
            "board":    str(dev.pluginProps.get("boardModel", "") or "?"),
            "source":   "device",
        }
        self.logger.info(f"{dev.name}: not found on the network by mDNS; using {ip}:{port} "
                         "from its settings")
        return True

    def deviceStartComm(self, dev):
        if dev.deviceTypeId in ENTITY_DEVICE_TYPES:
            # v0.11.0: a further control on a node, with a device of its own.
            mac, key, _, device_id = self._target(dev)
            if mac and key:
                slot = entity_slot(mac, key, device_id)
                other = self._slot_owner(slot, dev.id)
                if other is not None:
                    self._warn_duplicate_once(dev, other, "it controls the same entity")
                    return
                self.entity_devs[slot] = dev.id
                self._refresh_state_list(dev)
                self._sync_connection_states(dev)
                # Re-enabled or made while the node is up: show the entity as it
                # is now (states only, never a command).
                self._schedule_replay(mac, dev.name, slot,
                                      KIND_FOR_DEVICE_TYPE.get(dev.deviceTypeId))
                return
            self._refresh_state_list(dev)
            self._sync_connection_states(dev)
            return
        # v0.4.0: every other device created by this plugin is a node device
        # (one per ESPHome node).
        if dev.deviceTypeId in self._OUR_DEVICE_TYPES:
            # 0.11.0 added states (lastNodeCall...) to every node device.
            self._refresh_state_list(dev)
            dev = self._fresh(dev)
            mac = self._node_mac(dev)
            if mac != dev.address:
                self.logger.warning(
                    f"{dev.name}: its MAC address '{dev.address}' is not in the plugin's form; "
                    f"read as {mac}. Open its settings and save them to store it that way."
                )
            held = self.nodes_by_mac.get(mac)
            if held is not None and held.id != dev.id:
                try:
                    other = indigo.devices[held.id]
                except Exception:
                    other = None
                if other is not None and getattr(other, "enabled", True):
                    self._warn_duplicate_once(dev, held.id, "it is for the same ESPHome node")
                    return
            self.nodes_by_mac[mac] = dev
            self._keep_churn_out_of_sql_logger(dev)
            if mac not in self.discovered:
                self._schedule_seed(mac, dev.id)
            # Connected/Status are left over from the last run until something
            # rewrites them — say what is true now.
            self._sync_connection_states(dev)
            # A key typed on the device overrides an earlier "this node is
            # plaintext" decision — it may have been re-flashed with encryption.
            if (dev.pluginProps.get("encryptionKey", "") or ""):
                self.plaintext_nodes.discard(mac)
            # Adding (or re-enabling) a device for a parked node is the clearest
            # possible signal that the user wants it connected — try again now
            # rather than making them restart the plugin.
            if mac in self.parked:
                self.request_retry(mac, "device added or re-enabled in Indigo")
            else:
                # Re-enabled: _stop_if_disabled dropped its connection. A no-op
                # while one is running or before mDNS has found the node.
                self.request_connect(mac, "device enabled in Indigo")
            # The log-forwarding choice may have changed (a props change
            # restarts the device): apply it to a running connection.
            loop = self.async_loop
            if loop is not None and loop.is_running():
                loop.call_soon_threadsafe(self._apply_log_subscription, mac)

    def _keep_churn_out_of_sql_logger(self, dev):
        """v0.8.5: see SQL_LOGGER_CHURN_STATES. Writes only when something is
        missing, so a restart re-checks every device without rewriting it."""
        try:
            shared = dev.sharedProps
            merged = merge_sql_logger_ignore(shared.get("sqlLoggerIgnoreStates", ""))
            if merged is None:
                return
            shared["sqlLoggerIgnoreStates"] = merged
            dev.replaceSharedPropsOnServer(shared)
            self.logger.debug(f"{dev.name}: SQL Logger now skips {merged}")
        except Exception as exc:
            self.logger.warning(f"{dev.name}: could not set the SQL Logger ignore "
                                f"list ({exc}); history keeps logging every packet")

    def _node_is_live(self, mac):
        """Is there a working connection to this node right now?"""
        conn = self.connections.get(mac) or {}
        client = conn.get("client")
        if client is None or conn.get("info") is None:
            return False
        return self._client_is_connected(client)

    def _sync_connection_states(self, dev):
        """Make Connected/Status match the connection as it is now.

        A node waiting for a usable encryption key keeps its "Bad key" /
        "Needs encryption key" status, which says more than "Disconnected".
        Writes only when something differs.
        """
        mac = self._node_mac(dev)
        if dev.deviceTypeId in ENTITY_DEVICE_TYPES:
            # An entity device shows only whether its node is connected.
            mac = normalise_mac(dev.pluginProps.get("nodeMac", ""))
            live = self._node_is_live(mac)
            if dev.states.get("connected") != live:
                try:
                    dev.updateStateOnServer("connected", live)
                except Exception as exc:
                    self.logger.debug(f"{dev.name}: connection state update failed: {exc}")
            return
        if self._node_is_live(mac):
            connected, status = True, "Online"
        else:
            connected = False
            status = dev.states.get("status", "")
            awaiting_key = self.parked.get(mac, {}).get("reason") == PARK_NEEDS_KEY
            if not (awaiting_key and status in ("Bad key", "Needs encryption key")):
                status = "Disconnected"
        if dev.states.get("connected") == connected and dev.states.get("status") == status:
            return
        try:
            dev.updateStatesOnServer([
                {"key": "connected", "value": connected},
                {"key": "status",    "value": status},
            ])
        except Exception as exc:
            self.logger.debug(f"{dev.name}: connection state update failed: {exc}")

    def _refresh_state_list(self, dev):
        """Tell Indigo to re-read the device's state list, so states added in
        a newer version exist before the first write to them."""
        try:
            dev.stateListOrDisplayStateIdChanged()
        except Exception as exc:
            self.logger.debug(f"{dev.name}: state list refresh failed: {exc}")

    @staticmethod
    def _fresh(dev):
        """The device as the server holds it now (a device object is a snapshot)."""
        try:
            return indigo.devices[dev.id]
        except Exception:
            return dev

    def deviceStopComm(self, dev):
        if dev.deviceTypeId in ENTITY_DEVICE_TYPES:
            mac, key, _, device_id = self._target(dev)
            slot = entity_slot(mac, key, device_id)
            if self.entity_devs.get(slot) == dev.id:
                self.entity_devs.pop(slot, None)
                # A duplicate kept out of the slot takes over (a deleted copy
                # must not leave the original unmapped).
                if mac and key:
                    survivor = self._scan_entity_devices(mac).get(slot)
                    if survivor is not None and survivor.id != dev.id \
                            and getattr(survivor, "enabled", True):
                        self._promote(survivor)
                        self.entity_devs[slot] = survivor.id
                        self._schedule_replay(mac, survivor.name, slot,
                                              KIND_FOR_DEVICE_TYPE.get(survivor.deviceTypeId))
            return
        if dev.deviceTypeId in self._OUR_DEVICE_TYPES:
            mac = self._node_mac(dev)
            held = self.nodes_by_mac.get(mac)
            if held is not None and held.id != dev.id:
                return      # a duplicate stopping; the device in use is untouched
            self.nodes_by_mac.pop(mac, None)
            # A second device for the same node, kept out while this one ran,
            # takes over (for example the new device made when the node's main
            # control changed).
            for other in indigo.devices.iter("self"):
                if (other.id != dev.id and other.deviceTypeId in self._OUR_DEVICE_TYPES
                        and getattr(other, "enabled", True) and self._node_mac(other) == mac):
                    self._promote(other)
                    self.nodes_by_mac[mac] = other
                    break
            # deviceStopComm also comes for a props change, a deletion and the
            # plugin stopping. _stop_if_disabled re-reads the device on the
            # asyncio thread and only acts if it really has been disabled.
            loop = self.async_loop
            if loop is not None and loop.is_running():
                loop.call_soon_threadsafe(self._stop_if_disabled, mac)

    @staticmethod
    def didDeviceCommPropertyChange(oldDevice, newDevice):
        """Restart comm only when the ESPHome connection params change.

        `address` is the MAC (Indigo's device address — node identity);
        `hostname`/`ip`/`port` are where to connect when mDNS does not see the
        node; `encryptionKey` is required by the Native API. Other props
        (boardModel, esphomeVersion, deviceClass, speedLevels, visualMin/Max,
        supportedModes) are informational and don't justify a restart.
        """
        keys = ("address", "hostname", "ip", "port", "encryptionKey",
                "forwardLogs", "nodeLogLevel")
        return any(oldDevice.pluginProps.get(k) != newDevice.pluginProps.get(k) for k in keys)

    def validateDeviceConfigUi(self, valuesDict, typeId, devId):
        """Check a node device's dialog: the MAC must be 12 hex digits (stored
        upper case with no separators, the form the plugin matches on) and the
        port a whole number from 1 to 65535. Entity devices have nothing to
        check."""
        if typeId not in self._OUR_DEVICE_TYPES:
            return (True, valuesDict)
        errors = indigo.Dict()
        raw = str(valuesDict.get("address", "") or "").strip()
        mac = normalise_mac(raw)
        hex_only = "".join(c for c in raw.upper() if c not in ":-. ")
        if len(mac) != 12 or len(hex_only) != 12:
            errors["address"] = "Give the node's MAC address, 12 hex digits such as AA:BB:CC:DD:EE:FF."
        else:
            valuesDict["address"] = mac
        port_raw = str(valuesDict.get("port", "") or "").strip()
        if port_raw:
            try:
                port = int(port_raw)
            except ValueError:
                port = 0
            if not 1 <= port <= 65535:
                errors["port"] = "Give a port from 1 to 65535 (ESPHome's is 6053)."
            else:
                valuesDict["port"] = str(port)
        else:
            valuesDict["port"] = "6053"
        if errors:
            return (False, valuesDict, errors)
        return (True, valuesDict)

    # --------------------------------------------------------
    # PluginPrefs
    # --------------------------------------------------------

    def validatePrefsConfigUi(self, valuesDict):
        """v0.9.0: the voltage deadband must be a number of volts, 0 or more."""
        errors = indigo.Dict()
        raw = str(valuesDict.get("voltageDeadband", "")).strip()
        try:
            v = float(raw)
            ok = math.isfinite(v) and v >= 0
        except ValueError:
            ok = False
        if not ok:
            errors["voltageDeadband"] = ("Enter a number of volts, 0 or more "
                                         "(0 records every reading).")
            return (False, valuesDict, errors)
        return (True, valuesDict)

    def closedPrefsConfigUi(self, valuesDict, userCancelled):
        if userCancelled:
            return
        old_default_key             = self.default_encryption_key
        self.default_encryption_key = self._resolve_default_key(valuesDict)
        self.auto_create_nodes      = as_bool(valuesDict.get("autoCreateDevices", True), True)
        self.create_entity_devices  = as_bool(valuesDict.get("createEntityDevices", True), True)
        self.voltage_deadband       = parse_deadband(valuesDict.get("voltageDeadband", DEFAULT_VOLTAGE_DEADBAND))
        self._apply_log_level(valuesDict.get("logLevel", "INFO"))

        # A new default key is the other way a node parked for want of one can
        # become connectable. Without this the user would have to restart the
        # plugin after setting it, which is exactly what the parking is meant to
        # save them.
        if self.default_encryption_key and self.default_encryption_key != old_default_key:
            self.retry_nodes_awaiting_key("plugin default encryption key changed")

        old_tokens = self.ignored_tokens
        self.ignored_tokens = parse_ignore_list(valuesDict.get("ignoredDevices", ""))
        if self.ignored_tokens != old_tokens:
            self._ignore_conflict_warned.clear()
            for mac, d in sorted(self.discovered.items()):
                if self._is_ignored(mac):
                    self.logger.info(
                        f"{mac} ({d.get('hostname', '?')} at {d.get('ip', '?')}): "
                        "on the ignore list; no further connection attempts"
                    )
            loop = self.async_loop
            if loop is not None and loop.is_running():
                loop.call_soon_threadsafe(self._apply_ignore_list_now)

    def _apply_ignore_list_now(self):
        """Runs on the asyncio loop after a prefs change: stop anything that is
        now ignored straight away, rather than waiting for the next parked
        sweep or back-off tick."""
        for mac in list(self.parked):
            if self._is_ignored(mac):
                self.parked.pop(mac, None)
        for mac, conn in list(self.connections.items()):
            if not self._is_ignored(mac):
                continue
            client = conn.get("client")
            if client is not None:
                # Drop the transport; the connect task's post-disconnect
                # ignore check then ends its retry loop.
                self._spawn_task(client.disconnect(), f"disconnect {mac}")
