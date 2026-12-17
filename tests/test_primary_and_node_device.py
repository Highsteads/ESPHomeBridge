#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_primary_and_node_device.py
# Description: Deep review 17-12-2026, batch W1: which entity a node device
#              controls, and how the node device survives firmware changes.
#              The primary is kept while the node still has it (a reorder can no
#              longer move a device, or its automations, onto another relay);
#              CONFIG/DIAGNOSTIC controls are not picked first; a same-key entity
#              on another platform keeps its own state; a type change is a
#              WARNING that carries the device's name, folder and settings over,
#              and a failed delete makes no second device.
#
#              FIXTURE SOURCE: every entity and state is an aioesphomeapi 45.6.0
#              model dataclass (model.py). EntityCategory values (0 none, 1 config,
#              2 diagnostic) are model.EntityCategory. Not proven on hardware.
# Author:      CliveS & Claude Opus 5.5
# Date:        17-12-2026
# Version:     1.0

from __future__ import annotations

import json
import logging

import pytest

api = pytest.importorskip("aioesphomeapi")

MAC = "AABBCC778899"   # stand-in, never a real MAC from the author's LAN

RELAY_1 = api.SwitchInfo(key=11, object_id="relay_1", name="Relay 1")
RELAY_2 = api.SwitchInfo(key=22, object_id="relay_2", name="Relay 2")
RESTART = api.SwitchInfo(key=33, object_id="restart", name="Restart", entity_category=1)
POWER   = api.SensorInfo(key=44, object_id="power", name="Power", unit_of_measurement="W",
                         device_class="power")
INFO    = api.DeviceInfo(name="esp-test-99", mac_address="AA:BB:CC:77:88:99",
                         esphome_version="2026.11.2", model="esp32dev")


def _warnings(plugin):
    return [r.getMessage() for r in plugin.log_records if r.levelno >= logging.WARNING]


@pytest.fixture
def board(plugin, indigo_stub, fake_device):
    """A discovered node, with indigo.device.create and delete wired to the fake table."""
    plugin.discovered[MAC] = {"hostname": "esp-test-99", "ip": "192.168.1.99", "port": 6053,
                              "version": "", "platform": "", "board": "", "first_seen": 0}
    made, deleted = [], []

    def _create(**kw):
        dev = fake_device(dev_id=3000 + len(made), name=kw["name"], address=kw["address"],
                          device_type_id=kw["deviceTypeId"], props=kw["props"])
        dev.folderId = kw.get("folder", 0)
        indigo_stub.devices[dev.id] = dev
        made.append(dev)
        return dev

    def _delete(dev_id):
        deleted.append(dev_id)
        indigo_stub.devices.pop(dev_id, None)

    class _Folder:
        id = 5

    indigo_stub.devices.folders = [type("F", (), {"name": "ESPHome", "id": 5})()]
    indigo_stub.device.create.reset_mock()
    indigo_stub.device.create.side_effect = _create
    indigo_stub.device.delete.reset_mock()
    indigo_stub.device.delete.side_effect = _delete
    plugin.made, plugin.deleted = made, deleted
    yield plugin
    indigo_stub.device.create.side_effect = None
    indigo_stub.device.delete.side_effect = None


def _existing(fake_device, indigo_stub, type_id, primary, extra_props=None, name="Garage Plug"):
    em = {}
    if primary is not None:
        em["primary"] = {"key": primary.key, "kind": "switch" if isinstance(primary, api.SwitchInfo)
                         else "sensor", "name": primary.name, "unit": ""}
    props = {"entityKeyMap": json.dumps(em)}
    props.update(extra_props or {})
    dev = fake_device(dev_id=70, name=name, address=MAC, device_type_id=type_id, props=props)
    dev.folderId = 12
    indigo_stub.devices[70] = dev
    return dev


def _primary_key(dev):
    return json.loads(dev.pluginProps["entityKeyMap"])["primary"]["key"]


# -- 4: a CONFIG switch is not picked when an ordinary control exists ----------

def test_a_config_switch_is_not_the_primary(plugin):
    type_id, primary = plugin._classify_node_type([RESTART, RELAY_1])
    assert (type_id, primary.key) == ("esphomeSwitch", RELAY_1.key)


def test_a_config_switch_is_still_used_when_it_is_all_there_is(plugin):
    type_id, primary = plugin._classify_node_type([RESTART, POWER])
    assert (type_id, primary.key) == ("esphomeSwitch", RESTART.key)


# -- 5: a firmware reorder keeps the device on its relay -----------------------

def test_reordered_relays_keep_the_existing_primary(board, fake_device, indigo_stub):
    dev = _existing(fake_device, indigo_stub, "esphomeSwitch", RELAY_2)
    out = board._ensure_node_device(MAC, INFO, [RELAY_1, RELAY_2, POWER])
    assert out.id == dev.id
    assert _primary_key(out) == RELAY_2.key, "a reorder must not move it to Relay 1"
    assert board.made == [] and board.deleted == []
    assert not any("no longer on the node" in m for m in _warnings(board))


def test_a_config_primary_already_held_is_kept(board, fake_device, indigo_stub):
    """Existing devices keep their primary even where a new node would choose
    differently (BATCH-RULES: ids, types and primary entity stay)."""
    _existing(fake_device, indigo_stub, "esphomeSwitch", RESTART)
    out = board._ensure_node_device(MAC, INFO, [RESTART, RELAY_1])
    assert _primary_key(out) == RESTART.key


def test_a_vanished_primary_is_rechosen_with_a_warning(board, fake_device, indigo_stub):
    _existing(fake_device, indigo_stub, "esphomeSwitch", RELAY_2)
    out = board._ensure_node_device(MAC, INFO, [RELAY_1, POWER])
    assert out.id == 70
    assert _primary_key(out) == RELAY_1.key
    assert any("Relay 2" in m and "no longer on the node" in m for m in _warnings(board))


def test_an_empty_entity_list_changes_nothing(board, fake_device, indigo_stub):
    dev = _existing(fake_device, indigo_stub, "esphomeSwitch", RELAY_2)
    before = dev.pluginProps["entityKeyMap"]
    out = board._ensure_node_device(MAC, INFO, [])
    assert out.id == 70 and out.deviceTypeId == "esphomeSwitch"
    assert out.pluginProps["entityKeyMap"] == before
    assert board.deleted == []


def test_entity_devices_follow_the_kept_primary(board, fake_device, indigo_stub):
    """The entity-device pass must agree with the node device about which relay
    is the primary, or the old primary gets a second device."""
    node = _existing(fake_device, indigo_stub, "esphomeSwitch", RELAY_2)
    node = board._ensure_node_device(MAC, INFO, [RELAY_1, RELAY_2])
    board._ensure_entity_devices(MAC, node, [RELAY_1, RELAY_2])
    keys = sorted(d.pluginProps.get("entityKey") for d in board.made)
    assert keys == [str(RELAY_1.key)]


# -- 3, 34: a type change is loud, careful and keeps what it can --------------

def test_a_type_change_carries_name_folder_and_settings(board, fake_device, indigo_stub):
    _existing(fake_device, indigo_stub, "esphomeNode", None, name="Shed Board",
              extra_props={"encryptionKey": "k3y", "forwardLogs": True,
                           "entityDevicesMade": "[22]", "SupportsSensorValue": True})
    out = board._ensure_node_device(MAC, INFO, [RELAY_1])
    assert board.deleted == [70]
    assert out.deviceTypeId == "esphomeSwitch"
    assert out.name == "Shed Board"
    assert out.folderId == 12
    assert out.pluginProps["encryptionKey"] == "k3y"
    assert out.pluginProps["entityDevicesMade"] == "[22]"
    assert out.pluginProps["forwardLogs"] is True
    assert "SupportsSensorValue" not in out.pluginProps, "a sensor prop must not reach a relay"
    msgs = _warnings(board)
    assert any("id 70" in m and "triggers" in m for m in msgs), msgs
    assert any(f"new id {out.id}" in m and "replacing id 70" in m for m in msgs), msgs


def test_a_failed_delete_makes_no_second_device(board, fake_device, indigo_stub):
    _existing(fake_device, indigo_stub, "esphomeNode", None)

    def _refuse(dev_id):
        raise RuntimeError("device is busy")
    indigo_stub.device.delete.side_effect = _refuse
    out = board._ensure_node_device(MAC, INFO, [RELAY_1])
    assert out is None
    assert board.made == []
    assert 70 in indigo_stub.devices
    assert any("could not delete" in m for m in _warnings(board))


# -- 8: a key shared across platforms -----------------------------------------

def test_a_same_key_binary_sensor_does_not_drive_the_switch(board, fake_device, indigo_stub):
    twin = api.BinarySensorInfo(key=RELAY_1.key, object_id="relay_1", name="Relay 1 Input")
    node = board._ensure_node_device(MAC, INFO, [RELAY_1, twin])
    em = json.loads(node.pluginProps["entityKeyMap"])
    twin_ids = [sid for sid, i in em.items() if i["kind"] == "binary"]
    assert twin_ids, "the twin gets a state of its own"
    node.onState = True
    node.states["onOffState"] = True
    board._on_entity_state(MAC, api.BinarySensorState(key=RELAY_1.key, state=False))
    assert node.states["onOffState"] is True, "the sensor must not switch the relay's state"
    assert node.states[twin_ids[0]] is False


# -- 27: with auto-create off an existing device is still kept up to date ------

def test_auto_create_off_still_updates_an_existing_device(board, fake_device, indigo_stub):
    dev = fake_device(dev_id=71, name="Hand Made", address=MAC, device_type_id="esphomeSwitch",
                      props={})
    indigo_stub.devices[71] = dev
    out = board._ensure_node_device(MAC, INFO, [RELAY_1, POWER], allow_create=False)
    assert out.id == 71
    em = json.loads(out.pluginProps["entityKeyMap"])
    assert em["primary"]["key"] == RELAY_1.key
    assert board.made == []


def test_auto_create_off_makes_nothing_new(board):
    assert board._ensure_node_device(MAC, INFO, [RELAY_1], allow_create=False) is None
    assert board.made == []


# -- 33: a taken name ---------------------------------------------------------

def test_a_taken_name_gets_a_number(board, fake_device, indigo_stub):
    indigo_stub.devices[72] = fake_device(dev_id=72, name="esp-test-99", address="X",
                                          device_type_id="other")
    out = board._ensure_node_device(MAC, INFO, [RELAY_1])
    assert out.name == "esp-test-99 2"


def test_a_name_refusal_is_one_warning_without_a_traceback(board, indigo_stub):
    class NameNotUniqueError(ValueError):
        pass

    def _refuse(**kw):
        raise NameNotUniqueError("NameNotUniqueError")
    indigo_stub.device.create.side_effect = _refuse
    for _ in range(3):
        assert board._ensure_node_device(MAC, INFO, [RELAY_1]) is None
    taken = [r for r in board.log_records if "already taken" in r.getMessage()]
    assert len(taken) == 1 and taken[0].exc_info is None


# -- 25: the migration snapshot key is dropped once a device holds it -----------

def test_the_saved_migration_key_is_used_once(board):
    board.pluginPrefs["migration_v040_saved_keys"] = json.dumps({MAC: "saved-key"})
    out = board._ensure_node_device(MAC, INFO, [RELAY_1])
    assert out.pluginProps["encryptionKey"] == "saved-key"
    assert MAC not in json.loads(board.pluginPrefs["migration_v040_saved_keys"])
