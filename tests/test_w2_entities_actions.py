#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_w2_entities_actions.py
# Description: Tests for the entity, action, trigger and log fixes of the
#              17-12-2026 deep review (batch W2). Every fixture is built from
#              aioesphomeapi's own model classes (the 45.6.0 bundled with the
#              installed plugin), never from hand-made dicts.
# Author:      CliveS & Claude Opus 5.5
# Date:        17-12-2026
# Version:     1.0

from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
import xml.etree.ElementTree as ET

import pytest

api = pytest.importorskip("aioesphomeapi")

MAC = "AABBCC667788"   # stand-in, never a real MAC from the author's LAN
OTHER_MAC = "AABBCC112233"
SERVER_DIR = (Path(__file__).resolve().parent.parent / "ESPHomeBridge.indigoPlugin"
              / "Contents" / "Server Plugin")


class RunNowLoop:
    """Stands in for the plugin's asyncio loop: runs scheduled calls at once."""

    def __init__(self):
        self.later = []

    def is_running(self):
        return True

    def call_soon_threadsafe(self, fn, *args):
        fn(*args)

    def call_later(self, delay, fn, *args):
        self.later.append((delay, fn, args))


def _client():
    client = MagicMock()
    client._connection = SimpleNamespace(is_connected=True)
    return client


def _connect(plugin, mac=MAC, client=None, states=None):
    client = client or _client()
    plugin.connections[mac] = {"client": client, "info": object(), "entities": {},
                               # the cache is keyed (kind, key, sub-device) since 0.12.2
                               "states": {plugin._state_cache_key(st): st
                                          for st in (states or {}).values()},
                               "services": {}}
    plugin.async_loop = RunNowLoop()
    return client


def _commands(client):
    """Every *_command call the fake client received."""
    return [c for c in client.mock_calls if c[0].endswith("_command")]


def _node(plugin, fake_device, indigo_stub, type_id="esphomeSwitch", em=None, props=None,
          dev_id=500, mac=MAC):
    p = {"entityKeyMap": json.dumps(em or {})}
    p.update(props or {})
    dev = fake_device(dev_id=dev_id, name="Board", address=mac, device_type_id=type_id, props=p)
    dev.folderId = 77
    indigo_stub.devices[dev_id] = dev
    return dev


def _entity_dev(fake_device, indigo_stub, type_id, key, props=None, device_id=0, dev_id=None):
    p = {"nodeMac": MAC, "entityKey": str(key)}
    if device_id:
        p["deviceId"] = str(device_id)
    p.update(props or {})
    dev_id = dev_id or 800 + key + 100 * device_id
    addr = f"{MAC}-{key}" if not device_id else f"{MAC}-{key}-{device_id}"
    dev = fake_device(dev_id=dev_id, name=f"Entity {key}", address=addr,
                      device_type_id=type_id, props=p)
    indigo_stub.devices[dev.id] = dev
    return dev


def _act(indigo_stub, name, value=None, ns="kDeviceAction"):
    return SimpleNamespace(deviceAction=getattr(getattr(indigo_stub, ns), name),
                           actionValue=value)


@pytest.fixture
def create_devices(indigo_stub, fake_device):
    made = []

    def _create(**kwargs):
        dev_id = 1000 + len(made)
        dev = fake_device(dev_id=dev_id, name=kwargs["name"], address=kwargs["address"],
                          device_type_id=kwargs["deviceTypeId"], props=kwargs["props"])
        dev.folderId = kwargs.get("folder", 0)
        indigo_stub.devices[dev_id] = dev
        made.append(dev)
        return dev

    indigo_stub.device.create.reset_mock()
    indigo_stub.device.create.side_effect = _create
    yield made
    indigo_stub.device.create.side_effect = None
    indigo_stub.device.create.reset_mock()


def _warned(plugin, text):
    return any(r.levelno >= logging.WARNING and text in r.getMessage() for r in plugin.log_records)


# -- 10: ESPHome sub-devices ------------------------------------------------------

def test_10_entities_on_sub_devices_get_their_own_devices(plugin, fake_device, indigo_stub,
                                                         create_devices):
    # Two relays with the same key on two sub-devices (ESPHome 2025.7+ devices:).
    entities = [api.SwitchInfo(key=1, object_id="main", name="Main"),
                api.SwitchInfo(key=7, object_id="relay", name="Relay A", device_id=11),
                api.SwitchInfo(key=7, object_id="relay", name="Relay B", device_id=12)]
    node = _node(plugin, fake_device, indigo_stub)
    assert plugin._ensure_entity_devices(MAC, node, entities) == 2
    addrs = sorted(d.address for d in create_devices)
    assert addrs == [f"{MAC}-7-11", f"{MAC}-7-12"]
    assert {d.pluginProps["deviceId"] for d in create_devices} == {"11", "12"}
    assert set(plugin.entity_devs) == {(MAC, 7, 11), (MAC, 7, 12)}


def test_10_a_command_carries_the_sub_device_id(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntitySwitch", 7, device_id=11)
    plugin.actionControlDevice(_act(indigo_stub, "TurnOn"), dev)
    client.switch_command.assert_called_once_with(key=7, state=True, device_id=11)


def test_10_a_state_reaches_the_device_on_its_sub_device(plugin, fake_device, indigo_stub):
    _connect(plugin)
    a = _entity_dev(fake_device, indigo_stub, "esphomeEntitySwitch", 7, device_id=11)
    b = _entity_dev(fake_device, indigo_stub, "esphomeEntitySwitch", 7, device_id=12)
    plugin.entity_devs[(MAC, 7, 11)] = a.id
    plugin.entity_devs[(MAC, 7, 12)] = b.id
    plugin._on_entity_state(MAC, api.SwitchState(key=7, state=True, device_id=12))
    assert b.states.get("onOffState") is True
    assert "onOffState" not in a.states


def test_10_main_device_entities_keep_their_old_address(plugin, fake_device, indigo_stub,
                                                       create_devices):
    node = _node(plugin, fake_device, indigo_stub)
    plugin._ensure_entity_devices(MAC, node, [api.SwitchInfo(key=1, name="A"),
                                              api.SwitchInfo(key=2, name="B")])
    assert [d.address for d in create_devices] == [f"{MAC}-2"]
    assert "deviceId" not in create_devices[0].pluginProps
    assert json.loads(indigo_stub.devices[500].pluginProps["entityDevicesMade"]) == [2]


# -- 12: a new or re-enabled entity device shows the state now -------------------

def test_12_a_device_made_while_connected_shows_the_current_state(plugin, fake_device,
                                                                  indigo_stub, create_devices):
    client = _connect(plugin, states={2: api.SwitchState(key=2, state=True)})
    node = _node(plugin, fake_device, indigo_stub)
    plugin._ensure_entity_devices(MAC, node, [api.SwitchInfo(key=1, name="A"),
                                              api.SwitchInfo(key=2, name="B")])
    assert create_devices[0].states.get("onOffState") is True
    assert _commands(client) == []


def test_12_a_re_enabled_device_shows_the_current_state(plugin, fake_device, indigo_stub):
    client = _connect(plugin, states={3: api.SwitchState(key=3, state=True)})
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntitySwitch", 3)
    plugin.deviceStartComm(dev)
    assert dev.states.get("onOffState") is True
    assert _commands(client) == []


# -- 13: Turn On goes back to the last brightness -------------------------------

def _light(plugin, fake_device, indigo_stub):
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntityLight", 4)
    plugin.entity_devs[(MAC, 4)] = dev.id
    return dev


def test_13_turn_on_restores_the_last_level(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    dev = _light(plugin, fake_device, indigo_stub)
    plugin._on_entity_state(MAC, api.LightState(key=4, state=True, brightness=0.4))
    plugin._on_entity_state(MAC, api.LightState(key=4, state=False, brightness=0.4))
    assert dev.states["lastOnLevel"] == 40
    plugin.actionControlDevice(_act(indigo_stub, "TurnOn"), dev)
    client.light_command.assert_called_once_with(key=4, state=True, brightness=0.4)


def test_13_turn_on_with_no_remembered_level_sends_state_only(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    dev = _light(plugin, fake_device, indigo_stub)
    plugin.actionControlDevice(_act(indigo_stub, "TurnOn"), dev)
    client.light_command.assert_called_once_with(key=4, state=True)


def test_13_an_explicit_level_is_sent_exactly(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    dev = _light(plugin, fake_device, indigo_stub)
    dev.states["lastOnLevel"] = 40
    plugin.actionControlDevice(_act(indigo_stub, "SetBrightness", 70), dev)
    kwargs = client.light_command.call_args.kwargs
    assert kwargs["brightness"] == pytest.approx(0.7) and kwargs["state"] is True


# -- 14: saved actions follow their entity --------------------------------------

def _two_relays_map(plugin, first_key, second_key):
    entities = [api.SwitchInfo(key=1, object_id="main", name="Main"),
                api.SwitchInfo(key=first_key, object_id="a", name="Pump"),
                api.SwitchInfo(key=second_key, object_id="b", name="Heater")]
    return plugin._build_entity_key_map(entities, entities[0])


def test_14_a_saved_action_follows_its_entity_to_a_new_state_id(plugin, fake_device, indigo_stub):
    em = _two_relays_map(plugin, 2, 3)
    node = _node(plugin, fake_device, indigo_stub, em=em)
    sid = next(k for k, v in em.items() if v["name"] == "Pump")
    values = {"entityStateId": sid, "operation": "on"}
    ok = plugin.validateActionConfigUi(values, "controlEntity", node.id)
    assert ok[0] and values["entityKey"] == "2"
    # Firmware change: the two relays swap places in the entity list.
    em2 = {k: dict(v) for k, v in em.items()}
    pump = next(k for k, v in em2.items() if v["name"] == "Pump")
    heater = next(k for k, v in em2.items() if v["name"] == "Heater")
    em2[pump], em2[heater] = em[heater], em[pump]
    node.pluginProps["entityKeyMap"] = json.dumps(em2)
    client = _connect(plugin)
    plugin.actionControlEntity(SimpleNamespace(props=values), node)
    client.switch_command.assert_called_once_with(key=2, state=True)


def test_14_a_saved_action_whose_entity_has_gone_sends_nothing(plugin, fake_device, indigo_stub):
    em = _two_relays_map(plugin, 2, 3)
    node = _node(plugin, fake_device, indigo_stub, em=em)
    sid = next(k for k, v in em.items() if v["name"] == "Pump")
    values = {"entityStateId": sid, "operation": "on"}
    plugin.validateActionConfigUi(values, "controlEntity", node.id)
    node.pluginProps["entityKeyMap"] = json.dumps(_two_relays_map(plugin, 8, 3))
    client = _connect(plugin)
    plugin.actionControlEntity(SimpleNamespace(props=values), node)
    assert _commands(client) == []
    assert _warned(plugin, "no longer on the node")


def test_14_an_action_saved_before_0_12_still_goes_by_state_id(plugin, fake_device, indigo_stub):
    em = _two_relays_map(plugin, 2, 3)
    node = _node(plugin, fake_device, indigo_stub, em=em)
    sid = next(k for k, v in em.items() if v["name"] == "Heater")
    client = _connect(plugin)
    plugin.actionControlEntity(SimpleNamespace(props={"entityStateId": sid, "operation": "off"}),
                               node)
    client.switch_command.assert_called_once_with(key=3, state=False)


def test_14_an_event_trigger_follows_its_entity(plugin, fake_device, indigo_stub):
    entities = [api.SwitchInfo(key=1, name="Main"),
                api.EventInfo(key=15, object_id="bell", name="Bell", event_types=["single"])]
    em = plugin._build_entity_key_map(entities, entities[0])
    node = _node(plugin, fake_device, indigo_stub, em=em)
    sid = next(k for k, v in em.items() if v["kind"] == "event")
    values = {"nodeDeviceId": str(node.id), "entityStateId": sid, "eventType": ""}
    assert plugin.validateEventConfigUi(values, "nodeEventReceived", 0)[0]
    assert values["entityKey"] == "15" and values["nodeMac"] == MAC
    trig = SimpleNamespace(id=9, name="t", pluginTypeId="nodeEventReceived", pluginProps=values)
    plugin.event_triggers[9] = trig
    indigo_stub.trigger.execute.reset_mock()
    em2 = {"primary": em["primary"], "renamedBell": em[sid]}
    node.pluginProps["entityKeyMap"] = json.dumps(em2)
    plugin._fire_node_event(node, "renamedBell", "single")
    indigo_stub.trigger.execute.assert_called_once_with(trig)


# -- 15/47/48: triggers ----------------------------------------------------------

def _trig(tid, type_id, **props):
    return SimpleNamespace(id=tid, name=f"T{tid}", pluginTypeId=type_id, pluginProps=props)


def test_15_a_trigger_that_raises_does_not_stop_the_others(plugin, indigo_stub):
    t1, t2 = _trig(1, "deviceOffline"), _trig(2, "deviceOffline")
    plugin.event_triggers.update({1: t1, 2: t2})
    seen = []

    def _execute(trigger):
        seen.append(trigger.id)
        if trigger.id == 1:
            raise RuntimeError("trigger table changed")

    indigo_stub.trigger.execute.side_effect = _execute
    try:
        plugin._fire_event("deviceOffline", MAC)          # must not raise
    finally:
        indigo_stub.trigger.execute.side_effect = None
    assert seen == [1, 2]
    assert _warned(plugin, "could not be run")


def test_47_a_trigger_added_while_firing_does_not_break_the_loop(plugin, indigo_stub):
    plugin.event_triggers[1] = _trig(1, "deviceOnline")

    def _execute(trigger):
        plugin.triggerStartProcessing(_trig(99, "deviceOnline"))

    indigo_stub.trigger.execute.side_effect = _execute
    try:
        plugin._fire_event("deviceOnline", MAC)
    finally:
        indigo_stub.trigger.execute.side_effect = None
    assert 99 in plugin.event_triggers
    assert not any(r.levelno >= logging.ERROR for r in plugin.log_records)


@pytest.mark.parametrize("target,fires", [("", True), (MAC, True), ("aa:bb:cc:66:77:88", True),
                                          (OTHER_MAC, False)])
def test_48_online_and_offline_triggers_match_the_mac(plugin, indigo_stub, target, fires):
    for event in ("deviceOnline", "deviceOffline", "newDeviceDiscovered"):
        indigo_stub.trigger.execute.reset_mock()
        plugin.event_triggers.clear()
        plugin.triggerStartProcessing(_trig(5, event, targetAddress=target))
        plugin._fire_event(event, MAC)
        assert indigo_stub.trigger.execute.called is fires


def test_48_a_stopped_trigger_no_longer_fires(plugin, indigo_stub):
    t = _trig(5, "deviceOnline")
    plugin.triggerStartProcessing(t)
    plugin.triggerStopProcessing(t)
    indigo_stub.trigger.execute.reset_mock()
    plugin._fire_event("deviceOnline", MAC)
    assert not indigo_stub.trigger.execute.called


# -- 16/17: node dialog --------------------------------------------------------------

def test_16_a_node_mdns_cannot_see_is_dialled_at_its_typed_address(plugin, fake_device,
                                                                    indigo_stub):
    node = _node(plugin, fake_device, indigo_stub, props={"ip": "192.0.2.10", "port": "6054",
                                                          "hostname": "barn"})
    assert plugin._seed_address_from_props(MAC, node) is True
    assert plugin.discovered[MAC]["ip"] == "192.0.2.10"
    assert plugin.discovered[MAC]["port"] == 6054
    assert plugin.discovered[MAC]["source"] == "device"


def test_16_mdns_wins_over_the_typed_address(plugin, fake_device, indigo_stub):
    plugin.discovered[MAC] = {"ip": "192.0.2.20", "port": 6053}
    node = _node(plugin, fake_device, indigo_stub, props={"ip": "192.0.2.10"})
    assert plugin._seed_address_from_props(MAC, node) is False
    assert plugin.discovered[MAC]["ip"] == "192.0.2.20"


def test_16_a_bad_typed_port_falls_back_to_6053(plugin, fake_device, indigo_stub):
    node = _node(plugin, fake_device, indigo_stub, props={"ip": "192.0.2.10", "port": "lots"})
    plugin._seed_address_from_props(MAC, node)
    assert plugin.discovered[MAC]["port"] == 6053


def test_16_start_comm_waits_for_mdns_before_using_the_typed_address(plugin, fake_device,
                                                                      indigo_stub):
    plugin.async_loop = RunNowLoop()
    node = _node(plugin, fake_device, indigo_stub, props={"ip": "192.0.2.10"})
    plugin.deviceStartComm(node)
    assert MAC not in plugin.discovered
    assert plugin.async_loop.later and plugin.async_loop.later[0][0] == plugin.SEED_AFTER_SECONDS


@pytest.mark.parametrize("typed,stored", [("aa:bb:cc:66:77:88", MAC), ("AA-BB-CC-66-77-88", MAC),
                                          (MAC, MAC)])
def test_17_a_typed_mac_is_stored_in_the_plugins_form(plugin, typed, stored):
    values = {"address": typed, "port": "6053"}
    ok = plugin.validateDeviceConfigUi(values, "esphomeSwitch", 1)
    assert ok[0] and values["address"] == stored


@pytest.mark.parametrize("values,field", [({"address": "AABBCC", "port": "6053"}, "address"),
                                          ({"address": MAC, "port": "70000"}, "port"),
                                          ({"address": MAC, "port": "x"}, "port")])
def test_17_a_bad_mac_or_port_is_refused(plugin, values, field):
    ok = plugin.validateDeviceConfigUi(values, "esphomeSwitch", 1)
    assert ok[0] is False and field in ok[2]


def test_17_a_node_stored_with_colons_is_still_found(plugin, fake_device, indigo_stub):
    node = _node(plugin, fake_device, indigo_stub, mac="aa:bb:cc:66:77:88")
    plugin.deviceStartComm(node)
    assert plugin.nodes_by_mac.get(MAC) is node


# -- 36/55: status requests --------------------------------------------------------

def test_36_universal_status_request(plugin, fake_device, indigo_stub):
    em = {"primary": {"key": 5, "kind": "switch", "name": "Relay"}}
    node = _node(plugin, fake_device, indigo_stub, em=em)
    _connect(plugin, states={5: api.SwitchState(key=5, state=True)})
    plugin.actionControlUniversal(_act(indigo_stub, "RequestStatus", ns="kUniversalAction"), node)
    assert node.states.get("onOffState") is True


def _climate(plugin, fake_device, indigo_stub, props=None):
    em = {"primary": {"key": 6, "kind": "climate", "name": "AC"}}
    p = {"supportedFanModes": "AUTO,ON,LOW"}
    p.update(props or {})
    dev = _node(plugin, fake_device, indigo_stub, "esphomeClimate", em=em, props=p)
    dev.heatSetpoint = 0.0
    dev.coolSetpoint = 24.0
    return dev


def _tact(indigo_stub, name, value=None, mode=None):
    return SimpleNamespace(thermostatAction=getattr(indigo_stub.kThermostatAction, name),
                           actionValue=value, actionMode=mode)


def test_55_thermostat_status_request_refreshes(plugin, fake_device, indigo_stub):
    dev = _climate(plugin, fake_device, indigo_stub)
    _connect(plugin, states={6: api.ClimateState(key=6, current_temperature=19.5)})
    plugin.actionControlThermostat(_tact(indigo_stub, "RequestStatusAll"), dev)
    assert any("status refreshed" in r.getMessage() for r in plugin.log_records)


def test_55_a_zero_setpoint_is_a_real_setpoint(plugin, fake_device, indigo_stub):
    dev = _climate(plugin, fake_device, indigo_stub)
    client = _connect(plugin)
    plugin.actionControlThermostat(_tact(indigo_stub, "IncreaseHeatSetpoint", 1), dev)
    client.climate_command.assert_called_once_with(key=6, target_temperature=1.0)


# -- 37: fan mode ---------------------------------------------------------------------

def test_37_set_fan_mode_auto(plugin, fake_device, indigo_stub):
    dev = _climate(plugin, fake_device, indigo_stub)
    client = _connect(plugin)
    plugin.actionControlThermostat(_tact(indigo_stub, "SetFanMode",
                                         mode=indigo_stub.kFanMode.Auto), dev)
    client.climate_command.assert_called_once_with(key=6, fan_mode=api.ClimateFanMode.AUTO)


def test_37_an_unoffered_fan_mode_sends_nothing(plugin, fake_device, indigo_stub):
    dev = _climate(plugin, fake_device, indigo_stub, {"supportedFanModes": "LOW,HIGH"})
    client = _connect(plugin)
    plugin.actionControlThermostat(_tact(indigo_stub, "SetFanMode",
                                         mode=indigo_stub.kFanMode.AlwaysOn), dev)
    assert _commands(client) == []
    assert _warned(plugin, "does not offer fan mode")


def test_37_fan_mode_is_reported(plugin, fake_device, indigo_stub):
    dev = _climate(plugin, fake_device, indigo_stub, {"SupportsHvacFanMode": True})
    _connect(plugin)
    plugin._on_entity_state(MAC, api.ClimateState(key=6, fan_mode=api.ClimateFanMode.ON))
    assert dev.states["hvacFanMode"] == indigo_stub.kFanMode.AlwaysOn
    plugin._on_entity_state(MAC, api.ClimateState(key=6, fan_mode=api.ClimateFanMode.AUTO))
    assert dev.states["hvacFanMode"] == indigo_stub.kFanMode.Auto


def test_37_an_unhandled_thermostat_action_is_a_warning(plugin, fake_device, indigo_stub):
    dev = _climate(plugin, fake_device, indigo_stub)
    client = _connect(plugin)
    plugin.actionControlThermostat(_tact(indigo_stub, "SetHumidifySetpoint", 40), dev)
    assert _commands(client) == []
    assert _warned(plugin, "not handled")


# -- 38/59: duplicate devices --------------------------------------------------------

def test_38_a_duplicated_entity_device_is_kept_out(plugin, fake_device, indigo_stub):
    _connect(plugin)
    first = _entity_dev(fake_device, indigo_stub, "esphomeEntitySwitch", 3, dev_id=901)
    copy = _entity_dev(fake_device, indigo_stub, "esphomeEntitySwitch", 3, dev_id=902)
    plugin.deviceStartComm(first)
    plugin.deviceStartComm(copy)
    assert plugin.entity_devs[(MAC, 3)] == first.id
    assert copy.errorState == "duplicate"
    assert _warned(plugin, "controls the same entity")
    plugin.deviceStopComm(copy)                         # deleting the copy...
    assert plugin.entity_devs[(MAC, 3)] == first.id      # ...keeps the original mapped


def test_38_deleting_the_original_hands_over_to_the_copy(plugin, fake_device, indigo_stub):
    _connect(plugin, states={3: api.SwitchState(key=3, state=True)})
    first = _entity_dev(fake_device, indigo_stub, "esphomeEntitySwitch", 3, dev_id=901)
    copy = _entity_dev(fake_device, indigo_stub, "esphomeEntitySwitch", 3, dev_id=902)
    plugin.deviceStartComm(first)
    plugin.deviceStartComm(copy)
    del indigo_stub.devices[first.id]
    plugin.deviceStopComm(first)
    assert plugin.entity_devs[(MAC, 3)] == copy.id
    assert copy.errorState == ""
    assert copy.states.get("onOffState") is True


def test_59_a_duplicated_node_device_does_not_unmap_the_original(plugin, fake_device, indigo_stub):
    first = _node(plugin, fake_device, indigo_stub, dev_id=500)
    copy = _node(plugin, fake_device, indigo_stub, dev_id=501)
    plugin.deviceStartComm(first)
    plugin.deviceStartComm(copy)
    assert plugin.nodes_by_mac[MAC] is first and copy.errorState == "duplicate"
    plugin.deviceStopComm(copy)
    assert plugin.nodes_by_mac[MAC] is first


# -- 39/43/56/57: locks and the older actions ------------------------------------------

def test_39_set_number_works_from_an_entity_device(plugin, fake_device, indigo_stub):
    entities = [api.SwitchInfo(key=1, name="Main"),
                api.NumberInfo(key=8, object_id="limit", name="Limit", min_value=0,
                               max_value=50, step=1)]
    em = plugin._build_entity_key_map(entities, entities[0])
    _node(plugin, fake_device, indigo_stub, em=em)
    ent = _entity_dev(fake_device, indigo_stub, "esphomeEntitySwitch", 2)
    sid = next(k for k, v in em.items() if v["kind"] == "number")
    client = _connect(plugin)
    plugin.actionSetNumberValue(SimpleNamespace(props={"entityStateId": sid, "value": "12"}), ent)
    client.number_command.assert_called_once_with(key=8, state=12.0)


def _lock(fake_device, indigo_stub, **props):
    return _entity_dev(fake_device, indigo_stub, "esphomeEntityLock", 9, props=props)


def test_56_open_works_on_an_entity_lock(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    plugin.actionLockOpen(SimpleNamespace(props={}),
                          _lock(fake_device, indigo_stub, supportsOpen=True))
    client.lock_command.assert_called_once_with(key=9, command=api.LockCommand.OPEN)


def test_56_open_is_refused_on_a_lock_without_it(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    plugin.actionLockOpen(SimpleNamespace(props={}),
                          _lock(fake_device, indigo_stub, supportsOpen=False))
    assert _commands(client) == []


def test_43_a_code_is_sent_with_lock_with_a_code(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    plugin.actionLockWithCode(SimpleNamespace(props={"command": "unlock", "code": "1234"}),
                              _lock(fake_device, indigo_stub, requiresCode=True))
    client.lock_command.assert_called_once_with(key=9, command=api.LockCommand.UNLOCK,
                                                code="1234")


def test_43_turn_off_on_a_lock_that_needs_a_code_sends_nothing(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    plugin.actionControlDevice(_act(indigo_stub, "TurnOff"),
                               _lock(fake_device, indigo_stub, requiresCode=True))
    assert _commands(client) == []
    assert _warned(plugin, "Lock or Unlock With a Code")


def test_57_xml_offers_the_older_actions_only_where_they_work():
    root = ET.parse(SERVER_DIR / "Actions.xml").getroot()
    filters = {a.get("id"): a.get("deviceFilter") for a in root.iter("Action")}
    assert filters["lockOpen"] == "self.esphomeLock,self.esphomeEntityLock"
    assert "esphomeEntityValve" in filters["stopMotion"]
    assert filters["lockWithCode"] == "self.esphomeLock,self.esphomeEntityLock"


# -- 40/45: toggle from what the device last said ----------------------------------------

def test_40_toggle_a_paused_media_player_plays_it(plugin, fake_device, indigo_stub):
    entities = [api.SwitchInfo(key=1, name="Main"),
                api.MediaPlayerInfo(key=13, object_id="speaker", name="Speaker",
                                    supports_pause=True)]
    em = plugin._build_entity_key_map(entities, entities[0])
    node = _node(plugin, fake_device, indigo_stub, em=em)
    sid = next(k for k, v in em.items() if v["kind"] == "media")
    client = _connect(plugin, states={13: api.MediaPlayerEntityState(
        key=13, state=api.MediaPlayerState.PAUSED)})
    node.states[sid] = "paused"
    plugin.actionControlEntity(SimpleNamespace(props={"entityStateId": sid,
                                                      "operation": "toggle"}), node)
    client.media_player_command.assert_called_once_with(key=13,
                                                        command=api.MediaPlayerCommand.PLAY)


def test_45_toggle_follows_the_device_not_a_stale_indigo_state(plugin, fake_device, indigo_stub):
    client = _connect(plugin, states={3: api.SwitchState(key=3, state=False)})
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntitySwitch", 3)
    dev.onState = True                                  # Indigo has not caught up
    plugin.actionControlDevice(_act(indigo_stub, "Toggle"), dev)
    client.switch_command.assert_called_once_with(key=3, state=True)


def test_45_toggle_of_a_jammed_lock_sends_nothing(plugin, fake_device, indigo_stub):
    client = _connect(plugin, states={9: api.LockEntityState(key=9, state=api.LockState.JAMMED)})
    plugin.actionControlDevice(_act(indigo_stub, "Toggle"), _lock(fake_device, indigo_stub))
    assert _commands(client) == []


# -- 41: numbers that are not numbers ---------------------------------------------------

@pytest.mark.parametrize("raw", ["nan", "inf", "-inf", "1e400", "", "abc"])
def test_41_finite_float_refuses(plugin_mod, raw):
    assert plugin_mod.finite_float(raw) is None


def test_41_finite_float_refuses_a_huge_integer(plugin_mod):
    assert plugin_mod.finite_float(10 ** 400) is None


@pytest.mark.parametrize("level", ["nan", "inf"])
def test_41_control_an_entity_refuses_a_level_that_is_not_a_number(plugin, fake_device,
                                                                     indigo_stub, level):
    entities = [api.SwitchInfo(key=1, name="Main"),
                api.LightInfo(key=4, object_id="lamp", name="Lamp")]
    em = plugin._build_entity_key_map(entities, entities[0])
    node = _node(plugin, fake_device, indigo_stub, em=em)
    sid = next(k for k, v in em.items() if v["kind"] == "light")
    client = _connect(plugin)
    plugin.actionControlEntity(SimpleNamespace(props={"entityStateId": sid, "operation": "level",
                                                      "level": level}), node)
    assert _commands(client) == []


@pytest.mark.parametrize("value", ["nan", "inf", "60"])
def test_41_set_number_refuses_nan_inf_and_out_of_range(plugin, fake_device, indigo_stub, value):
    entities = [api.SwitchInfo(key=1, name="Main"),
                api.NumberInfo(key=8, object_id="limit", name="Limit", min_value=0,
                               max_value=50, step=1)]
    em = plugin._build_entity_key_map(entities, entities[0])
    node = _node(plugin, fake_device, indigo_stub, em=em)
    sid = next(k for k, v in em.items() if v["kind"] == "number")
    client = _connect(plugin)
    plugin.actionSetNumberValue(SimpleNamespace(props={"entityStateId": sid, "value": value}), node)
    assert _commands(client) == []


def test_41_a_thermostat_setpoint_of_inf_sends_nothing(plugin, fake_device, indigo_stub):
    dev = _climate(plugin, fake_device, indigo_stub)
    client = _connect(plugin)
    plugin.actionControlThermostat(_tact(indigo_stub, "SetHeatSetpoint", math.inf), dev)
    assert _commands(client) == []


def test_41_a_dimmer_level_of_nan_sends_nothing(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    dev = _light(plugin, fake_device, indigo_stub)
    plugin.actionControlDevice(_act(indigo_stub, "SetBrightness", math.nan), dev)
    assert _commands(client) == []


# -- 42/54: live connection checks ---------------------------------------------------

def test_54_thermostat_refuses_while_offline(plugin, fake_device, indigo_stub):
    dev = _climate(plugin, fake_device, indigo_stub)
    plugin.async_loop = RunNowLoop()
    plugin.actionControlThermostat(_tact(indigo_stub, "SetHeatSetpoint", 21), dev)
    assert _warned(plugin, "not connected")


def test_42_a_relay_refuses_while_offline(plugin, fake_device, indigo_stub):
    em = {"primary": {"key": 5, "kind": "switch", "name": "Relay"}}
    node = _node(plugin, fake_device, indigo_stub, em=em)
    client = _client()
    plugin.connections[MAC] = {"client": client}        # client left over, not connected
    plugin.async_loop = RunNowLoop()
    plugin.actionControlDevice(_act(indigo_stub, "TurnOn"), node)
    assert _commands(client) == []
    assert _warned(plugin, "not connected")


def test_42_a_command_is_not_sent_without_the_connection_thread(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    plugin.async_loop = None
    plugin.actionControlDevice(_act(indigo_stub, "TurnOn"),
                               _entity_dev(fake_device, indigo_stub, "esphomeEntitySwitch", 3))
    assert _commands(client) == []


# -- 44: name clashes ---------------------------------------------------------------------

def test_44_a_taken_name_is_tried_again_with_the_kind(plugin, fake_device, indigo_stub,
                                                     create_devices):
    real = indigo_stub.device.create.side_effect
    taken = {"Board - B"}

    def _create(**kwargs):
        if kwargs["name"] in taken:
            raise ValueError("NameNotUniqueError")
        return real(**kwargs)

    indigo_stub.device.create.side_effect = _create
    node = _node(plugin, fake_device, indigo_stub)
    plugin._ensure_entity_devices(MAC, node, [api.SwitchInfo(key=1, name="A"),
                                              api.SwitchInfo(key=2, name="B")])
    assert [d.name for d in create_devices] == ["Board - B (switch)"]


def test_44_a_failure_is_logged_once_per_run(plugin, fake_device, indigo_stub, create_devices):
    indigo_stub.device.create.side_effect = ValueError("NameNotUniqueError")
    node = _node(plugin, fake_device, indigo_stub)
    for _ in range(3):
        plugin._ensure_entity_devices(MAC, node, [api.SwitchInfo(key=1, name="A"),
                                                  api.SwitchInfo(key=2, name="B")])
    errors = [r for r in plugin.log_records if r.levelno >= logging.ERROR]
    assert len(errors) == 1 and not errors[0].exc_info


# -- 46: update entity --------------------------------------------------------------------

def _update_node(plugin, fake_device, indigo_stub):
    entities = [api.SwitchInfo(key=1, name="Main"),
                api.UpdateInfo(key=16, object_id="firmware", name="Firmware")]
    em = plugin._build_entity_key_map(entities, entities[0])
    node = _node(plugin, fake_device, indigo_stub, em=em)
    return node, next(k for k, v in em.items() if v["kind"] == "update")


def test_46_an_unknown_update_command_sends_nothing(plugin, fake_device, indigo_stub):
    node, sid = _update_node(plugin, fake_device, indigo_stub)
    client = _connect(plugin)
    plugin.actionUpdateEntity(SimpleNamespace(props={"entityStateId": sid, "command": "chek"}), node)
    assert _commands(client) == []


def test_46_check_sends_check(plugin, fake_device, indigo_stub):
    node, sid = _update_node(plugin, fake_device, indigo_stub)
    client = _connect(plugin)
    plugin.actionUpdateEntity(SimpleNamespace(props={"entityStateId": sid, "command": "check"}),
                              node)
    client.update_command.assert_called_once_with(key=16, command=api.UpdateCommand.CHECK)


# -- 49: nothing sends a command by itself ------------------------------------------------

def test_49_state_handling_and_device_start_send_no_command(plugin, fake_device, indigo_stub,
                                                           create_devices):
    """Covers the plugin's own state paths: a reading arriving, a replay, a
    status request, device start for node and entity devices, the menu's
    remake, a node call and a node log line. The connect loop itself is
    covered by W1's tests, not here."""
    entities = [api.SwitchInfo(key=1, name="Freezer"), api.SwitchInfo(key=2, name="Spare"),
                api.LightInfo(key=4, name="LED"), api.LockInfo(key=9, name="Lock")]
    em = plugin._build_entity_key_map(entities, entities[0])
    node = _node(plugin, fake_device, indigo_stub, em=em)
    states = {1: api.SwitchState(key=1, state=False), 2: api.SwitchState(key=2, state=True),
              4: api.LightState(key=4, state=True, brightness=0.3),
              9: api.LockEntityState(key=9, state=api.LockState.UNLOCKED)}
    client = _connect(plugin, states=states)
    plugin.deviceStartComm(node)
    plugin._ensure_entity_devices(MAC, node, entities)
    for dev in list(create_devices):
        plugin.deviceStartComm(dev)
    for state in states.values():
        plugin._on_entity_state(MAC, state)
    plugin._replay_cached_states(MAC, node.name)
    plugin._request_status(node)
    plugin._remake_entity_devices.add(MAC)
    plugin._ensure_entity_devices(MAC, node, entities)
    plugin._on_node_call(MAC, api.HomeassistantServiceCall(service="esphome.x", is_event=True))
    plugin._on_node_log("Board", SimpleNamespace(level=2, message=b"[W][x]: y"))
    assert _commands(client) == []
    assert not [c for c in client.mock_calls if "execute_service" in c[0]]


# -- 50/51/52: trigger dialogs ---------------------------------------------------------

@pytest.mark.parametrize("typed,ok,stored", [("", True, ""), ("aa:bb:cc:66:77:88", True, MAC),
                                             ("garage", False, None), ("AABBCC66778", False, None)])
def test_50_online_trigger_mac_is_checked(plugin, typed, ok, stored):
    values = {"targetAddress": typed}
    result = plugin.validateEventConfigUi(values, "deviceOnline", 0)
    assert result[0] is ok
    if ok:
        assert values["targetAddress"] == stored


def test_51_changing_the_node_clears_the_entity(plugin):
    values = plugin.triggerNodeChanged({"nodeDeviceId": "5", "entityStateId": "button1"},
                                       "nodeEventReceived", 0)
    assert values["entityStateId"] == "any"


def test_52_a_node_trigger_survives_its_node_device_being_made_again(plugin, fake_device,
                                                                     indigo_stub):
    old = _node(plugin, fake_device, indigo_stub, dev_id=500)
    values = {"nodeDeviceId": "500", "callKind": "any", "callName": ""}
    plugin.validateEventConfigUi(values, "nodeCallReceived", 0)
    assert values["nodeMac"] == MAC
    del indigo_stub.devices[old.id]
    _node(plugin, fake_device, indigo_stub, dev_id=600, type_id="esphomeLight")
    trig = _trig(3, "nodeCallReceived", **values)
    plugin.event_triggers[3] = trig
    indigo_stub.trigger.execute.reset_mock()
    plugin._on_node_call(MAC, api.HomeassistantServiceCall(service="esphome.x", is_event=True))
    indigo_stub.trigger.execute.assert_called_once_with(trig)


def test_52_a_node_trigger_ignores_another_node(plugin, fake_device, indigo_stub):
    _node(plugin, fake_device, indigo_stub, dev_id=600, mac=OTHER_MAC)
    trig = _trig(3, "nodeCallReceived", nodeDeviceId="500", nodeMac=MAC, callKind="any",
                 callName="")
    plugin.event_triggers[3] = trig
    indigo_stub.trigger.execute.reset_mock()
    plugin._on_node_call(OTHER_MAC, api.HomeassistantServiceCall(service="esphome.x",
                                                                 is_event=True))
    assert not indigo_stub.trigger.execute.called


# -- 53: forwarded log lines ---------------------------------------------------------------

def test_53_a_chatty_node_is_limited_and_says_so(plugin, plugin_mod, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(plugin_mod.time, "monotonic", lambda: now[0])
    for i in range(100):
        plugin._on_node_log("Board", SimpleNamespace(level=3, message=f"[I][x]: line {i}".encode()))
    forwarded = [r for r in plugin.log_records if "[node log]" in r.getMessage()]
    assert len(forwarded) == plugin.NODE_LOG_BURST
    now[0] += 5.0
    plugin._on_node_log("Board", SimpleNamespace(level=3, message=b"[I][x]: later"))
    lines = [r.getMessage() for r in plugin.log_records]
    assert any("70 further lines" in line for line in lines)
    assert lines[-1] == "Board [node log]: [I][x]: later"


def test_53_a_bad_log_message_does_not_escape(plugin):
    plugin._on_node_log("Board", SimpleNamespace(level=object(), message=object()))


# -- 58: action dialogs ------------------------------------------------------------------

@pytest.mark.parametrize("type_id,values,field", [
    ("updateEntity", {"command": "erase"}, "command"),
    ("soundSiren", {"volume": "150"}, "volume"),
    ("soundSiren", {"duration": "nan"}, "duration"),
    ("alarmCommand", {"command": "explode"}, "command"),
    ("mediaPlayerCommand", {"command": "SET_VOLUME", "volume": "inf"}, "volume"),
    ("mediaPlayerCommand", {"command": "PLAY_URL", "mediaUrl": ""}, "mediaUrl"),
    ("lockWithCode", {"command": "jiggle"}, "command"),
])
def test_58_action_fields_are_checked(plugin, type_id, values, field):
    result = plugin.validateActionConfigUi(dict(values), type_id, 0)
    assert result[0] is False and field in result[2]


def test_58_a_substitution_is_checked_at_run_time_not_in_the_dialog(plugin):
    assert plugin.validateActionConfigUi({"volume": "%%v:123%%"}, "soundSiren", 0)[0]


def test_58_siren_fields_take_substitutions(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntitySiren", 11)
    plugin.substitute = lambda text: text.replace("%%v:1%%", "40")
    plugin.actionSoundSiren(SimpleNamespace(props={"volume": "%%v:1%%", "tone": "", "duration": ""}),
                            dev)
    client.siren_command.assert_called_once_with(key=11, state=True, volume=0.4)


# -- 61: firmware upload ----------------------------------------------------------------

def test_61_a_file_that_is_not_firmware_is_refused(plugin_mod, tmp_path):
    bad = tmp_path / "notes.bin"
    bad.write_bytes(b"PK\x03\x04" + b"\0" * 200_000)
    good = tmp_path / "firmware.bin"
    good.write_bytes(b"\xe9" + b"\0" * 200_000)
    gz = tmp_path / "firmware.ota.bin"
    gz.write_bytes(b"\x1f\x8b" + b"\0" * 200_000)
    assert plugin_mod.ota_image_problem(str(bad))
    assert plugin_mod.ota_image_problem(str(good)) == ""
    assert plugin_mod.ota_image_problem(str(gz)) == ""


def test_61_a_node_being_flashed_fires_no_offline_trigger(plugin, indigo_stub, plugin_mod):
    plugin.event_triggers[1] = _trig(1, "deviceOffline")
    plugin._ota_flashing[MAC] = plugin_mod.time.time()
    indigo_stub.trigger.execute.reset_mock()
    plugin._fire_event("deviceOffline", MAC)
    assert not indigo_stub.trigger.execute.called


def test_61_the_flash_mark_runs_out(plugin, indigo_stub, plugin_mod):
    plugin.event_triggers[1] = _trig(1, "deviceOffline")
    plugin._ota_flashing[MAC] = plugin_mod.time.time() - plugin.OTA_FLASH_WINDOW - 1
    indigo_stub.trigger.execute.reset_mock()
    plugin._fire_event("deviceOffline", MAC)
    assert indigo_stub.trigger.execute.called


def test_61_the_upload_dialog_warns_about_relays():
    text = (SERVER_DIR / "MenuItems.xml").read_text(encoding="utf-8")
    assert "restore_mode" in text


# -- 62/63: node calls -----------------------------------------------------------------

def test_62_data_template_and_variables_are_kept_apart(plugin, fake_device, indigo_stub):
    node = _node(plugin, fake_device, indigo_stub)
    call = api.HomeassistantServiceCall(service="esphome.x", is_event=True, data={"a": "1"},
                                        data_template={"a": "{{ x }}"}, variables={"x": "2"})
    plugin._on_node_call(MAC, call)
    assert json.loads(node.states["lastNodeCallData"]) == {
        "data": {"a": "1"}, "data_template": {"a": "{{ x }}"}, "variables": {"x": "2"}}


def test_62_large_call_data_is_capped(plugin, fake_device, indigo_stub):
    node = _node(plugin, fake_device, indigo_stub)
    call = api.HomeassistantServiceCall(service="esphome.x", is_event=True,
                                        data={f"k{i}": "x" * 100 for i in range(100)})
    plugin._on_node_call(MAC, call)
    text = node.states["lastNodeCallData"]
    assert len(text) <= plugin.NODE_CALL_DATA_MAX_CHARS
    assert "too long" in json.loads(text)["note"]


def test_63_a_failure_in_a_node_call_is_logged_not_raised(plugin, fake_device, indigo_stub,
                                                        monkeypatch):
    _node(plugin, fake_device, indigo_stub)
    monkeypatch.setattr(plugin, "_find_node_device", MagicMock(side_effect=RuntimeError("boom")))
    plugin._on_node_call(MAC, api.HomeassistantServiceCall(service="esphome.x", is_event=True))
    assert any(r.levelno == logging.ERROR for r in plugin.log_records)


# -- 65: XML against the code ----------------------------------------------------------

def _xml_methods():
    out = []
    for name in ("Actions.xml", "Events.xml", "MenuItems.xml", "Devices.xml", "PluginConfig.xml"):
        path = SERVER_DIR / name
        if not path.exists():
            continue
        root = ET.parse(path).getroot()
        for el in root.iter("CallbackMethod"):
            out.append((name, (el.text or "").strip()))
        for el in root.iter("List"):
            if el.get("class") == "self" and el.get("method"):
                out.append((name, el.get("method")))
        for el in root.iter("Field"):
            if el.get("type") == "button" and el.find("CallbackMethod") is None:
                continue
    return out


@pytest.mark.parametrize("xml_name,method", _xml_methods())
def test_65_every_xml_callback_exists(plugin_mod, xml_name, method):
    assert method and callable(getattr(plugin_mod.Plugin, method, None)), f"{xml_name}: {method}"


def test_65_the_fields_the_actions_read_are_in_their_dialogs():
    root = ET.parse(SERVER_DIR / "Actions.xml").getroot()
    fields = {a.get("id"): {f.get("id") for f in a.iter("Field")} for a in root.iter("Action")}
    assert {"entityStateId", "operation", "level", "entityKey"} <= fields["controlEntity"]
    assert {"command", "code"} <= fields["lockWithCode"]
    assert {"tone", "volume", "duration"} <= fields["soundSiren"]
    assert {"command", "mediaUrl", "volume", "announcement"} <= fields["mediaPlayerCommand"]
    for aid in ("setNumberValue", "setSelectOption", "pressButton", "setTextValue",
                "setDateTimeValue", "updateEntity"):
        assert {"entityStateId", "entityKey", "entityKind", "entityDeviceId"} <= fields[aid]


def test_65_every_entity_light_declares_last_on_level():
    root = ET.parse(SERVER_DIR / "Devices.xml").getroot()
    for dev in root.iter("Device"):
        if dev.get("id") in ("esphomeLight", "esphomeEntityLight"):
            assert "lastOnLevel" in {s.get("id") for s in dev.iter("State")}


# -- 71: a fan with no speeds -----------------------------------------------------------

def test_71_a_fan_with_no_speeds_reads_full_when_on(plugin, fake_device, indigo_stub):
    em = {"primary": {"key": 5, "kind": "fan", "name": "Fan"}}
    dev = _node(plugin, fake_device, indigo_stub, "esphomeFan", em=em, props={"speedLevels": "0"})
    _connect(plugin)
    plugin._on_entity_state(MAC, api.FanState(key=5, state=True))
    assert dev.states["onOffState"] is True and dev.states["brightnessLevel"] == 100
