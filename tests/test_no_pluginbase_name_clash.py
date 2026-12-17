#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_no_pluginbase_name_clash.py
# Description: The plugin must not reuse attribute names the plugin host's own
#              PluginBase keeps on the plugin object. 0.12.0 set self._stop_event
#              to an asyncio.Event, which replaced Woad's threading.Event of the
#              same name: self.sleep() then raised in runConcurrentThread every
#              10 s (seen live 17-12-2026). Names here are the host's private
#              attributes as measured in Woad's runtime/indigo/_plugin.py.
# Author:      CliveS & Claude Opus 5.5
# Date:        17-12-2026
# Version:     1.0

import pathlib
import re

_SP = next(pathlib.Path(__file__).resolve().parents[1].glob("*.indigoPlugin")) / "Contents" / "Server Plugin"
HOST_ATTRIBUTES = ("_stop_event",)


def test_the_plugin_sets_none_of_the_hosts_own_attributes():
    src = (_SP / "plugin.py").read_text(encoding="utf-8")
    for name in HOST_ATTRIBUTES:
        assert not re.search(r"self\." + re.escape(name) + r"\b", src), name
