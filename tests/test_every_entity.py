#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_every_entity.py
# Description: 0.11.0 - every entity on a node. The ten entity kinds added in
#              0.11.0 are mapped to states on the node device; every further
#              control (a second relay, a valve, a siren, an alarm panel, a media
#              player...) gets an Indigo device of its own and is controlled
#              through it; and the Control an Entity, Stop, Set Text, Set Date or
#              Time, Install Update, Sound Siren, Alarm Panel and Media Player
#              actions send the right command.
#
#              FIXTURE SOURCE: every entity and state below is built from
#              aioesphomeapi's own model dataclasses (aioesphomeapi/model.py,
#              read at 45.6.0, the version the live plugin bundles). That is the
#              vendor's documented shape of the native API. No node in this house
#              has a valve, siren, alarm panel, media player, text, event, update
#              or date/time entity, so none of this is proven on hardware.
# Author:      CliveS & Claude Opus 5.5
# Date:        10-12-2026
# Version:     1.0

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

api = pytest.importorskip("aioesphomeapi")

MAC = "AABBCC112233"   # stand-in, never a real MAC from the author's LAN


class RunNowLoop:
    def is_running(self):
        return True

    def call_soon_threadsafe(self, fn, *args):
        fn(*args)


def _live_client():
    client = MagicMock()
    client._connection = SimpleNamespace(is_connected=True)
    return client


def _connect(plugin, client=None, entities=None, services=None):
    client = client or _live_client()
    plugin.connections[MAC] = {"client": client, "info": object(),
                               "entities": {e.key: e for e in (entities or [])},
                               "states": {}, "services": services or {}}
    plugin.async_loop = RunNowLoop()
    return client


@pytest.fixture
def create_devices(indigo_stub, fake_device):
    """Make indigo.device.create build FakeDevices in the fake device table."""
    made = []

    def _create(**kwargs):
        dev_id = 1000 + len(made)
        dev = fake_device(dev_id=dev_id, name=kwargs["name"], address=kwargs["address"],
                          device_type_id=kwargs["deviceTypeId"], props=kwargs["props"])
        dev.folderId = kwargs.get("folder", 0)
        dev.create_kwargs = kwargs
        indigo_stub.devices[dev_id] = dev
        made.append(dev)
        return dev

    indigo_stub.device.create.reset_mock()
    indigo_stub.device.create.side_effect = _create
    yield made
    indigo_stub.device.create.side_effect = None
    indigo_stub.device.create.reset_mock()


def _node_dev(plugin, fake_device, indigo_stub, type_id="esphomeSwitch", em=None, props=None):
    p = {"entityKeyMap": json.dumps(em or {})}
    p.update(props or {})
    dev = fake_device(dev_id=500, name="Board", address=MAC, device_type_id=type_id, props=p)
    dev.folderId = 77
    indigo_stub.devices[500] = dev
    return dev


# -- the entity kinds -----------------------------------------------------------

def _added_kind_entities():
    return [
        api.SwitchInfo(key=1, object_id="relay_1", name="Relay 1"),
        api.ValveInfo(key=10, object_id="garden", name="Garden", supports_position=True,
                      supports_stop=True),
        api.SirenInfo(key=11, object_id="siren", name="Siren", tones=["beep", "wail"],
                      supports_volume=True, supports_duration=True),
        api.AlarmControlPanelInfo(key=12, object_id="alarm", name="Alarm", requires_code=True),
        api.MediaPlayerInfo(key=13, object_id="speaker", name="Speaker", supports_pause=True),
        api.TextInfo(key=14, object_id="message", name="Message", min_length=0, max_length=20),
        api.EventInfo(key=15, object_id="doorbell", name="Doorbell",
                      event_types=["single", "double"]),
        api.UpdateInfo(key=16, object_id="firmware", name="Firmware"),
        api.DateInfo(key=17, object_id="holiday", name="Holiday"),
        api.TimeInfo(key=18, object_id="wake", name="Wake"),
        api.DateTimeInfo(key=19, object_id="next_run", name="Next Run"),
    ]


def test_every_added_kind_is_mapped(plugin):
    em = plugin._build_entity_key_map(_added_kind_entities(), None)
    kinds = {info["kind"] for info in em.values()}
    assert {"valve", "siren", "alarm", "media", "textinput", "event", "update",
            "date", "time", "datetime"} <= kinds
    assert em["doorbell"]["eventTypes"] == ["single", "double"]
    assert em["siren"]["tones"] == ["beep", "wail"]
    assert em["alarm"]["requiresCode"] is True
    assert em["garden"]["supportsStop"] is True and em["garden"]["supportsPosition"] is True
    assert em["speaker"]["supportsPause"] is True
    assert (em["message"]["min"], em["message"]["max"]) == (0, 20)


def test_an_old_kind_keeps_its_state_id_when_a_new_kind_shares_its_name(plugin):
    """A text entity and a select both called 'Mode': the select had 'mode'
    before 0.11.0 and must keep it, even though the text entity comes first."""
    entities = [api.TextInfo(key=1, object_id="mode_text", name="Mode"),
                api.SelectInfo(key=2, object_id="mode", name="Mode", options=["a"])]
    em = plugin._build_entity_key_map(entities, None)
    assert em["mode"]["kind"] == "select"
    assert em["mode2"]["kind"] == "textinput"


def test_suffix_states_are_claimed(plugin):
    """A media player writes <id>Volume and an update <id>Available. A valve
    mapped after the media player must not land on its Volume state, and a
    sensor that already owned the name keeps it while the new entity moves."""
    entities = [api.MediaPlayerInfo(key=1, object_id="speaker", name="Speaker"),
                api.ValveInfo(key=5, object_id="sv", name="Speaker Volume"),
                api.UpdateInfo(key=2, object_id="fw", name="Firmware"),
                api.SensorInfo(key=4, object_id="fa", name="Firmware Available")]
    em = plugin._build_entity_key_map(entities, None)
    assert em["speaker"]["kind"] == "media"
    assert em["speakerVolume2"]["kind"] == "valve"            # speakerVolume is the player's
    assert em["firmwareAvailable"]["kind"] == "sensor"        # owned before 0.11.0: kept
    assert em["firmware2"]["kind"] == "update"                # so the update moves aside
    assert "firmware2Available" not in em


def test_state_list_declares_the_added_kinds(plugin, fake_device):
    em = plugin._build_entity_key_map(_added_kind_entities(), None)
    dev = fake_device(device_type_id="esphomeNode", props={"entityKeyMap": json.dumps(em)})
    states = {s["Key"]: s["Type"] for s in plugin.getDeviceStateList(dev)}
    assert states["garden"] == "Bool" and states["gardenLevel"] == "Number"
    assert states["siren"] == "Bool"
    assert states["alarm"] == "String"
    assert states["speaker"] == "String" and states["speakerVolume"] == "Number"
    assert states["firmware"] == "String" and states["firmwareAvailable"] == "Bool"
    for sid in ("message", "doorbell", "holiday", "wake", "nextRun"):
        assert states[sid] == "String"
    assert states["lastNodeCall"] == "String" and states["lastNodeCallData"] == "String"


@pytest.mark.parametrize("state,sid,expected", [
    (lambda: api.ValveState(key=10, position=0.4), "garden",
     {"garden": True, "gardenLevel": 40}),
    (lambda: api.ValveState(key=10, position=0.0), "garden",
     {"garden": False, "gardenLevel": 0}),
    (lambda: api.SirenState(key=11, state=True), "siren", {"siren": True}),
    (lambda: api.AlarmControlPanelEntityState(
        key=12, state=api.AlarmControlPanelState.ARMED_AWAY), "alarm", {"alarm": "armed_away"}),
    (lambda: api.MediaPlayerEntityState(key=13, state=api.MediaPlayerState.PLAYING, volume=0.35),
     "speaker", {"speaker": "playing", "speakerVolume": 35}),
    (lambda: api.TextState(key=14, state="Hello"), "message", {"message": "Hello"}),
    (lambda: api.UpdateState(key=16, current_version="2026.11.2", latest_version="2026.12.0"),
     "firmware", {"firmware": "Version 2026.12.0 is available (running 2026.11.2)",
                  "firmwareAvailable": True}),
    (lambda: api.UpdateState(key=16, current_version="2026.12.0", latest_version="2026.12.0"),
     "firmware", {"firmware": "Up to date (2026.12.0)", "firmwareAvailable": False}),
    (lambda: api.UpdateState(key=16, in_progress=True, has_progress=True, progress=40.0,
                             current_version="1", latest_version="2"),
     "firmware", {"firmware": "Installing, 40% done"}),
    (lambda: api.DateState(key=17, year=2026, month=12, day=25), "holiday",
     {"holiday": "2026-12-25"}),
    (lambda: api.TimeState(key=18, hour=7, minute=5, second=0), "wake", {"wake": "07:05:00"}),
])
def test_added_kind_states_reach_the_node_device(plugin, fake_device, indigo_stub,
                                                  state, sid, expected):
    em = plugin._build_entity_key_map(_added_kind_entities(), None)
    dev = _node_dev(plugin, fake_device, indigo_stub, "esphomeNode", em)
    plugin.nodes_by_mac[MAC] = dev
    plugin._on_entity_state(MAC, state())
    for k, v in expected.items():
        assert dev.states[k] == v, k


def test_datetime_state_is_local_wall_clock(plugin, fake_device, indigo_stub, plugin_mod):
    em = plugin._build_entity_key_map(_added_kind_entities(), None)
    dev = _node_dev(plugin, fake_device, indigo_stub, "esphomeNode", em)
    plugin.nodes_by_mac[MAC] = dev
    from datetime import datetime
    epoch = int(datetime(2026, 12, 25, 7, 30).timestamp())
    plugin._on_entity_state(MAC, api.DateTimeState(key=19, epoch_seconds=epoch))
    assert dev.states["nextRun"] == "2026-12-25 07:30:00"


def test_a_missing_text_state_is_not_written(plugin, fake_device, indigo_stub):
    em = plugin._build_entity_key_map(_added_kind_entities(), None)
    dev = _node_dev(plugin, fake_device, indigo_stub, "esphomeNode", em)
    plugin.nodes_by_mac[MAC] = dev
    plugin._on_entity_state(MAC, api.TextState(key=14, state="", missing_state=True))
    assert "message" not in dev.states


# -- entity devices ---------------------------------------------------------------

def _four_relay_board():
    return [api.SwitchInfo(key=k, object_id=f"relay_{k}", name=f"Relay {k}") for k in (1, 2, 3, 4)] + [
        api.SwitchInfo(key=9, object_id="restart", name="Restart", entity_category=1),
        api.SensorInfo(key=20, object_id="rssi", name="WiFi Signal", entity_category=2),
    ]


def test_every_further_relay_gets_a_device(plugin, fake_device, indigo_stub, create_devices):
    entities = _four_relay_board()
    node = _node_dev(plugin, fake_device, indigo_stub)
    made = plugin._ensure_entity_devices(MAC, node, entities)
    assert made == 3                                   # relays 2, 3, 4; relay 1 is the node
    names = sorted(d.name for d in create_devices)
    assert names == ["Board - Relay 2", "Board - Relay 3", "Board - Relay 4"]
    for dev in create_devices:
        assert dev.deviceTypeId == "esphomeEntitySwitch"
        assert dev.create_kwargs["groupWithDevice"] == 500
        assert dev.create_kwargs["folder"] == 77
        assert dev.pluginProps["nodeMac"] == MAC
        assert "_" not in dev.address                  # never looks like a pre-0.4.0 device
    assert json.loads(indigo_stub.devices[500].pluginProps["entityDevicesMade"]) == [2, 3, 4]


def test_a_config_entity_gets_no_device(plugin, fake_device, indigo_stub, create_devices):
    plugin._ensure_entity_devices(MAC, _node_dev(plugin, fake_device, indigo_stub),
                                  _four_relay_board())
    assert all("Restart" not in d.name for d in create_devices)


def test_a_meters_status_light_gets_no_device(plugin, fake_device, indigo_stub, create_devices):
    entities = [api.LightInfo(key=1, object_id="led", name="Status LED"),
                api.SensorInfo(key=2, object_id="power", name="Power", device_class="power")]
    node = _node_dev(plugin, fake_device, indigo_stub, "esphomeSensor")
    assert plugin._ensure_entity_devices(MAC, node, entities) == 0


def test_the_added_kinds_get_devices(plugin, fake_device, indigo_stub, create_devices):
    node = _node_dev(plugin, fake_device, indigo_stub)
    plugin._ensure_entity_devices(MAC, node, _added_kind_entities())
    types = {d.deviceTypeId for d in create_devices}
    assert types == {"esphomeEntityValve", "esphomeEntitySiren",
                     "esphomeEntityAlarmPanel", "esphomeEntityMediaPlayer"}
    siren = next(d for d in create_devices if d.deviceTypeId == "esphomeEntitySiren")
    assert siren.pluginProps["tones"] == "beep, wail"
    assert siren.pluginProps["supportsVolume"] is True


def test_creating_an_unproven_device_asks_for_a_report(plugin, fake_device, indigo_stub,
                                                      create_devices):
    plugin._ensure_entity_devices(MAC, _node_dev(plugin, fake_device, indigo_stub),
                                  _added_kind_entities())
    lines = [r.getMessage() for r in plugin.log_records]
    asks = [line for line in lines if "not yet been proven on real hardware" in line]
    assert len(asks) == len(create_devices) == 4


def test_a_deleted_entity_device_is_not_made_again(plugin, fake_device, indigo_stub,
                                                    create_devices):
    node = _node_dev(plugin, fake_device, indigo_stub)
    plugin._ensure_entity_devices(MAC, node, _four_relay_board())
    gone = create_devices[0]
    del indigo_stub.devices[gone.id]                   # the user deletes it
    create_devices.clear()
    assert plugin._ensure_entity_devices(MAC, indigo_stub.devices[500], _four_relay_board()) == 0
    # ...until the menu item asks for every control again
    plugin._remake_entity_devices.add(MAC)
    assert plugin._ensure_entity_devices(MAC, indigo_stub.devices[500], _four_relay_board()) == 1


def test_a_disabled_entity_device_is_left_alone(plugin, fake_device, indigo_stub, create_devices):
    node = _node_dev(plugin, fake_device, indigo_stub)
    plugin._ensure_entity_devices(MAC, node, _four_relay_board())
    create_devices[0].enabled = False
    create_devices.clear()
    plugin.entity_devs.clear()
    plugin._ensure_entity_devices(MAC, indigo_stub.devices[500], _four_relay_board())
    assert create_devices == []
    assert len(plugin.entity_devs) == 2


def test_a_host_without_grouping_still_gets_the_device(plugin, fake_device, indigo_stub,
                                                      create_devices):
    real = indigo_stub.device.create.side_effect

    def _no_group(**kwargs):
        if "groupWithDevice" in kwargs:
            raise TypeError("unexpected keyword argument 'groupWithDevice'")
        return real(**kwargs)

    indigo_stub.device.create.side_effect = _no_group
    plugin._ensure_entity_devices(MAC, _node_dev(plugin, fake_device, indigo_stub),
                                  _four_relay_board())
    assert len(create_devices) == 3


def test_entity_devices_are_not_node_devices_or_legacy(plugin, fake_device, indigo_stub,
                                                       create_devices):
    node = _node_dev(plugin, fake_device, indigo_stub)
    plugin._ensure_entity_devices(MAC, node, _four_relay_board())
    plugin.nodes_by_mac.clear()
    assert plugin._find_node_device(MAC).id == 500
    for dev in create_devices:
        assert not plugin._is_legacy_device(dev)


def test_a_state_reaches_the_entity_device(plugin, fake_device, indigo_stub, create_devices):
    entities = _four_relay_board()
    node = _node_dev(plugin, fake_device, indigo_stub,
                     em=plugin._build_entity_key_map(entities, entities[0]))
    plugin.nodes_by_mac[MAC] = node
    plugin._ensure_entity_devices(MAC, node, entities)
    plugin._on_entity_state(MAC, api.SwitchState(key=3, state=True))
    relay3 = next(d for d in create_devices if d.pluginProps["entityKey"] == "3")
    assert relay3.states["onOffState"] is True
    assert indigo_stub.devices[500].states["relay3"] is True     # the node keeps its state too


def test_device_start_comm_registers_an_entity_device(plugin, fake_device, indigo_stub):
    dev = fake_device(dev_id=900, address=f"{MAC}-7", device_type_id="esphomeEntitySwitch",
                      props={"nodeMac": MAC, "entityKey": "7"})
    indigo_stub.devices[900] = dev
    plugin.deviceStartComm(dev)
    assert plugin.entity_devs[(MAC, 7)] == 900
    assert dev.states["connected"] is False
    assert MAC not in plugin.nodes_by_mac                          # never taken for the node
    plugin.deviceStopComm(dev)
    assert (MAC, 7) not in plugin.entity_devs


def test_entity_devices_follow_the_node_connection(plugin, fake_device, indigo_stub):
    dev = fake_device(dev_id=900, address=f"{MAC}-7", device_type_id="esphomeEntitySwitch",
                      props={"nodeMac": MAC, "entityKey": "7"}, states={"connected": False})
    indigo_stub.devices[900] = dev
    plugin.entity_devs[(MAC, 7)] = 900
    plugin._set_entity_devices_connected(MAC, True)
    assert dev.states["connected"] is True
    plugin._update_node_status(MAC, connected=False, status="Bad key")
    assert dev.states["connected"] is False


# -- controlling entity devices ------------------------------------------------------

def _entity_dev(fake_device, indigo_stub, type_id, key, props=None, on=False, brightness=0):
    p = {"nodeMac": MAC, "entityKey": str(key)}
    p.update(props or {})
    dev = fake_device(dev_id=800 + key, name=f"Entity {key}", address=f"{MAC}-{key}",
                      device_type_id=type_id, props=p)
    dev.onState = on
    dev.brightness = brightness
    indigo_stub.devices[dev.id] = dev
    return dev


def _act(indigo_stub, name, value=None):
    return SimpleNamespace(deviceAction=getattr(indigo_stub.kDeviceAction, name),
                           actionValue=value)


def test_turning_on_a_second_relay_sends_its_own_key(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntitySwitch", 3)
    plugin.actionControlDevice(_act(indigo_stub, "TurnOn"), dev)
    client.switch_command.assert_called_once_with(key=3, state=True)


def test_a_second_light_dims_by_its_own_key(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntityLight", 4)
    plugin.actionControlDevice(_act(indigo_stub, "SetBrightness", 30), dev)
    client.light_command.assert_called_once_with(key=4, state=True, brightness=0.3)


def test_a_valve_opens_part_way(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntityValve", 10,
                      props={"supportsPosition": True})
    plugin.actionControlDevice(_act(indigo_stub, "SetBrightness", 40), dev)
    client.valve_command.assert_called_once_with(key=10, position=0.4)


def test_an_open_close_valve_refuses_a_part_way_position(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntityValve", 10,
                      props={"supportsPosition": False})
    plugin.actionControlDevice(_act(indigo_stub, "SetBrightness", 40), dev)
    client.valve_command.assert_not_called()
    plugin.actionControlDevice(_act(indigo_stub, "TurnOff"), dev)
    client.valve_command.assert_called_once_with(key=10, position=0.0)


def test_a_siren_sounds_and_stops(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntitySiren", 11)
    plugin.actionControlDevice(_act(indigo_stub, "TurnOn"), dev)
    client.siren_command.assert_called_with(key=11, state=True)
    dev.onState = True
    plugin.actionControlDevice(_act(indigo_stub, "Toggle"), dev)
    client.siren_command.assert_called_with(key=11, state=False)


def test_a_media_player_plays_and_pauses(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntityMediaPlayer", 13,
                      props={"supportsPause": True})
    plugin.actionControlDevice(_act(indigo_stub, "TurnOn"), dev)
    client.media_player_command.assert_called_with(key=13, command=api.MediaPlayerCommand.PLAY)
    plugin.actionControlDevice(_act(indigo_stub, "TurnOff"), dev)
    client.media_player_command.assert_called_with(key=13, command=api.MediaPlayerCommand.PAUSE)


def test_a_second_climate_takes_a_setpoint(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntityClimate", 30)
    action = SimpleNamespace(thermostatAction=indigo_stub.kThermostatAction.SetHeatSetpoint,
                             actionValue=21.5)
    plugin.actionControlThermostat(action, dev)
    client.climate_command.assert_called_once_with(key=30, target_temperature=21.5)


def test_valve_siren_alarm_and_media_states_reach_their_devices(plugin, fake_device, indigo_stub):
    valve = _entity_dev(fake_device, indigo_stub, "esphomeEntityValve", 10)
    alarm = _entity_dev(fake_device, indigo_stub, "esphomeEntityAlarmPanel", 12)
    media = _entity_dev(fake_device, indigo_stub, "esphomeEntityMediaPlayer", 13)
    for d in (valve, alarm, media):
        plugin.entity_devs[(MAC, int(d.pluginProps["entityKey"]))] = d.id
    plugin._on_entity_state(MAC, api.ValveState(key=10, position=0.5, current_operation=1))
    plugin._on_entity_state(MAC, api.AlarmControlPanelEntityState(
        key=12, state=api.AlarmControlPanelState.TRIGGERED))
    plugin._on_entity_state(MAC, api.MediaPlayerEntityState(
        key=13, state=api.MediaPlayerState.PAUSED, volume=0.2, muted=True))
    assert (valve.states["onOffState"], valve.states["brightnessLevel"],
            valve.states["currentOperation"]) == (True, 50, "opening")
    assert (alarm.states["alarmState"], alarm.states["armed"], alarm.states["triggered"]) == \
        ("triggered", False, True)
    assert (media.states["onOffState"], media.states["playerState"], media.states["volume"],
            media.states["muted"]) == (False, "paused", 20, True)


def test_status_request_on_an_entity_device_replays_only_its_entity(plugin, fake_device,
                                                                    indigo_stub):
    _connect(plugin)
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntitySwitch", 3)
    other = _entity_dev(fake_device, indigo_stub, "esphomeEntitySwitch", 4)
    plugin.entity_devs[(MAC, 3)] = dev.id
    plugin.entity_devs[(MAC, 4)] = other.id
    plugin.connections[MAC]["states"] = {("switch", 3, 0): api.SwitchState(key=3, state=True),
                                         ("switch", 4, 0): api.SwitchState(key=4, state=True)}
    plugin.actionControlDevice(_act(indigo_stub, "RequestStatus"), dev)
    assert dev.states.get("onOffState") is True
    assert "onOffState" not in other.states


# -- the command table and the new actions ---------------------------------------

@pytest.mark.parametrize("kind,op,props,expected", [
    ("switch", "on", {}, ("switch_command", {"key": 5, "state": True})),
    ("switch", "stop", {}, None),
    ("cover", "stop", {"supportsStop": True}, ("cover_command", {"key": 5, "stop": True})),
    ("cover", "stop", {"supportsStop": False}, None),
    ("valve", "on", {}, ("valve_command", {"key": 5, "position": 1.0})),
    ("valve", ("level", 100), {}, ("valve_command", {"key": 5, "position": 1.0})),
    ("fan", ("level", 50), {"speedLevels": "4"},
     ("fan_command", {"key": 5, "state": True, "speed_level": 2})),
    ("light", "off", {}, ("light_command", {"key": 5, "state": False, "brightness": 0.0})),
    ("media", ("level", 25), {}, ("media_player_command", {"key": 5, "volume": 0.25})),
    ("media", "off", {"supportsPause": False},
     ("media_player_command", {"key": 5, "command": "STOP"})),
    ("siren", ("level", 5), {}, None),
])
def test_entity_command_table(plugin_mod, kind, op, props, expected):
    got = plugin_mod.entity_command(kind, 5, op, props)
    if expected and "command" in expected[1] and isinstance(expected[1]["command"], str):
        expected = (expected[0], dict(expected[1],
                                      command=api.MediaPlayerCommand[expected[1]["command"]]))
    assert got == expected


def test_control_an_entity_reaches_a_settings_switch(plugin, fake_device, indigo_stub):
    """A config entity has no device; the node's Control an Entity action still drives it."""
    entities = _four_relay_board()
    em = plugin._build_entity_key_map(entities, entities[0])
    node = _node_dev(plugin, fake_device, indigo_stub, em=em)
    client = _connect(plugin)
    sid = next(k for k, v in em.items() if v["name"] == "Restart")
    plugin.actionControlEntity(SimpleNamespace(props={"entityStateId": sid, "operation": "on"}), node)
    client.switch_command.assert_called_once_with(key=9, state=True)


def test_control_an_entity_toggles_from_the_node_state(plugin, fake_device, indigo_stub):
    entities = _four_relay_board()
    em = plugin._build_entity_key_map(entities, entities[0])
    node = _node_dev(plugin, fake_device, indigo_stub, em=em)
    node.states["relay2"] = True
    client = _connect(plugin)
    plugin.actionControlEntity(SimpleNamespace(props={"entityStateId": "relay2",
                                                      "operation": "toggle"}), node)
    client.switch_command.assert_called_once_with(key=2, state=False)


def test_control_an_entity_refuses_while_offline(plugin, fake_device, indigo_stub):
    entities = _four_relay_board()
    node = _node_dev(plugin, fake_device, indigo_stub,
                     em=plugin._build_entity_key_map(entities, entities[0]))
    plugin.async_loop = RunNowLoop()
    plugin.actionControlEntity(SimpleNamespace(props={"entityStateId": "relay2",
                                                      "operation": "on"}), node)
    assert any("not connected" in r.getMessage() for r in plugin.log_records)


def test_stop_reaches_a_cover_entity_device(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntityCover", 6, props={"supportsStop": True})
    plugin.actionStop(SimpleNamespace(props={}), dev)
    client.cover_command.assert_called_once_with(key=6, stop=True)


def _node_with_added(plugin, fake_device, indigo_stub):
    em = plugin._build_entity_key_map(_added_kind_entities(), None)
    return _node_dev(plugin, fake_device, indigo_stub, "esphomeNode", em)


def test_set_text(plugin, fake_device, indigo_stub):
    node = _node_with_added(plugin, fake_device, indigo_stub)
    client = _connect(plugin)
    plugin.actionSetTextValue(SimpleNamespace(props={"entityStateId": "message",
                                                     "value": "Hello"}), node)
    client.text_command.assert_called_once_with(key=14, state="Hello")
    plugin.actionSetTextValue(SimpleNamespace(props={"entityStateId": "message",
                                                     "value": "x" * 21}), node)
    assert client.text_command.call_count == 1         # too long: refused


@pytest.mark.parametrize("sid,value,method,kwargs", [
    ("holiday", "2026-12-25", "date_command", {"key": 17, "year": 2026, "month": 12, "day": 25}),
    ("wake", "07:30", "time_command", {"key": 18, "hour": 7, "minute": 30, "second": 0}),
])
def test_set_date_or_time(plugin, fake_device, indigo_stub, sid, value, method, kwargs):
    node = _node_with_added(plugin, fake_device, indigo_stub)
    client = _connect(plugin)
    plugin.actionSetDateTimeValue(SimpleNamespace(props={"entityStateId": sid, "value": value}), node)
    getattr(client, method).assert_called_once_with(**kwargs)


def test_set_datetime_sends_utc_seconds(plugin, fake_device, indigo_stub):
    from datetime import datetime
    node = _node_with_added(plugin, fake_device, indigo_stub)
    client = _connect(plugin)
    plugin.actionSetDateTimeValue(SimpleNamespace(props={"entityStateId": "nextRun",
                                                         "value": "2026-12-25 07:30"}), node)
    client.datetime_command.assert_called_once_with(
        key=19, epoch_seconds=int(datetime(2026, 12, 25, 7, 30).timestamp()))


def test_install_update(plugin, fake_device, indigo_stub):
    node = _node_with_added(plugin, fake_device, indigo_stub)
    client = _connect(plugin)
    plugin.actionUpdateEntity(SimpleNamespace(props={"entityStateId": "firmware",
                                                     "command": "install"}), node)
    client.update_command.assert_called_once_with(key=16, command=api.UpdateCommand.INSTALL)


def test_sound_siren_with_tone_volume_and_duration(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntitySiren", 11)
    plugin.actionSoundSiren(SimpleNamespace(props={"tone": "wail", "volume": "60",
                                                   "duration": "5"}), dev)
    client.siren_command.assert_called_once_with(key=11, state=True, tone="wail",
                                                 volume=0.6, duration=5)


def test_alarm_panel_arms_with_a_code(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntityAlarmPanel", 12)
    plugin.actionAlarmCommand(SimpleNamespace(props={"command": "arm_away", "code": "1234"}), dev)
    client.alarm_control_panel_command.assert_called_once_with(
        key=12, command=api.AlarmControlPanelCommand.ARM_AWAY, code="1234")


def test_media_player_volume_and_url(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntityMediaPlayer", 13)
    plugin.actionMediaPlayerCommand(SimpleNamespace(props={"command": "set_volume",
                                                           "volume": "30"}), dev)
    client.media_player_command.assert_called_with(key=13, volume=0.3)
    plugin.actionMediaPlayerCommand(SimpleNamespace(props={
        "command": "play_url", "mediaUrl": "http://example.invalid/chime.mp3",
        "announcement": True}), dev)
    client.media_player_command.assert_called_with(
        key=13, media_url="http://example.invalid/chime.mp3", announcement=True)


@pytest.mark.parametrize("kind,text", [("date", "25/12/2026"), ("time", "7.30"),
                                       ("datetime", "2026-12-25")])
def test_bad_date_or_time_is_explained(plugin_mod, kind, text):
    with pytest.raises(ValueError, match="Enter a"):
        plugin_mod.parse_entity_date_time(kind, text)


def test_validate_date_time_action(plugin, fake_device, indigo_stub):
    node = _node_with_added(plugin, fake_device, indigo_stub)
    ok = plugin.validateActionConfigUi({"entityStateId": "wake", "value": "07:30"},
                                       "setDateTimeValue", node.id)
    assert ok[0] is True
    bad = plugin.validateActionConfigUi({"entityStateId": "wake", "value": "half seven"},
                                        "setDateTimeValue", node.id)
    assert bad[0] is False and "HH:MM" in bad[2]["value"]


def test_library_enums_still_match(plugin_mod):
    """The plugin keeps a few library numbers so its helpers work where the
    library is stubbed; pin them to the library."""
    assert plugin_mod.ESP_LOG_ERROR == api.LogLevel.LOG_LEVEL_ERROR
    assert plugin_mod.ESP_LOG_WARN == api.LogLevel.LOG_LEVEL_WARN
    assert plugin_mod.ESP_LOG_INFO == api.LogLevel.LOG_LEVEL_INFO
    assert plugin_mod.ESP_LOG_CONFIG == api.LogLevel.LOG_LEVEL_CONFIG
    assert plugin_mod.ESP_LOG_DEBUG == api.LogLevel.LOG_LEVEL_DEBUG
    for value, name in plugin_mod._ARG_TYPE_NAMES.items():
        assert plugin_mod.node_action_arg_type(api.UserServiceArgType(value)) == name
