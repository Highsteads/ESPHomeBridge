#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_connection_lifecycle.py
# Description: Deep review 17-12-2026, batch W1: the connection slot, key errors,
#              flapping nodes, the clean stop, zeroconf, discovery, the primary
#              entity and the node device's life. Each test names the finding it
#              guards ("n" in Notes/ESPHomeBridge-deep-review-2026-12-17).
#
#              FIXTURE SOURCES: entities, states and DeviceInfo are aioesphomeapi's
#              own model dataclasses (model.py, 45.6.0, the version the live plugin
#              bundles); the errors are its own classes (core.py) raised with the
#              text _frame_helper/noise.py and plain_text.py give them;
#              parsed_addresses(version) is zeroconf 0.150.0's signature. The
#              session client stands in for APIClient with the calls the plugin
#              makes (connect, device_info, list_entities_services,
#              subscribe_states, disconnect). Nothing here is proven on hardware.
# Author:      CliveS & Claude Opus 5.5
# Date:        17-12-2026
# Version:     1.0

from __future__ import annotations

import asyncio
import json
import logging
import threading
from types import SimpleNamespace

import pytest

api = pytest.importorskip("aioesphomeapi")

MAC        = "AABBCC445566"          # stand-in, never a real MAC from the author's LAN
MAC_PRETTY = "AA:BB:CC:44:55:66"
IP         = "192.168.1.66"


def _entry(ip=IP, port=6053):
    return {"hostname": "esp-test-66", "ip": ip, "port": port, "version": "2026.11.2",
            "platform": "ESP32", "board": "esp32dev", "first_seen": 0}


def _warnings(plugin):
    return [r.getMessage() for r in plugin.log_records if r.levelno >= logging.WARNING]


def _errors(plugin):
    return [r.getMessage() for r in plugin.log_records if r.levelno >= logging.ERROR]


RELAY  = api.SwitchInfo(key=1, object_id="relay", name="Relay")
POWER  = api.SensorInfo(key=5, object_id="power", name="Power", unit_of_measurement="W",
                        device_class="power")


class SessionClient:
    """A node that connects, lists its entities and stays up until told to drop.

    Every *_command attribute is recorded, so a test can prove that connecting,
    dropping, reconnecting and parking never send one (finding 68).
    """

    entities   = [RELAY, POWER]
    instances  = []
    commands   = []
    connect_error = None

    def __init__(self, host, port, password=None, noise_psk=None, client_info=None, **kw):
        self.host, self.port, self.noise_psk = host, port, noise_psk
        self._connection = SimpleNamespace(is_connected=True)
        SessionClient.instances.append(self)

    async def connect(self, login=True):
        if len(SessionClient.instances) > 40:
            # A loop that never parks would otherwise hang the suite: end it,
            # and let the test's own assertions say what went wrong.
            raise asyncio.CancelledError
        if SessionClient.connect_error is not None:
            raise SessionClient.connect_error

    async def device_info(self):
        return api.DeviceInfo(name="esp-test-66", mac_address=MAC_PRETTY,
                              esphome_version="2026.11.2", model="esp32dev")

    async def list_entities_services(self):
        return list(SessionClient.entities), []

    def subscribe_states(self, cb):
        return lambda: None

    async def disconnect(self, force=False):
        self._connection = None

    def __getattr__(self, name):
        if name.endswith("_command"):
            def _record(*a, **kw):
                SessionClient.commands.append((name, a, kw))
            return _record
        raise AttributeError(name)


@pytest.fixture
def session(plugin, plugin_mod, monkeypatch):
    """A discovered node on SessionClient, with a clock the test can wind on.

    asyncio.sleep is replaced: each call advances the clock by `step` seconds
    and, once `drops_after` sleeps have passed in a session, drops the link.
    """
    SessionClient.instances = []
    SessionClient.commands = []
    SessionClient.entities = [RELAY, POWER]
    SessionClient.connect_error = None
    monkeypatch.setattr(api, "APIClient", SessionClient)
    clock = {"t": 1000.0, "step": 1.0, "sleeps": 0}
    plugin._monotonic = lambda: clock["t"]

    async def _sleep(secs):
        clock["t"] += clock["step"]
        clock["sleeps"] += 1
        for c in SessionClient.instances:
            c._connection = None          # every hold ends after one poll
    monkeypatch.setattr(plugin_mod.asyncio, "sleep", _sleep)
    plugin.discovered[MAC] = _entry()
    plugin.auto_create_nodes = False      # no device creation unless a test wants it
    plugin.clock = clock
    return plugin


def _run(plugin, mac=MAC):
    asyncio.run(plugin._connect_to_device(mac))


# -- 1, 6: an exception outside the per-attempt try no longer strands the node --

def test_offline_trigger_raising_does_not_leave_a_zombie_slot(session, monkeypatch):
    fired = []

    def _boom(event_type, mac):
        fired.append(event_type)
        if event_type == "deviceOffline":
            raise RuntimeError("trigger edited while firing")
    monkeypatch.setattr(session, "_fire_event", _boom)
    _run(session)
    assert MAC not in session.connections, "a zombie slot blocks every way back"
    assert MAC in session.parked
    assert "deviceOffline" in fired
    # Handled where it happened, so the ordinary back-off ran its course rather
    # than the task dying and the safety net catching it.
    assert "retry_after" not in session.parked[MAC]
    assert not any("internal error" in m for m in _errors(session))


def test_a_raise_at_the_loop_top_parks_for_a_quick_retry(session, plugin_mod, monkeypatch):
    calls = {"n": 0}
    real = session._node_is_disabled

    def _flaky(mac):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("Indigo did not answer")
        return real(mac)
    monkeypatch.setattr(session, "_node_is_disabled", _flaky)
    _run(session)
    assert MAC not in session.connections
    entry = session.parked[MAC]
    assert entry["retry_after"] == plugin_mod.INTERNAL_ERROR_RETRY_AFTER
    assert any("internal error" in m for m in _errors(session))
    # The sweep wakes it after a minute, not an hour.
    spawned = []
    monkeypatch.setattr(session, "_spawn_task",
                        lambda coro, label: (coro.close(), spawned.append(label))[1])
    entry["since"] -= plugin_mod.INTERNAL_ERROR_RETRY_AFTER + 1
    session._sweep_parked()
    assert spawned


# -- 2, 7: a wrong or malformed Noise key is recognised by its class ------------

@pytest.mark.parametrize("exc", [
    # noise.py:324 / :349
    api.InvalidEncryptionKeyAPIError("esp-test-66 @ 192.168.1.66: Invalid encryption key",
                                     "esp-test-66", MAC_PRETTY),
    # noise.py:283 / :293
    api.InvalidEncryptionKeyAPIError(
        "esp-test-66 @ 192.168.1.66: Malformed PSK (length=5), expected base64-encoded "
        "32-byte value", "esp-test-66", MAC_PRETTY),
], ids=["wrong-key", "malformed-key"])
def test_a_bad_key_parks_as_needing_a_key(session, plugin_mod, fake_device, indigo_stub, exc):
    dev = fake_device(dev_id=40, address=MAC, device_type_id="esphomeSwitch",
                      props={"encryptionKey": "wrong"})
    indigo_stub.devices[40] = dev
    SessionClient.connect_error = exc
    _run(session)
    assert session.parked[MAC]["reason"] == plugin_mod.PARK_NEEDS_KEY
    assert dev.states.get("status") == "Bad key"
    assert len(SessionClient.instances) == 1, "a known-bad key is not retried"


def test_a_frame_error_after_a_good_handshake_is_not_a_bad_key(session):
    # noise.py:394: raised for a bad frame after the handshake succeeded.
    from aioesphomeapi.core import EncryptionErrorAPIError   # not exported at top level
    exc = EncryptionErrorAPIError("esp-test-66: Encryption error", "esp-test-66")
    assert session._classify_connect_error(exc) == "ordinary"


def test_requires_encryption_is_found_by_class(session):
    # plain_text.py:157, with text that no longer contains the old words.
    exc = api.RequiresEncryptionAPIError("esp-test-66: handshake refused")
    assert session._classify_connect_error(exc) == "needs_key"


# -- 9, 30: a flapping node is backed off, and each drop is said once -----------

def test_a_flapping_node_is_counted_and_parked(session, plugin_mod, monkeypatch):
    fired = []
    monkeypatch.setattr(session, "_fire_event", lambda e, m: fired.append(e))
    _run(session)
    # Every session lasted a second: each one is a failure, so it parks.
    assert MAC in session.parked
    assert len(SessionClient.instances) == plugin_mod.MAX_CONNECT_FAILURES_UNADOPTED
    assert fired == ["deviceOnline", "deviceOffline"], "one pair per run of flaps"
    drops = [m for m in _warnings(session) if "dropped after only" in m]
    assert len(drops) == 1, _warnings(session)


def test_a_long_session_resets_the_count(session, plugin_mod, monkeypatch):
    fired = []
    monkeypatch.setattr(session, "_fire_event", lambda e, m: fired.append(e))
    session.clock["step"] = plugin_mod.STABLE_SESSION_SECONDS   # every hold is a good session
    sessions = {"n": 0}
    real_connect = SessionClient.connect

    async def _connect(self, login=True):
        sessions["n"] += 1
        if sessions["n"] > 6:
            raise asyncio.CancelledError
        return await real_connect(self, login)
    monkeypatch.setattr(SessionClient, "connect", _connect)
    _run(session)
    assert MAC not in session.parked, "six good sessions never reach the park limit"
    assert fired.count("deviceOnline") == 6
    assert fired.count("deviceOffline") == 6
    # One warning per drop, never a second "connection failed" beside it.
    msgs = _warnings(session)
    assert all("connection dropped" == m.split(": ", 1)[1] for m in msgs), msgs
    assert len(msgs) == 6


# -- 29: put on the ignore list during the back-off wait ------------------------

def test_ignored_during_backoff_is_not_dialled_again(session, plugin_mod, monkeypatch):
    SessionClient.connect_error = api.APIConnectionError("Timeout waiting for HelloResponse")

    async def _sleep(secs):
        session.ignored_tokens = {MAC}
    monkeypatch.setattr(plugin_mod.asyncio, "sleep", _sleep)
    _run(session)
    assert len(SessionClient.instances) == 1
    assert MAC not in session.connections


# -- 31: the dead client is not left in place during the back-off --------------

def test_no_client_is_left_during_backoff(session, plugin_mod, monkeypatch):
    SessionClient.connect_error = api.APIConnectionError("Timeout waiting for HelloResponse")
    seen = []

    async def _sleep(secs):
        seen.append((session.connections.get(MAC) or {}).get("client"))
    monkeypatch.setattr(plugin_mod.asyncio, "sleep", _sleep)
    _run(session)
    assert seen and all(c is None for c in seen)


# -- 68: no relay command on connect, drop, reconnect, park or unpark ----------

def test_the_connection_life_sends_no_command(session, monkeypatch):
    session.auto_create_nodes = True
    from conftest import FakeDevice
    import indigo as indigo_stub
    made = []

    def _create(**kw):
        dev = FakeDevice(dev_id=2000 + len(made), name=kw["name"], address=kw["address"],
                         device_type_id=kw["deviceTypeId"], props=kw["props"])
        indigo_stub.devices[dev.id] = dev
        made.append(dev)
        return dev
    indigo_stub.device.create.side_effect = _create
    indigo_stub.devices.folders = []
    indigo_stub.devices.folder = SimpleNamespace(create=lambda name: SimpleNamespace(id=1))
    try:
        _run(session)                                   # connect, flap, park
        assert MAC in session.parked
        spawned = []
        monkeypatch.setattr(session, "_spawn_task",
                            lambda coro, label: (spawned.append(coro), None)[1])
        session._unpark(MAC, "test")
        asyncio.run(spawned[0])                         # and again after unpark
    finally:
        indigo_stub.device.create.side_effect = None
    assert made, "the node device was made"
    assert SessionClient.commands == []


# -- 18, 22, 26: the clean stop ------------------------------------------------

def test_shutdown_cancels_tasks_before_disconnecting(plugin, plugin_mod, monkeypatch):
    """A cancelled task never reads the stop as a drop; slow clients do not
    hold up the others; zeroconf is closed; the nodes read Disconnected."""
    fired = []
    monkeypatch.setattr(plugin, "_fire_event", lambda e, m: fired.append(e))
    monkeypatch.setattr(plugin_mod, "CLIENT_DISCONNECT_TIMEOUT", 0.05)
    closed = []

    class SlowClient:
        def __init__(self):
            self.forced = False

        async def disconnect(self, force=False):
            if force:
                self.forced = True
                return
            await asyncio.Event().wait()     # never says goodbye

    class FakeZc:
        async def async_close(self):
            closed.append("zc")

    class FakeBrowser:
        async def async_cancel(self):
            closed.append("browser")

    status = []
    monkeypatch.setattr(plugin, "_update_node_status",
                        lambda mac, connected, status_text=None, **kw:
                        status.append((mac, connected)))

    async def _scenario():
        slow = [SlowClient(), SlowClient()]
        for i, c in enumerate(slow):
            plugin.connections[f"AABBCC00000{i}"] = {"client": c, "info": object(),
                                                     "entities": {}, "states": {}}
        held = asyncio.Event()

        async def _connect_task():
            try:
                await held.wait()
            except asyncio.CancelledError:
                if not plugin._stopping:
                    fired.append("deviceOffline")
                raise
        plugin._spawn_task(_connect_task(), "connect test")
        plugin._zc, plugin._zc_browser = FakeZc(), FakeBrowser()
        await asyncio.sleep(0)
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        await plugin._async_shutdown()
        return slow, loop.time() - t0

    slow, took = asyncio.run(_scenario())
    assert fired == []
    assert all(c.forced for c in slow)
    assert took < 1.0, "the slow clients were waited on in parallel"
    assert closed == ["browser", "zc"]
    assert plugin._zc is None and plugin._zc_browser is None
    assert sorted(m for m, c in status if c is False) == ["AABBCC000000", "AABBCC000001"]


def test_startup_and_shutdown_end_the_loop_thread(plugin, plugin_mod, monkeypatch):
    """The loop runs _async_main to completion; shutdown sets its event and the
    thread ends, with no loop.stop()."""
    started = []

    async def _browser():
        started.append(True)
    monkeypatch.setattr(plugin, "_start_mdns_browser", _browser)
    monkeypatch.setattr(plugin, "_migrate_to_v040", lambda: None)
    plugin.startup()
    assert plugin.async_started.is_set()
    assert plugin.async_thread.is_alive()
    plugin.shutdown()
    assert not plugin.async_thread.is_alive()
    assert started == [True]
    assert plugin.async_loop.is_closed()


# -- 19, 32: one zeroconf engine for the life of the loop ----------------------

def test_a_rescan_reuses_the_zeroconf_engine(plugin, monkeypatch):
    import zeroconf.asyncio as zc_async
    made, cancelled = [], []

    class FakeZc:
        def __init__(self, ip_version=None):
            self.zeroconf = object()
            made.append(self)

        async def async_close(self):
            pass

    class FakeBrowser:
        def __init__(self, zc, service_type, handlers=None):
            pass

        async def async_cancel(self):
            cancelled.append(self)

    monkeypatch.setattr(zc_async, "AsyncZeroconf", FakeZc)
    monkeypatch.setattr(zc_async, "AsyncServiceBrowser", FakeBrowser)

    async def _twice():
        await plugin._start_mdns_browser()
        await plugin._start_mdns_browser()
    asyncio.run(_twice())
    assert len(made) == 1
    assert len(cancelled) == 1


def test_a_failed_browser_start_closes_the_half_built_engine(plugin, monkeypatch):
    import zeroconf.asyncio as zc_async
    closed = []

    class FakeZc:
        def __init__(self, ip_version=None):
            self.zeroconf = object()

        async def async_close(self):
            closed.append(self)

    def _broken_browser(*a, **kw):
        raise OSError("no network yet")

    monkeypatch.setattr(zc_async, "AsyncZeroconf", FakeZc)
    monkeypatch.setattr(zc_async, "AsyncServiceBrowser", _broken_browser)
    with pytest.raises(OSError):
        asyncio.run(plugin._start_mdns_browser())
    assert len(closed) == 1 and plugin._zc is None


# -- 20: Discover Devices with no loop -----------------------------------------

def test_discover_without_a_loop_says_so(plugin):
    plugin.async_loop = None
    plugin.menuDiscoverDevices()
    assert any("not running" in m for m in _errors(plugin))


# -- 23: with auto-create off, only nodes with a device are connected ----------

def test_auto_create_off_does_not_hold_unadopted_nodes(plugin, fake_device, indigo_stub):
    plugin.discovered[MAC] = _entry()
    plugin.auto_create_nodes = False
    assert plugin._should_connect(MAC) is False
    indigo_stub.devices[41] = fake_device(dev_id=41, address=MAC, device_type_id="esphomeSwitch")
    assert plugin._should_connect(MAC) is True


def test_state_packets_do_not_walk_the_device_list_each_time(plugin, indigo_stub, monkeypatch):
    walks = {"n": 0}
    real_iter = indigo_stub.devices.iter

    def _counting_iter(f=None):
        walks["n"] += 1
        return real_iter(f)
    monkeypatch.setattr(indigo_stub.devices, "iter", _counting_iter)
    for _ in range(20):
        plugin._on_entity_state(MAC, api.SensorState(key=5, state=12.0))
    assert walks["n"] == 1


# -- 24, 35: discovery reads IPv4 only and decodes TXT leniently ---------------

def _fake_info(addresses, props):
    class FakeInfo:
        def __init__(self, service_type, name):
            self.port = 6053
            self.properties = props

        async def async_request(self, zc, timeout=3000):
            return True

        def parsed_addresses(self, version=None):
            from zeroconf import IPVersion
            if version == IPVersion.V4Only:
                return [a for a in addresses if ":" not in a]
            return list(addresses)
    return FakeInfo


def test_an_aaaa_only_update_keeps_the_ipv4_address(plugin, monkeypatch):
    import zeroconf.asyncio as zc_async
    plugin.discovered[MAC] = _entry()
    plugin.connections[MAC] = {"client": None, "info": None, "entities": {}, "states": {}}
    monkeypatch.setattr(zc_async, "AsyncServiceInfo",
                        _fake_info(["fe80::1"], {b"mac": MAC.encode()}))
    asyncio.run(plugin._handle_mdns_added_inner(None, "_esphomelib._tcp.local.",
                                                "esp-test-66._esphomelib._tcp.local."))
    assert plugin.discovered[MAC]["ip"] == IP


def test_a_bad_byte_in_a_txt_record_is_not_a_traceback(plugin, monkeypatch):
    import zeroconf.asyncio as zc_async
    plugin.connections[MAC] = {"client": None, "info": None, "entities": {}, "states": {}}
    monkeypatch.setattr(zc_async, "AsyncServiceInfo",
                        _fake_info([IP], {b"mac": MAC.encode(), b"board": b"esp\xff32"}))
    asyncio.run(plugin._handle_mdns_added("_zc", "_esphomelib._tcp.local.",
                                          "esp-test-66._esphomelib._tcp.local."))
    assert plugin.discovered[MAC]["board"] == "esp�32"
    assert _errors(plugin) == []


def test_a_node_reporting_another_mac_is_warned_about_once(plugin):
    plugin.discovered[MAC] = _entry()
    other = api.DeviceInfo(name="x", mac_address="11:22:33:44:55:66")
    assert plugin._check_node_identity(MAC, other) is False
    assert plugin._check_node_identity(MAC, other) is False
    assert len([m for m in _warnings(plugin) if "11223344556" in m]) == 1
    same = api.DeviceInfo(name="x", mac_address=MAC_PRETTY)
    assert plugin._check_node_identity(MAC, same) is True


# -- 25: the migration's saved keys --------------------------------------------

def test_migration_merges_saved_keys(plugin, fake_device, indigo_stub):
    plugin.pluginPrefs["migration_v040_saved_keys"] = json.dumps({"AABBCC000001": "old-key"})
    indigo_stub.devices[42] = fake_device(dev_id=42, address="AABBCC000002",
                                          props={"encryptionKey": "new-key"})
    plugin._migrate_to_v040()
    saved = json.loads(plugin.pluginPrefs["migration_v040_saved_keys"])
    assert saved == {"AABBCC000001": "old-key", "AABBCC000002": "new-key"}


# -- 28: a MAC typed by hand with colons is the same node ----------------------

def test_a_hand_typed_mac_matches(plugin, fake_device, indigo_stub):
    indigo_stub.devices[43] = fake_device(dev_id=43, address="aa:bb:cc:44:55:66",
                                          device_type_id="esphomeSwitch")
    assert plugin._find_node_device(MAC).id == 43


# -- 66: the loop thread dying is reported once --------------------------------

def test_a_dead_loop_thread_is_reported_once(plugin, fake_device, indigo_stub):
    dev = fake_device(dev_id=44, address=MAC, device_type_id="esphomeSwitch",
                      states={"connected": True, "status": "Online"})
    indigo_stub.devices[44] = dev
    plugin._async_good_start = True
    plugin.async_thread = threading.Thread(target=lambda: None)
    plugin.async_thread.start()
    plugin.async_thread.join()
    assert plugin._check_async_thread() is True
    assert plugin._check_async_thread() is False
    assert len(_errors(plugin)) == 1
    assert dev.states["status"] == "Disconnected"


def test_a_broken_dependency_is_an_error_not_a_traceback(plugin, monkeypatch):
    import builtins
    real_import = builtins.__import__

    def _import(name, *a, **kw):
        if name == "zeroconf":
            raise RuntimeError("half-installed")
        return real_import(name, *a, **kw)
    monkeypatch.setattr(builtins, "__import__", _import)
    plugin.startup()
    assert any("half-installed" in m for m in _errors(plugin))
    assert plugin.async_loop is None


# -- W2 merge: an address typed in the device's settings, checked by MAC --------

OTHER_MAC_PRETTY = "11:22:33:77:88:99"   # stand-in, another node now at that address


def _seed_from_settings(plugin, mac=MAC):
    """The discovery entry _seed_address_from_props writes for a node mDNS has
    not seen (source "device"), without going through a fake Indigo device."""
    entry = _entry()
    entry["source"] = "device"
    plugin.discovered[mac] = entry


def _watch_node_writes(plugin, monkeypatch):
    seen = {"ensure": 0, "identity": 0, "entity_states": 0}

    def _count(name, real):
        def _wrapped(*a, **kw):
            seen[name] += 1
            return real(*a, **kw)
        return _wrapped
    monkeypatch.setattr(plugin, "_ensure_node_device",
                        _count("ensure", plugin._ensure_node_device))
    monkeypatch.setattr(plugin, "_check_node_identity",
                        _count("identity", plugin._check_node_identity))
    monkeypatch.setattr(plugin, "_on_entity_state",
                        _count("entity_states", plugin._on_entity_state))
    return seen


def test_a_settings_address_answered_by_another_node_is_refused(session, plugin_mod,
                                                               monkeypatch):
    _seed_from_settings(session)

    async def _other_info(self):
        return api.DeviceInfo(name="someone-else", mac_address=OTHER_MAC_PRETTY,
                              esphome_version="2026.11.2", model="esp32dev")
    monkeypatch.setattr(SessionClient, "device_info", _other_info)
    seen = _watch_node_writes(session, monkeypatch)
    _run(session)
    # An ordinary connection failure: counted, backed off and parked for the
    # normal hour, never the internal-error path (no retry_after, no ERROR).
    assert MAC not in session.connections
    assert MAC in session.parked
    assert "retry_after" not in session.parked[MAC]
    assert session.parked[MAC]["reason"] != plugin_mod.PARK_NEEDS_KEY
    assert len(SessionClient.instances) == plugin_mod.MAX_CONNECT_FAILURES_UNADOPTED
    assert _errors(session) == [], _errors(session)
    # Said once as the failure, and named again in the give-up line.
    refused = [m for m in _warnings(session) if "is 112233778899, not " + MAC in m]
    assert len([m for m in refused if "connection failed" in m]) == 1, _warnings(session)
    assert "check the IP address in the device's settings" in refused[0]
    # Nothing of the other node's reached this one: no device made or updated,
    # no identity taken, no state written, no command sent.
    assert seen == {"ensure": 0, "identity": 0, "entity_states": 0}
    assert SessionClient.commands == []


def test_a_settings_address_answered_by_the_right_node_connects(session, monkeypatch):
    _seed_from_settings(session)
    seen = _watch_node_writes(session, monkeypatch)
    calls = {"n": 0}
    real_connect = SessionClient.connect

    async def _connect(self, login=True):
        calls["n"] += 1
        if calls["n"] > 1:
            raise asyncio.CancelledError
        return await real_connect(self, login)
    monkeypatch.setattr(SessionClient, "connect", _connect)
    _run(session)
    infos = [r.getMessage() for r in session.log_records if r.levelno == logging.INFO]
    assert f"Connected to {MAC}" in infos
    assert any(m.startswith(f"{MAC} (esp-test-66): 2 entities") for m in infos), infos
    assert seen["ensure"] == 1 and seen["identity"] == 1
    assert not any("not " + MAC in m for m in _warnings(session))
    assert _errors(session) == []


# -- W2 merge: a drop during a firmware upload from the menu is not a fault -----

@pytest.mark.parametrize("long_session", [True, False], ids=["long", "short"])
@pytest.mark.parametrize("flashing", [True, False], ids=["flashing", "not-flashing"])
def test_a_drop_during_a_firmware_upload_is_info(session, plugin_mod, monkeypatch,
                                                 long_session, flashing):
    if long_session:
        session.clock["step"] = plugin_mod.STABLE_SESSION_SECONDS
    calls = {"n": 0}
    real_connect = SessionClient.connect

    async def _connect(self, login=True):
        calls["n"] += 1
        if calls["n"] > 1:
            raise asyncio.CancelledError
        return await real_connect(self, login)
    monkeypatch.setattr(SessionClient, "connect", _connect)

    async def _sleep(secs):
        # The upload starts during the session (the connect's own Came Online
        # clears any earlier mark), then the node drops to flash.
        if flashing:
            session._ota_flashing[MAC] = plugin_mod.time.time()
        session.clock["t"] += session.clock["step"]
        for c in SessionClient.instances:
            c._connection = None
    monkeypatch.setattr(plugin_mod.asyncio, "sleep", _sleep)
    _run(session)
    infos = [r.getMessage() for r in session.log_records if r.levelno == logging.INFO]
    upload = f"{MAC}: disconnected for its firmware upload"
    drops = [m for m in _warnings(session) if "dropped" in m or "connection failed" in m]
    if flashing:
        assert upload in infos
        assert drops == [], drops
    else:
        assert upload not in infos
        assert len(drops) == 1, _warnings(session)
        if long_session:
            assert drops[0] == f"{MAC}: connection dropped"
        else:
            assert "dropped after only" in drops[0]
