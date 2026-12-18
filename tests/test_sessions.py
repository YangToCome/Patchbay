# -*- coding: utf-8 -*-
"""Session discovery: Claude integration, hub defensiveness, Win64 handles.

Covers branch ``fix/sessions-win64-and-wsl``.
"""
import io
import json
import os
import unittest
from contextlib import ExitStack, redirect_stdout
from unittest import mock

import support


class BuildResultTests(unittest.TestCase):
    def setUp(self):
        self.ns = support.load("sessions")

    def build(self, **overrides):
        defaults = {
            "enum_windows": lambda: [],
            "read_summaries": lambda: [],
            "codex_threads": lambda: [],
            "acc_bindings": lambda: {},
            "live_hub": lambda: (None, 0),
            "daemon_reachable": lambda: False,
            "_load_claude_sessions": lambda: [],
            "codex_installed": lambda wins=None: True,
        }
        defaults.update(overrides)
        with ExitStack() as stack:
            for name, value in defaults.items():
                stack.enter_context(mock.patch.object(self.ns, name, value))
            return self.ns.build_result(fast=True)

    def test_claude_sessions_are_in_json_result(self):
        sessions = [{"pid": 7, "sessionId": "sid-7", "name": "demo"}]
        result = self.build(_load_claude_sessions=lambda: sessions)
        self.assertEqual(result["claude"]["sessions"], sessions)

    def test_claude_failure_degrades_to_empty_with_error(self):
        def boom():
            raise RuntimeError("registry unreadable")
        result = self.build(_load_claude_sessions=boom)
        self.assertEqual(result["claude"]["sessions"], [])
        self.assertIn("registry unreadable", result["claude"]["_error"])

    def test_codex_installed_is_not_hardcoded(self):
        result = self.build(codex_installed=lambda wins=None: False)
        self.assertFalse(result["codex"]["desktopApp"]["installed"])

    def test_partial_hub_does_not_raise(self):
        result = self.build(live_hub=lambda: ({"httpPort": 1}, 2))
        endpoint = result["antigravity"]["desktopEndpoint"]
        self.assertEqual(endpoint.get("httpPort"), 1)
        self.assertIsNone(endpoint.get("csrfToken"))
        self.assertTrue(endpoint.get("alive"))
        self.assertEqual(endpoint.get("staleHubCount"), 2)

    def test_no_live_hub_reports_not_alive(self):
        result = self.build(live_hub=lambda: (None, 5))
        endpoint = result["antigravity"]["desktopEndpoint"]
        self.assertFalse(endpoint["alive"])
        self.assertEqual(endpoint["staleHubCount"], 5)


class CodexInstalledTests(unittest.TestCase):
    def setUp(self):
        self.ns = support.load("sessions")

    def test_missing_everywhere_is_false(self):
        with mock.patch.object(self.ns, "CODEX_SESSIONS",
                               "Z:/no/such/codex"), \
                mock.patch.object(self.ns.shutil, "which", return_value=None):
            self.assertFalse(self.ns.codex_installed([]))

    def test_existing_session_directory_is_true(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(self.ns, "CODEX_SESSIONS", tmp), \
                mock.patch.object(self.ns.shutil, "which", return_value=None):
            self.assertTrue(self.ns.codex_installed([]))


class HubDefenceTests(unittest.TestCase):
    def setUp(self):
        self.ns = support.load("sessions")

    def test_agentapi_reachable_without_credentials(self):
        hub = {"httpPort": 1, "_path": "x"}  # csrfToken missing
        with mock.patch.object(self.ns.subprocess, "run") as run:
            self.assertFalse(self.ns.agentapi_reachable(hub, "conv"))
        run.assert_not_called()

    def test_enum_windows_returns_typed_rows(self):
        if os.name != "nt":
            self.skipTest("Win32 window enumeration")
        rows = self.ns.enum_windows()
        self.assertIsInstance(rows, list)
        for row in rows:
            self.assertIsInstance(row["hwnd"], int)
            self.assertIsInstance(row["pid"], int)


class SendHubDefenceTests(unittest.TestCase):
    def setUp(self):
        self.send = support.load("send")

    def capture(self, fn, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            fn(*args)
        return json.loads(buf.getvalue().strip())

    def test_send_agy_missing_http_port_fails_cleanly(self):
        with mock.patch.object(self.send, "live_hub",
                               return_value=({"csrfToken": "t"}, 0)), \
                mock.patch.object(self.send.subprocess, "run") as run:
            payload = self.capture(self.send.send_agy, "conv", "hi", "title")
        self.assertEqual(payload["status"], "failed")
        self.assertIn("httpPort", payload["detail"])
        run.assert_not_called()

    def test_send_agy_missing_csrf_fails_cleanly(self):
        with mock.patch.object(self.send, "live_hub",
                               return_value=({"httpPort": 1}, 0)), \
                mock.patch.object(self.send.subprocess, "run") as run:
            payload = self.capture(self.send.send_agy, "conv", "hi", "title")
        self.assertEqual(payload["status"], "failed")
        run.assert_not_called()


class WslScriptContractTests(unittest.TestCase):
    """The WSL scripts cannot run on this host; assert their repair points."""
    def setUp(self):
        self.root = support.REPO_ROOT

    def read(self, relpath):
        with open(os.path.join(self.root, relpath), encoding="utf-8") as fh:
            return fh.read()

    def test_setup_converts_paths_for_windows_node(self):
        text = self.read("wsl/wsl-setup-and-test.sh")
        self.assertIn("npm root -g", text)
        self.assertIn("wslpath -w", text)

    def test_probe_sets_encoding_and_rejects_on_child_exit(self):
        text = self.read("wsl/acc-wsl-probe.mjs")
        self.assertIn('setEncoding("utf8")', text)
        self.assertIn('child.on("error"', text)
        self.assertIn('child.on("exit"', text)
        self.assertIn("setTimeout", text)


if __name__ == "__main__":
    unittest.main()
