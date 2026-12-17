#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_audit_fold_ins_0122.py
# Description: ESPHome Bridge 0.12.2, the fold-ins from the audit of 0.12.0.
#              F1  a node seeded from its settings that parked is retried as soon
#                  as mDNS first finds it, not an hour later.
#              F2  the states cache is keyed by kind, key and sub-device, so a
#                  switch and a binary sensor sharing key 7 no longer overwrite
#                  each other and Toggle reads the switch.
#              F4  slot["info"] is cleared at the start of every attempt.
#              S3b, S4b, M11, M14: guards for mutants the audit found surviving.
#
#              FIXTURE SOURCES: states, DeviceInfo and the error classes are
#              aioesphomeapi 45.6.0's own (model.py, core.py), the version the
#              live plugin bundles; the mDNS info stands in for zeroconf
#              0.150.0's AsyncServiceInfo (async_request, parsed_addresses,
#              port, properties). Nothing here is proven on hardware.
# Author:      CliveS & Claude Opus 5.5
# Date:        17-12-2026
# Version:     1.0

from __future__ import annotations

import asyncio
import pytest

api = pytest.importorskip("aioesphomeapi")
zeroconf_asyncio = pytest.importorskip("zeroconf.asyncio")

from test_connection_lifecycle import SessionClient, session, _run  # noqa: E402,F401
from test_every_entity import MAC as E_MAC, RunNowLoop, _live_client, _entity_dev, _act  # noqa: E402

MAC        = "AABBCC445566"          # stand-in, never a real MAC from the author's LAN
MAC_PRETTY = "AA:BB:CC:44:55:66"
OLD_IP     = "192.168.1.66"
NEW_IP     = "192.168.1.67"
HELLO      = "Timeout waiting for HelloResponse after 30.0s"


def _seeded_entry(ip=OLD_IP):
    return {"hostname": "esp-test-66", "ip": ip, "port": 6053, "version": "",
            "platform": "", "board": "", "first_seen": 0, "source": "device"}


def _fake_service_info(ip):
    class FakeInfo:
        def __init__(self, service_type, name):
            self.port = 6053
            self.properties = {b"mac": MAC_PRETTY.encode(), b"version": b"2026.11.2",
                               b"platform": b"ESP32", b"board": b"esp32dev"}

        async def async_request(self, zc, timeout=3000):
            return True

        def parsed_addresses(self, version=None):
            return [ip]
    return FakeInfo


def _announce(plugin, monkeypatch, ip):
    monkeypatch.setattr(zeroconf_asyncio, "AsyncServiceInfo", _fake_service_info(ip))
    asyncio.run(plugin._handle_mdns_added_inner(None, "_esphomelib._tcp.local.",
                                                "esp-test-66._esphomelib._tcp.local."))


def _spy_spawn(plugin, monkeypatch):
    spawned = []
    monkeypatch.setattr(plugin, "_spawn_task",
                        lambda coro, label: (coro.close(), spawned.append(label))[1])
    return spawned


# -- F1 -------------------------------------------------------------------------

@pytest.mark.parametrize("ip", [NEW_IP, OLD_IP], ids=["new-address", "same-address"])
def test_a_seeded_parked_node_is_retried_when_first_announced(plugin, monkeypatch, ip):
    plugin.discovered[MAC] = _seeded_entry()
    plugin.parked[MAC] = {"reason": HELLO, "since": 0, "failures": 10, "device_id": 5}
    spawned = _spy_spawn(plugin, monkeypatch)
    _announce(plugin, monkeypatch, ip)
    assert MAC not in plugin.parked
    assert len(spawned) == 1
    assert plugin.discovered[MAC]["ip"] == ip
    assert any("found by its announcements" in r.getMessage() for r in plugin.log_records)


def test_a_seeded_node_waiting_for_a_key_stays_parked(plugin, plugin_mod, monkeypatch):
    plugin.discovered[MAC] = _seeded_entry()
    plugin.parked[MAC] = {"reason": plugin_mod.PARK_NEEDS_KEY, "since": 0, "failures": 1,
                          "device_id": 5}
    spawned = _spy_spawn(plugin, monkeypatch)
    _announce(plugin, monkeypatch, NEW_IP)
    assert MAC in plugin.parked
    assert spawned == []


def test_a_truly_new_node_is_not_unparked_by_the_new_branch(plugin, monkeypatch):
    # Parked with no discovery entry at all: the first sighting is not a seeded one.
    plugin.parked[MAC] = {"reason": HELLO, "since": 0, "failures": 3, "device_id": None}
    spawned = _spy_spawn(plugin, monkeypatch)
    _announce(plugin, monkeypatch, NEW_IP)
    assert MAC in plugin.parked
    assert spawned == []


# -- F2 and M14: the states cache ------------------------------------------------

def _connect(plugin):
    client = _live_client()
    plugin.connections[E_MAC] = {"client": client, "info": object(), "entities": {},
                               "states": {}, "services": {}}
    plugin.async_loop = RunNowLoop()
    return client


def test_a_switch_and_a_binary_sensor_on_one_key_are_cached_apart(plugin):
    _connect(plugin)
    plugin._on_entity_state(E_MAC, api.SwitchState(key=7, state=True))
    plugin._on_entity_state(E_MAC, api.BinarySensorState(key=7, state=False))
    assert plugin._cached_state(E_MAC, 7, 0, "switch").state is True
    assert plugin._cached_state(E_MAC, 7, 0, "binary").state is False
    assert plugin._is_on_now(E_MAC, 7, "switch") is True
    # Without a kind the two cannot be told apart, so nothing is guessed.
    assert plugin._cached_state(E_MAC, 7) is None


def test_toggle_reads_the_switch_not_the_sensor_sharing_its_key(plugin, fake_device,
                                                                indigo_stub):
    client = _connect(plugin)
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntitySwitch", 7, on=False)
    plugin._on_entity_state(E_MAC, api.SwitchState(key=7, state=True))
    plugin._on_entity_state(E_MAC, api.BinarySensorState(key=7, state=False))
    plugin.actionControlDevice(_act(indigo_stub, "Toggle"), dev)
    client.switch_command.assert_called_once_with(key=7, state=False)


def test_a_status_request_replays_the_switch_not_the_sensor(plugin, fake_device,
                                                           indigo_stub):
    _connect(plugin)
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntitySwitch", 7)
    plugin.entity_devs[(E_MAC, 7)] = dev.id
    plugin._on_entity_state(E_MAC, api.SwitchState(key=7, state=True))
    plugin._on_entity_state(E_MAC, api.BinarySensorState(key=7, state=False))
    dev.states.pop("onOffState", None)
    plugin.actionControlDevice(_act(indigo_stub, "RequestStatus"), dev)
    assert dev.states.get("onOffState") is True


def test_the_cache_keeps_sub_devices_apart(plugin):
    _connect(plugin)
    plugin._on_entity_state(E_MAC, api.SwitchState(key=4, state=True, device_id=0))
    plugin._on_entity_state(E_MAC, api.SwitchState(key=4, state=False, device_id=2))
    assert plugin._cached_state(E_MAC, 4, 0, "switch").state is True
    assert plugin._cached_state(E_MAC, 4, 2, "switch").state is False
    assert plugin._cached_state(E_MAC, 4, 3, "switch") is None
    assert plugin._cached_state(E_MAC, 4, 2).state is False      # one match, no kind given
    assert plugin._cached_state(E_MAC, 4, 3) is None


def test_the_cache_change_sends_nothing(plugin, fake_device, indigo_stub):
    client = _connect(plugin)
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntitySwitch", 7)
    plugin.entity_devs[(E_MAC, 7)] = dev.id
    plugin._on_entity_state(E_MAC, api.SwitchState(key=7, state=True))
    plugin._on_entity_state(E_MAC, api.BinarySensorState(key=7, state=False))
    plugin._replay_cached_states(E_MAC, "Node")
    assert not [c for c in client.mock_calls if "_command" in str(c)]


# -- S4b: a state of another kind never lands on an entity device ----------------

def test_a_sensor_sharing_a_switch_key_does_not_reach_the_switch_device(plugin, fake_device,
                                                                         indigo_stub):
    _connect(plugin)
    dev = _entity_dev(fake_device, indigo_stub, "esphomeEntitySwitch", 7)
    plugin.entity_devs[(E_MAC, 7)] = dev.id
    plugin._on_entity_state(E_MAC, api.SwitchState(key=7, state=False))
    assert dev.states.get("onOffState") is False
    plugin._on_entity_state(E_MAC, api.BinarySensorState(key=7, state=True))
    assert dev.states.get("onOffState") is False


# -- F4: the previous attempt's node details are not kept --------------------------

def test_info_is_cleared_at_the_start_of_every_attempt(session, plugin_mod,  # noqa: F811
                                                       monkeypatch):
    seen = []
    calls = {"n": 0}

    async def _connect_once(self, login=True):
        calls["n"] += 1
        seen.append((session.connections.get(MAC) or {}).get("info"))
        if calls["n"] > 1:
            raise api.APIConnectionError("Timeout waiting for HelloResponse")
    monkeypatch.setattr(SessionClient, "connect", _connect_once)
    _run(session)
    assert len(seen) >= 2
    assert all(i is None for i in seen), seen


# -- S3b: the late deviceOnline after a run of flaps ------------------------------

def test_a_stable_session_after_flaps_fires_device_online_once(session, plugin_mod,  # noqa: F811
                                                               monkeypatch):
    fired = []
    monkeypatch.setattr(session, "_fire_event", lambda e, m: fired.append(e))
    sessions = {"n": 0}
    real_connect = SessionClient.connect

    async def _connect(self, login=True):
        sessions["n"] += 1
        if sessions["n"] > 3:
            raise asyncio.CancelledError
        # Two one-second flaps, then a session that lasts long enough.
        session.clock["step"] = (plugin_mod.STABLE_SESSION_SECONDS
                                 if sessions["n"] == 3 else 1.0)
        return await real_connect(self, login)
    monkeypatch.setattr(SessionClient, "connect", _connect)
    _run(session)
    assert fired == ["deviceOnline", "deviceOffline", "deviceOnline", "deviceOffline"], fired


# -- M11: a refused key is recognised by its class alone ----------------------------

def test_an_invalid_key_error_is_a_bad_key_by_class_alone(plugin):
    exc = api.InvalidEncryptionKeyAPIError("esp-test-66: handshake refused", "esp-test-66",
                                           MAC_PRETTY)
    msg = str(exc).lower()
    assert "invalid encryption key" not in msg and "malformed psk" not in msg
    assert plugin._classify_connect_error(exc) == "bad_key"

