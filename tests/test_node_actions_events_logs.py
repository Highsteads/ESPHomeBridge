#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_node_actions_events_logs.py
# Description: 0.11.0 - a node's own API actions (Run Node Action), its event
#              entities and homeassistant.event / .action calls (two new
#              triggers), and forwarding its log to the event log.
#
#              FIXTURE SOURCE: UserService / UserServiceArg, Event,
#              HomeassistantServiceCall and SubscribeLogsResponse are built from
#              aioesphomeapi 45.6.0 (model.py and api_pb2), the vendor's own
#              description of the native API. Log lines copy ESPHome's own
#              format, '[D][sensor:094]: ...' with ANSI colour codes, as its
#              logger component prints them. Not yet proven on a node here.
# Author:      CliveS & Claude Opus 5.5
# Date:        10-12-2026
# Version:     1.0

from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

api = pytest.importorskip("aioesphomeapi")
from aioesphomeapi import model  # noqa: E402

MAC = "AABBCC445566"   # stand-in, never a real MAC from the author's LAN


class RunNowLoop:
    def is_running(self):
        return True

    def call_soon_threadsafe(self, fn, *args):
        fn(*args)


def _client():
    client = MagicMock()
    client._connection = SimpleNamespace(is_connected=True)
    return client


def _service(name, *args):
    return api.UserService(name=name, key=abs(hash(name)) % 10000, args=[
        api.UserServiceArg(name=a, type=t) for a, t in args])


SERVICES = [
    _service("play_tone", ("tone", api.UserServiceArgType.STRING),
             ("seconds", api.UserServiceArgType.INT)),
    _service("calibrate", ("offset", api.UserServiceArgType.FLOAT),
             ("enabled", api.UserServiceArgType.BOOL)),
    _service("set_levels", ("levels", api.UserServiceArgType.INT_ARRAY)),
    _service("restart_now"),
]


def _node(plugin, fake_device, indigo_stub, em=None, props=None):
    p = {"entityKeyMap": json.dumps(em or {})}
    p.update(props or {})
    dev = fake_device(dev_id=600, name="Hall Node", address=MAC,
                      device_type_id="esphomeNode", props=p)
    indigo_stub.devices[600] = dev
    plugin.nodes_by_mac[MAC] = dev
    return dev


def _connect(plugin, client=None):
    client = client or _client()
    plugin.connections[MAC] = {"client": client, "info": object(), "entities": {},
                               "states": {}, "services": {s.name: s for s in SERVICES}}
    plugin.async_loop = RunNowLoop()
    return client


def _trigger(trigger_id, type_id, **props):
    return SimpleNamespace(id=trigger_id, pluginTypeId=type_id, pluginProps=props)


@pytest.fixture
def fired(indigo_stub):
    indigo_stub.trigger.execute.reset_mock()
    yield indigo_stub.trigger.execute
    indigo_stub.trigger.execute.reset_mock()


# -- Run Node Action -------------------------------------------------------------

def test_node_actions_are_kept_on_the_node_device(plugin, fake_device, indigo_stub):
    node = _node(plugin, fake_device, indigo_stub)
    plugin._store_node_actions(MAC, SERVICES)
    stored = json.loads(indigo_stub.devices[600].pluginProps["nodeActions"])
    assert [a["name"] for a in stored] == ["calibrate", "play_tone", "restart_now", "set_levels"]
    assert stored[1]["args"] == [{"name": "tone", "type": "string"},
                                 {"name": "seconds", "type": "int"}]
    assert stored[3]["args"] == [{"name": "levels", "type": "int[]"}]
    items = plugin.getNodeActions(None, {}, "runNodeAction", node.id)
    assert ("restart_now", "restart_now (no arguments)") in items


def test_the_dialog_says_what_the_action_takes(plugin, fake_device, indigo_stub):
    node = _node(plugin, fake_device, indigo_stub)
    plugin._store_node_actions(MAC, SERVICES)
    vd = plugin.nodeActionChosen({"nodeAction": "play_tone"}, "runNodeAction", node.id)
    assert vd["argsHelp"] == "tone=<string>; seconds=<int>"


@pytest.mark.parametrize("name,text,expected", [
    ("play_tone", "tone=beep; seconds=5", {"tone": "beep", "seconds": 5}),
    ("calibrate", "offset=-0.5;enabled=yes", {"offset": -0.5, "enabled": True}),
    ("set_levels", "levels=10, 20,30", {"levels": [10, 20, 30]}),
    ("restart_now", "", {}),
])
def test_run_node_action_sends_typed_arguments(plugin, fake_device, indigo_stub,
                                               name, text, expected):
    node = _node(plugin, fake_device, indigo_stub)
    client = _connect(plugin)
    client.execute_service.return_value = None
    plugin.actionRunNodeAction(SimpleNamespace(props={"nodeAction": name, "arguments": text}), node)
    svc = next(s for s in SERVICES if s.name == name)
    client.execute_service.assert_called_once_with(svc, expected)


def test_run_node_action_awaits_a_newer_library(plugin, fake_device, indigo_stub):
    """aioesphomeapi 45 made execute_service a coroutine; it must be run, not dropped."""
    node = _node(plugin, fake_device, indigo_stub)
    client = _connect(plugin)
    ran = []

    async def _exec(svc, data):
        ran.append((svc.name, data))

    client.execute_service.side_effect = _exec

    async def _main():
        plugin.actionRunNodeAction(SimpleNamespace(props={"nodeAction": "restart_now",
                                                          "arguments": ""}), node)
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    asyncio.run(_main())
    assert ran == [("restart_now", {})]


@pytest.mark.parametrize("text,needle", [
    ("tone=beep", "needs a value for 'seconds'"),
    ("tone=beep; seconds=five", "whole number"),
    ("tone=beep; seconds=5; volume=3", "no argument called 'volume'"),
])
def test_bad_arguments_are_refused_with_a_reason(plugin, fake_device, indigo_stub, text, needle):
    node = _node(plugin, fake_device, indigo_stub)
    client = _connect(plugin)
    plugin.actionRunNodeAction(SimpleNamespace(props={"nodeAction": "play_tone",
                                                      "arguments": text}), node)
    client.execute_service.assert_not_called()
    assert any(needle in r.getMessage() for r in plugin.log_records)


def test_run_node_action_when_the_node_dropped_it(plugin, fake_device, indigo_stub):
    node = _node(plugin, fake_device, indigo_stub)
    client = _connect(plugin)
    plugin.actionRunNodeAction(SimpleNamespace(props={"nodeAction": "gone", "arguments": ""}), node)
    client.execute_service.assert_not_called()
    assert any("no longer offers" in r.getMessage() for r in plugin.log_records)


def test_validate_run_node_action(plugin, fake_device, indigo_stub):
    node = _node(plugin, fake_device, indigo_stub)
    plugin._store_node_actions(MAC, SERVICES)
    good = plugin.validateActionConfigUi({"nodeAction": "play_tone",
                                          "arguments": "tone=a; seconds=2"}, "runNodeAction", node.id)
    assert good[0] is True
    bad = plugin.validateActionConfigUi({"nodeAction": "play_tone", "arguments": "tone=a"},
                                        "runNodeAction", node.id)
    assert bad[0] is False and "seconds" in bad[2]["arguments"]
    # A substitution is only checked for names until it runs.
    later = plugin.validateActionConfigUi({"nodeAction": "play_tone",
                                           "arguments": "tone=a; seconds=%%v:123%%"},
                                          "runNodeAction", node.id)
    assert later[0] is True


def test_substitution_is_applied_before_parsing(plugin, fake_device, indigo_stub):
    node = _node(plugin, fake_device, indigo_stub)
    client = _connect(plugin)
    plugin.substitute = lambda text: text.replace("%%v:123%%", "7")
    plugin.actionRunNodeAction(SimpleNamespace(props={"nodeAction": "play_tone",
                                                      "arguments": "tone=a; seconds=%%v:123%%"}), node)
    client.execute_service.assert_called_once()
    assert client.execute_service.call_args[0][1] == {"tone": "a", "seconds": 7}


# -- event entities -> Node Event Received ---------------------------------------

def _event_node(plugin, fake_device, indigo_stub):
    entities = [api.EventInfo(key=15, object_id="doorbell", name="Doorbell",
                              event_types=["single", "double"]),
                api.EventInfo(key=16, object_id="button", name="Button", event_types=["press"])]
    return _node(plugin, fake_device, indigo_stub, em=plugin._build_entity_key_map(entities, None))


def test_an_event_fires_the_matching_triggers(plugin, fake_device, indigo_stub, fired):
    node = _event_node(plugin, fake_device, indigo_stub)
    _connect(plugin)
    wanted = [_trigger(1, "nodeEventReceived", nodeDeviceId="any", entityStateId="any", eventType=""),
              _trigger(2, "nodeEventReceived", nodeDeviceId=str(node.id),
                       entityStateId="doorbell", eventType="Double")]
    unwanted = [_trigger(3, "nodeEventReceived", nodeDeviceId="999", entityStateId="any",
                         eventType=""),
                _trigger(4, "nodeEventReceived", nodeDeviceId="any", entityStateId="button",
                         eventType=""),
                _trigger(5, "nodeEventReceived", nodeDeviceId="any", entityStateId="any",
                         eventType="single"),
                _trigger(6, "deviceOnline", targetAddress="")]
    for t in wanted + unwanted:
        plugin.event_triggers[t.id] = t
    plugin._on_entity_state(MAC, model.Event(key=15, event_type="double"))
    assert [c.args[0].id for c in fired.call_args_list] == [1, 2]
    assert node.states["doorbell"] == "double"


def test_a_status_request_never_fires_an_event_again(plugin, fake_device, indigo_stub, fired):
    _event_node(plugin, fake_device, indigo_stub)
    _connect(plugin)
    plugin.event_triggers[1] = _trigger(1, "nodeEventReceived", nodeDeviceId="any",
                                        entityStateId="any", eventType="")
    plugin._on_entity_state(MAC, model.Event(key=15, event_type="single"))
    assert fired.call_count == 1
    # events are not cached (the cache is keyed (kind, key, sub-device))
    assert not [k for k in plugin.connections[MAC]["states"] if k[1] == 15]
    plugin._replay_cached_states(MAC, "Hall Node")
    assert fired.call_count == 1


def test_the_trigger_menus(plugin, fake_device, indigo_stub):
    node = _event_node(plugin, fake_device, indigo_stub)
    nodes = plugin.getNodeDevicesForTrigger()
    assert nodes[0] == ("any", "Any ESPHome node") and (str(node.id), "Hall Node") in nodes
    ents = plugin.getEventEntitiesForTrigger(valuesDict={"nodeDeviceId": str(node.id)})
    assert ents == [("any", "Any event entity"), ("button", "Button"), ("doorbell", "Doorbell")]


# -- homeassistant.event / .action -> Node Sent a Call ---------------------------

def test_a_node_call_is_recorded_and_fires_triggers(plugin, fake_device, indigo_stub, fired):
    node = _node(plugin, fake_device, indigo_stub)
    for t in (_trigger(1, "nodeCallReceived", nodeDeviceId="any", callKind="any", callName=""),
              _trigger(2, "nodeCallReceived", nodeDeviceId=str(node.id), callKind="event",
                       callName="esphome.doorbell_pressed"),
              _trigger(3, "nodeCallReceived", nodeDeviceId="any", callKind="action", callName=""),
              _trigger(4, "nodeCallReceived", nodeDeviceId="any", callKind="any",
                       callName="esphome.other")):
        plugin.event_triggers[t.id] = t
    call = model.HomeassistantServiceCall(service="esphome.doorbell_pressed", is_event=True,
                                          data={"button": "front"})
    plugin._on_node_call(MAC, call)
    assert [c.args[0].id for c in fired.call_args_list] == [1, 2]
    assert node.states["lastNodeCall"] == "event esphome.doorbell_pressed"
    assert json.loads(node.states["lastNodeCallData"]) == {"data": {"button": "front"}}


def test_a_node_action_call_is_never_carried_out_by_the_plugin(plugin, fake_device,
                                                              indigo_stub, fired):
    """A node asking for light.turn_on only fires triggers; the plugin itself
    touches no device, so a node cannot reach anything the user did not wire up."""
    node = _node(plugin, fake_device, indigo_stub)
    plugin.event_triggers[1] = _trigger(1, "nodeCallReceived", nodeDeviceId="any",
                                        callKind="action", callName="light.turn_on")
    indigo_stub.device.reset_mock()
    plugin._on_node_call(MAC, model.HomeassistantServiceCall(
        service="light.turn_on", data={"entity_id": "light.hall"}))
    assert fired.call_count == 1
    assert indigo_stub.device.method_calls == []
    assert node.states["lastNodeCall"] == "action light.turn_on"


def test_node_calls_are_subscribed_on_connect(plugin):
    client = _client()
    plugin._subscribe_node_calls(MAC, client)
    client.subscribe_service_calls.assert_called_once()


# -- log forwarding ----------------------------------------------------------------

def test_a_log_line_is_cleaned(plugin_mod):
    raw = b"\x1b[0;36m[D][sensor:094]: 'Power': Sending state 12.30000 W\x1b[0m"
    assert plugin_mod.node_log_line(raw) == "[D][sensor:094]: 'Power': Sending state 12.30000 W"
    assert plugin_mod.node_log_line(b"x" * 900).endswith("...")
    assert len(plugin_mod.node_log_line(b"x" * 900)) == plugin_mod.NODE_LOG_MAX_CHARS + 3


@pytest.mark.parametrize("esp,level", [(1, logging.ERROR), (2, logging.WARNING),
                                       (3, logging.INFO), (5, logging.INFO), ("x", logging.INFO)])
def test_node_log_levels(plugin_mod, esp, level):
    assert plugin_mod.indigo_level_for_node_log(esp) == level


def test_logs_are_forwarded_only_when_asked(plugin, fake_device, indigo_stub):
    node = _node(plugin, fake_device, indigo_stub)
    client = _connect(plugin)
    plugin._apply_log_subscription(MAC)
    client.subscribe_logs.assert_not_called()               # off by default
    node.pluginProps.update({"forwardLogs": True, "nodeLogLevel": "info"})
    plugin._apply_log_subscription(MAC)
    client.subscribe_logs.assert_called_once()
    assert client.subscribe_logs.call_args.kwargs["log_level"] == api.LogLevel.LOG_LEVEL_CONFIG
    on_log = client.subscribe_logs.call_args.args[0]
    on_log(SimpleNamespace(level=2, message=b"\x1b[33m[W][wifi:123]: weak signal\x1b[0m"))
    rec = plugin.log_records[-1]
    assert rec.levelno == logging.WARNING
    assert rec.getMessage() == "Hall Node [node log]: [W][wifi:123]: weak signal"
    plugin._apply_log_subscription(MAC)                     # unchanged: no second subscription
    assert client.subscribe_logs.call_count == 1


def test_turning_forwarding_off_stops_the_node_sending(plugin, fake_device, indigo_stub):
    node = _node(plugin, fake_device, indigo_stub,
                 props={"forwardLogs": True, "nodeLogLevel": "error"})
    client = _connect(plugin)
    unsub = MagicMock()
    client.subscribe_logs.return_value = unsub
    plugin._apply_log_subscription(MAC)
    assert client.subscribe_logs.call_args.kwargs["log_level"] == api.LogLevel.LOG_LEVEL_ERROR
    node.pluginProps["forwardLogs"] = False
    plugin._apply_log_subscription(MAC)
    unsub.assert_called()
    assert client.subscribe_logs.call_args.kwargs["log_level"] == api.LogLevel.LOG_LEVEL_NONE


def test_a_dropped_connection_forgets_the_subscription(plugin, fake_device, indigo_stub):
    _node(plugin, fake_device, indigo_stub, props={"forwardLogs": True})
    client = _connect(plugin)
    plugin._apply_log_subscription(MAC)
    plugin._drop_log_subscription(MAC)
    plugin._apply_log_subscription(MAC)                     # the reconnect subscribes again
    assert client.subscribe_logs.call_count == 2


def test_a_log_setting_change_restarts_the_device(plugin):
    old = SimpleNamespace(pluginProps={"forwardLogs": False})
    new = SimpleNamespace(pluginProps={"forwardLogs": True})
    assert plugin.didDeviceCommPropertyChange(old, new)


# -- the connection wires all of it up ----------------------------------------------

def test_a_connection_wires_up_devices_actions_calls_and_logs(plugin, plugin_mod, fake_device,
                                                              indigo_stub, monkeypatch):
    """One real pass through _connect_to_device with a fake client: the node's
    further relays get devices, its actions are stored, its calls are listened
    for and its log is forwarded, and the relays' devices go offline with it."""
    relays = [api.SwitchInfo(key=k, object_id=f"relay_{k}", name=f"Relay {k}") for k in (1, 2)]
    made = []

    def _create(**kwargs):
        dev = fake_device(dev_id=700 + len(made), name=kwargs["name"], address=kwargs["address"],
                          device_type_id=kwargs["deviceTypeId"], props=kwargs["props"])
        indigo_stub.devices[dev.id] = dev
        made.append(dev)
        return dev

    monkeypatch.setattr(indigo_stub.device, "create", MagicMock(side_effect=_create))
    node = fake_device(dev_id=600, name="Hall Node", address=MAC, device_type_id="esphomeSwitch",
                       props={"entityKeyMap": "{}", "forwardLogs": True})
    indigo_stub.devices[600] = node
    clients = []

    class FakeClient:
        def __init__(self, *a, **kw):
            self._connection = SimpleNamespace(is_connected=True)
            self.subscribe_logs = MagicMock()
            self.subscribe_service_calls = MagicMock()
            clients.append(self)

        async def connect(self, login=True):
            return None

        async def device_info(self):
            return SimpleNamespace(name="hall", esphome_version="2026.11.2", model="esp32dev")

        async def list_entities_services(self):
            return relays, SERVICES

        def subscribe_states(self, cb):
            cb(api.SwitchState(key=2, state=True))
            return lambda: None

        async def disconnect(self):
            return None

    async def _sleep(_secs):
        # The first wait in the connected loop: drop the link and stop retrying.
        for c in clients:
            c._connection = None
        plugin.ignored_tokens = {MAC}

    monkeypatch.setattr(api, "APIClient", FakeClient)
    monkeypatch.setattr(plugin_mod.asyncio, "sleep", _sleep)
    plugin.discovered[MAC] = {"hostname": "hall", "ip": "192.0.2.10", "port": 6053}
    asyncio.run(plugin._connect_to_device(MAC))

    assert [d.name for d in made] == ["Hall Node - Relay 2"]
    assert made[0].states["onOffState"] is True
    assert made[0].states["connected"] is False               # went offline with the node
    stored = json.loads(indigo_stub.devices[600].pluginProps["nodeActions"])
    assert len(stored) == len(SERVICES)
    clients[0].subscribe_service_calls.assert_called_once()
    clients[0].subscribe_logs.assert_called_once()
