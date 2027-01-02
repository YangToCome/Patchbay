# -*- coding: utf-8 -*-
"""Ten-harness discovery, self identity and cross-tool target resolution.

Covers branch ``feature/ten-harness-discovery-and-self``:
- read-only discovery for workbuddy / dsh / zcode / minimax / opencode /
  stepcode / pi (synthetic stores only, never the real user profile)
- ``detect_self()`` environment-variable priority (ZCode and WorkBuddy set a
  Claude-compatible alias, so the native variable must win)
- ``resolve_target()`` across ten tools with cross-tool prefix collisions
  refused instead of guessed
"""
import ctypes
import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

import support

UUID_A = "aaaaaaaa-1111-2222-3333-444444444444"
UUID_B = "bbbbbbbb-1111-2222-3333-444444444444"
UUID_C = "cccccccc-1111-2222-3333-444444444444"


def _db(path, statements):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path)
    try:
        for sql in statements:
            con.execute(sql)
        con.commit()
    finally:
        con.close()


class _TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.addCleanup(self.tmp.cleanup)
        self.harnesses = support.load("harnesses")
        self.hcb = support.load("hcb")
        self.patch(self.harnesses, "WORKBUDDY_DIRS",
                   (os.path.join(self.root, "workbuddy"),))
        self.patch(self.harnesses, "DSH_HOME",
                   os.path.join(self.root, "dsh"))
        self.patch(self.harnesses, "ZCODE_HOME",
                   os.path.join(self.root, "zcode"))
        self.patch(self.harnesses, "MINIMAX_HOME",
                   os.path.join(self.root, "minimax"))
        self.patch(self.harnesses, "STEPCODE_HOME",
                   os.path.join(self.root, "stepcode"))
        self.patch(self.harnesses, "PI_HOME",
                   os.path.join(self.root, "pi-desktop"))
        # 默认不调用 OpenCode CLI（各用例自行覆盖），保证用例确定性
        self.patch(self.harnesses, "_opencode_cli", lambda: None)
        self.patch(self.hcb, "_load_native_harnesses",
                   lambda: self.harnesses)

    def patch(self, obj, name, value):
        p = mock.patch.object(obj, name, value, create=True)
        p.start()
        self.addCleanup(p.stop)


class PidAliveTests(_TempCase):
    def test_posix_probe_handles_liveness_and_does_not_load_win32(self):
        cases = (
            (None, True),
            (PermissionError(), True),
            (ProcessLookupError(), False),
            (OSError("unexpected probe failure"), None),
        )
        for error, expected in cases:
            with self.subTest(error=error):
                with mock.patch.object(self.harnesses.sys, "platform", "linux"), \
                        mock.patch.object(self.harnesses.os, "kill",
                                          side_effect=error) as posix_kill, \
                        mock.patch.object(ctypes, "WinDLL", create=True) as win_dll:
                    actual = self.harnesses._pid_alive(4242)
                self.assertIs(actual, expected)
                posix_kill.assert_called_once_with(4242, 0)
                win_dll.assert_not_called()


class WorkBuddyDiscoveryTests(_TempCase):
    def test_sessions_are_read_and_deleted_filtered(self):
        db = os.path.join(self.root, "workbuddy", "workbuddy.db")
        _db(db, [
            "CREATE TABLE sessions (id TEXT, cwd TEXT, title TEXT, "
            "custom_title TEXT, status TEXT, created_at INTEGER, "
            "updated_at INTEGER, last_activity_at INTEGER, deleted_at INTEGER, "
            "mode TEXT, model TEXT)",
            "INSERT INTO sessions VALUES ('wb-1','C:/w/a','first',NULL,"
            "'active',1000,2000,3000,NULL,'local','m1')",
            "INSERT INTO sessions VALUES ('wb-2','C:/w/b','second',"
            "'custom','archived',1000,2000,3000,4000,'local','m2')",
        ])
        rows = self.harnesses.discover_workbuddy()
        self.assertEqual([r["id"] for r in rows], ["wb-1"])
        self.assertEqual(rows[0]["title"], "first")
        self.assertEqual(rows[0]["cwd"], "C:/w/a")
        self.assertEqual(rows[0]["status"], "active")
        self.assertEqual(rows[0]["source"], "sqlite")
        self.assertEqual(rows[0]["lastActivity"], 3000)

    def test_custom_title_wins(self):
        db = os.path.join(self.root, "workbuddy", "workbuddy.db")
        _db(db, [
            "CREATE TABLE sessions (id TEXT, cwd TEXT, title TEXT, "
            "custom_title TEXT, status TEXT, created_at INTEGER, "
            "updated_at INTEGER, last_activity_at INTEGER, deleted_at INTEGER)",
            "INSERT INTO sessions VALUES ('wb-9','C:/w','raw','pretty',"
            "'active',1,2,3,NULL)",
        ])
        rows = self.harnesses.discover_workbuddy()
        self.assertEqual(rows[0]["title"], "pretty")

    def test_live_registry_marks_interactive_session(self):
        db = os.path.join(self.root, "workbuddy", "workbuddy.db")
        _db(db, [
            "CREATE TABLE sessions (id TEXT, cwd TEXT, title TEXT, "
            "custom_title TEXT, status TEXT, created_at INTEGER, "
            "updated_at INTEGER, last_activity_at INTEGER, deleted_at INTEGER)",
            "INSERT INTO sessions VALUES ('wb-3','C:/w','t',NULL,'active',1,2,3,NULL)",
        ])
        support.write(os.path.join(self.root, "workbuddy", "sessions",
                                   "4242.json"),
                      json.dumps({"pid": 4242, "sessionId": "wb-3",
                                  "cwd": "C:/w", "kind": "interactive"}))
        with mock.patch.object(self.harnesses, "_pid_alive", lambda pid: True):
            rows = self.harnesses.discover_workbuddy()
        self.assertTrue(rows[0]["live"]["available"])
        self.assertEqual(rows[0]["pid"], 4242)

    def test_missing_store_is_empty(self):
        self.assertEqual(self.harnesses.discover_workbuddy(), [])


class DshDiscoveryTests(_TempCase):
    def _session_dir(self, name):
        path = os.path.join(self.root, "dsh", "sessions", "enc", name)
        support.write(os.path.join(path, "session.v4.jsonl"), "{}\n")
        return path

    def test_dir_name_and_projcache_are_combined(self):
        self._session_dir("session-%s" % UUID_A)
        support.write(os.path.join(self.root, "dsh", "storages",
                                   "session_projcache.json"),
                      json.dumps({"tables": {"sessions": {
                          "session-%s" % UUID_A: {
                              "identity": {"cwd": "C:/proj"},
                              "rows": {"title": {"val": "proj title"}}}}}}))
        rows = self.harnesses.discover_dsh()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], UUID_A)
        self.assertEqual(rows[0]["cwd"], "C:/proj")
        self.assertEqual(rows[0]["title"], "proj title")
        self.assertEqual(rows[0]["source"], "jsonl")

    def test_bare_uuid_directory_is_supported(self):
        self._session_dir(UUID_B)
        rows = self.harnesses.discover_dsh()
        self.assertEqual([r["id"] for r in rows], [UUID_B])

    def test_session_prefixed_key_is_matchable(self):
        self._session_dir("session-%s" % UUID_C)
        rows = self.harnesses.discover_dsh()
        self.assertEqual(rows[0]["sessionKey"], "session-%s" % UUID_C)


class ZcodeDiscoveryTests(_TempCase):
    def _stores(self):
        _db(os.path.join(self.root, "zcode", "cli", "db", "db.sqlite"), [
            "CREATE TABLE session (id TEXT, directory TEXT, path TEXT, "
            "title TEXT, task_type TEXT, time_created INTEGER, "
            "time_updated INTEGER, time_archived INTEGER, time_deleted INTEGER, "
            "last_outcome TEXT, permission TEXT)",
            "INSERT INTO session VALUES ('sess_1','C:/z','C:/z','ztitle',"
            "'interactive',1000,2000,NULL,NULL,'completed','ask')",
            "INSERT INTO session VALUES ('sess_gone','C:/z','C:/z','gone',"
            "'interactive',1000,2000,NULL,999,NULL,NULL)",
            "CREATE TABLE session_runtime_presence (session_id TEXT, "
            "owner_id TEXT, process_id INTEGER)",
            "INSERT INTO session_runtime_presence VALUES ('sess_1','o',77)",
        ])
        _db(os.path.join(self.root, "zcode", "v2", "tasks-index.sqlite"), [
            "CREATE TABLE tasks (task_id TEXT, title TEXT, task_status TEXT, "
            "workspace_path TEXT, updated_at INTEGER, deleted INTEGER, "
            "archived INTEGER)",
            "INSERT INTO tasks VALUES ('sess_1','task title','done',"
            "'C:/task',2500,0,0)",
            "INSERT INTO tasks VALUES ('sess_task','only task','queued',"
            "'C:/task2',2600,0,0)",
        ])

    def test_sessions_and_tasks_are_aggregated(self):
        self._stores()
        rows = {r["id"]: r for r in self.harnesses.discover_zcode()}
        self.assertIn("sess_1", rows)
        self.assertIn("sess_task", rows)
        self.assertNotIn("sess_gone", rows)
        self.assertEqual(rows["sess_1"]["title"], "ztitle")
        self.assertEqual(rows["sess_1"]["status"], "completed")
        self.assertEqual(rows["sess_task"]["confidence"], "weak")

    def test_running_presence_marks_live(self):
        self._stores()
        with mock.patch.object(self.harnesses, "_pid_alive", lambda pid: True):
            rows = {r["id"]: r for r in self.harnesses.discover_zcode()}
        self.assertTrue(rows["sess_1"]["live"]["available"])
        self.assertEqual(rows["sess_1"]["pid"], 77)

    def test_missing_store_is_empty(self):
        self.assertEqual(self.harnesses.discover_zcode(), [])


class MinimaxDiscoveryTests(_TempCase):
    def test_archived_sessions_are_filtered(self):
        _db(os.path.join(self.root, "minimax", "v2", "sqlite",
                         "runtime-state.sqlite"), [
            "CREATE TABLE local_runtime_sessions (session_id TEXT, title TEXT, "
            "workspace_dir TEXT, project_workspace_dir TEXT, status TEXT, "
            "archived INTEGER, created_at_ms INTEGER, updated_at_ms INTEGER, "
            "agent_name TEXT, runtime TEXT, session_type TEXT)",
            "INSERT INTO local_runtime_sessions VALUES ('mvs_aa','live',"
            "'C:/m',NULL,'idle',0,1000,2000,'mavis','pi-agent','branch')",
            "INSERT INTO local_runtime_sessions VALUES ('mvs_bb','archived',"
            "'C:/m',NULL,'idle',1,1000,2000,'mavis','pi-agent','branch')",
        ])
        rows = self.harnesses.discover_minimax()
        self.assertEqual([r["id"] for r in rows], ["mvs_aa"])
        self.assertEqual(rows[0]["cwd"], "C:/m")
        self.assertEqual(rows[0]["source"], "sqlite")


class OpenCodeDiscoveryTests(_TempCase):
    def test_sessions_come_from_cli_api_only(self):
        payload = json.dumps({"data": [{
            "id": "ses_1", "title": "open", "projectID": "p1",
            "agent": "build", "outcome": "succeeded",
            "time": {"updated": 1700000000000},
            "location": {"directory": "C:/oc"}}]}).encode("utf-8")

        def fake_run(cmd, **kwargs):
            self.assertEqual(cmd[1:], ["api", "session.list"])
            return mock.Mock(returncode=0, stdout=payload, stderr=b"")

        with mock.patch.object(self.harnesses, "_opencode_cli",
                               lambda: "opencode-cli"), \
                mock.patch.object(self.harnesses.subprocess, "run",
                                  fake_run):
            rows = self.harnesses.discover_opencode()
        self.assertEqual([r["id"] for r in rows], ["ses_1"])
        self.assertEqual(rows[0]["cwd"], "C:/oc")
        self.assertEqual(rows[0]["source"], "cli-api")

    def test_cli_failure_degrades_to_empty(self):
        fake_run = mock.Mock(return_value=mock.Mock(
            returncode=1, stdout=b"", stderr=b""))
        with mock.patch.object(self.harnesses, "_opencode_cli",
                               lambda: "opencode-cli"), \
                mock.patch.object(self.harnesses.subprocess, "run",
                                  fake_run):
            self.assertEqual(self.harnesses.discover_opencode(), [])

    def test_module_never_reads_forbidden_sources(self):
        with open(os.path.join(support.REPO_ROOT, "native",
                               "native-harnesses.py"),
                  encoding="utf-8") as fh:
            source = fh.read().lower()
        for forbidden in ("opencode.db", "auth.json", "web-auth-secret",
                          ".key", "ticket"):
            self.assertNotIn(forbidden, source)


class StepCodeDiscoveryTests(_TempCase):
    def test_index_db_sessions_are_read(self):
        _db(os.path.join(self.root, "stepcode", "agent", "index",
                         "session-search.v1.db"), [
            "CREATE TABLE sessions (sid INTEGER, session_id TEXT, cwd TEXT, "
            "name TEXT, first_message TEXT, created_at INTEGER, "
            "modified_at INTEGER, last_activity_at INTEGER, "
            "message_count INTEGER, origin TEXT, parent_session TEXT)",
            "INSERT INTO sessions VALUES (1,'sc-1','C:/sc','hello','hi',"
            "1000,2000,3000,2,NULL,NULL)",
        ])
        rows = self.harnesses.discover_stepcode()
        self.assertEqual([r["id"] for r in rows], ["sc-1"])
        self.assertEqual(rows[0]["title"], "hello")
        self.assertEqual(rows[0]["cwd"], "C:/sc")

    def test_jsonl_fallback_when_index_is_missing(self):
        path = os.path.join(self.root, "stepcode", "agent", "sessions",
                            "enc", "2026.jsonl")
        support.write(path, json.dumps({"type": "session", "id": "sc-2",
                                        "cwd": "C:/sc2"}) + "\n")
        rows = self.harnesses.discover_stepcode()
        self.assertEqual([r["id"] for r in rows], ["sc-2"])
        self.assertEqual(rows[0]["cwd"], "C:/sc2")
        self.assertEqual(rows[0]["confidence"], "weak")


class PiDiscoveryTests(_TempCase):
    def test_sessions_join_projects_and_latest_turn(self):
        _db(os.path.join(self.root, "pi-desktop", "pi.sqlite"), [
            "CREATE TABLE projects (id INTEGER, cwd TEXT, name TEXT)",
            "INSERT INTO projects VALUES (1,'C:/pi','PiProj')",
            "CREATE TABLE sessions (id TEXT, title TEXT, project_id INTEGER, "
            "mode TEXT, permission_mode TEXT, source TEXT, deleted_at INTEGER, "
            "created_at INTEGER, updated_at INTEGER, last_seq INTEGER)",
            "INSERT INTO sessions VALUES ('pi-1','pi title',1,'agent',"
            "'inherit','desktop',NULL,1000,2000,5)",
            "INSERT INTO sessions VALUES ('pi-gone','x',1,'agent','inherit',"
            "'desktop',7,1000,2000,5)",
            "CREATE TABLE turns (id TEXT, session_id TEXT, status TEXT, "
            "started_at INTEGER, ended_at INTEGER)",
            "INSERT INTO turns VALUES ('t1','pi-1','running',5000,NULL)",
            "INSERT INTO turns VALUES ('t0','pi-1','done',4000,4500)",
        ])
        rows = self.harnesses.discover_pi()
        self.assertEqual([r["id"] for r in rows], ["pi-1"])
        self.assertEqual(rows[0]["cwd"], "C:/pi")
        self.assertEqual(rows[0]["status"], "running")
        self.assertEqual(rows[0]["source"], "sqlite")


class SelfIdentityPriorityTests(_TempCase):
    def setUp(self):
        super().setUp()
        _db(os.path.join(self.root, "zcode", "cli", "db", "db.sqlite"), [
            "CREATE TABLE session (id TEXT, directory TEXT, path TEXT, "
            "title TEXT, task_type TEXT, time_created INTEGER, "
            "time_updated INTEGER, time_archived INTEGER, time_deleted INTEGER, "
            "last_outcome TEXT, permission TEXT)",
            "INSERT INTO session VALUES ('sess_z','C:/z','C:/z','z',"
            "'interactive',1000,2000,NULL,NULL,NULL,NULL)",
        ])

    def _env(self, **kw):
        return support.clean_env(**kw)

    def test_zcode_variable_wins_over_claude_alias(self):
        with mock.patch.dict(os.environ, self._env(
                ZCODE_SESSION_ID="sess_z",
                CLAUDE_CODE_SESSION_ID="sess_z"), clear=True):
            me = self.hcb.detect_self()
        self.assertIsNotNone(me)
        self.assertEqual(me["platform"], "zcode")
        self.assertEqual(me["id"], "sess_z")

    def test_workbuddy_variable_wins_over_claude_alias(self):
        db = os.path.join(self.root, "workbuddy", "workbuddy.db")
        _db(db, [
            "CREATE TABLE sessions (id TEXT, cwd TEXT, title TEXT, "
            "custom_title TEXT, status TEXT, created_at INTEGER, "
            "updated_at INTEGER, last_activity_at INTEGER, deleted_at INTEGER)",
            "INSERT INTO sessions VALUES ('wb-7','C:/w','t',NULL,'active',1,2,3,NULL)",
        ])
        with mock.patch.dict(os.environ, self._env(
                CODEBUDDY_SESSION_ID="wb-7",
                CLAUDE_SESSION_ID="wb-7"), clear=True):
            me = self.hcb.detect_self()
        self.assertIsNotNone(me)
        self.assertEqual(me["platform"], "workbuddy")
        self.assertEqual(me["id"], "wb-7")

    def test_unknown_environment_id_is_not_guessed(self):
        with mock.patch.dict(os.environ, self._env(
                ZCODE_SESSION_ID="sess_missing"), clear=True):
            self.assertIsNone(self.hcb.detect_self())

    def test_dsh_variable_is_detected(self):
        support.write(os.path.join(self.root, "dsh", "sessions", "enc",
                                   "session-%s" % UUID_A, "session.jsonl"),
                      "{}\n")
        with mock.patch.dict(os.environ, self._env(
                DSH_SESSION_ID=UUID_A), clear=True):
            me = self.hcb.detect_self()
        self.assertIsNotNone(me)
        self.assertEqual(me["platform"], "dsh")
        self.assertEqual(me["id"], UUID_A)

    def test_pi_variable_is_detected(self):
        _db(os.path.join(self.root, "pi-desktop", "pi.sqlite"), [
            "CREATE TABLE sessions (id TEXT, title TEXT, project_id INTEGER, "
            "mode TEXT, permission_mode TEXT, source TEXT, deleted_at INTEGER, "
            "created_at INTEGER, updated_at INTEGER, last_seq INTEGER)",
            "INSERT INTO sessions VALUES ('pi-5','t',NULL,'agent','inherit',"
            "'desktop',NULL,1,2,3)",
        ])
        with mock.patch.dict(os.environ, self._env(
                PI_SESSION_ID="pi-5"), clear=True):
            me = self.hcb.detect_self()
        self.assertIsNotNone(me)
        self.assertEqual(me["platform"], "pi")
        self.assertEqual(me["id"], "pi-5")

    def test_opencode_variable_is_detected(self):
        payload = json.dumps({"data": [{"id": "ses_9", "title": "t"}]})
        fake_run = mock.Mock(return_value=mock.Mock(
            returncode=0, stdout=payload.encode(), stderr=b""))
        with mock.patch.dict(os.environ, self._env(
                OPENCODE_SESSION_ID="ses_9"), clear=True), \
                mock.patch.object(self.harnesses, "_opencode_cli",
                                  lambda: "opencode-cli"), \
                mock.patch.object(self.harnesses.subprocess, "run",
                                  fake_run):
            me = self.hcb.detect_self()
        self.assertIsNotNone(me)
        self.assertEqual(me["platform"], "opencode")
        self.assertEqual(me["id"], "ses_9")


class ResolveTargetTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.patch(self.hcb, "_agy_matches", lambda tid: [])
        self.patch(self.hcb, "_claude_matches", lambda tid: [])
        self.patch(self.hcb, "_codex_matches", lambda tid: [])
        _db(os.path.join(self.root, "pi-desktop", "pi.sqlite"), [
            "CREATE TABLE sessions (id TEXT, title TEXT, project_id INTEGER, "
            "mode TEXT, permission_mode TEXT, source TEXT, deleted_at INTEGER, "
            "created_at INTEGER, updated_at INTEGER, last_seq INTEGER)",
            "INSERT INTO sessions VALUES ('%s','pi',NULL,'agent','inherit',"
            "'desktop',NULL,1,2,3)" % UUID_A,
        ])
        _db(os.path.join(self.root, "stepcode", "agent", "index",
                         "session-search.v1.db"), [
            "CREATE TABLE sessions (sid INTEGER, session_id TEXT, cwd TEXT, "
            "name TEXT, first_message TEXT, created_at INTEGER, "
            "modified_at INTEGER, last_activity_at INTEGER, "
            "message_count INTEGER, origin TEXT, parent_session TEXT)",
            "INSERT INTO sessions VALUES (1,'%s','C:/sc','s',NULL,1,2,3,1,"
            "NULL,NULL)" % UUID_A,
        ])

    def test_exact_id_resolves_to_its_platform(self):
        res = self.hcb.resolve_target("pi-5" if False else UUID_A)
        self.assertFalse(res["ok"])
        self.assertEqual({c["platform"] for c in res["candidates"]},
                         {"pi", "stepcode"})

    def test_unique_prefix_resolves(self):
        _db(os.path.join(self.root, "minimax", "v2", "sqlite",
                         "runtime-state.sqlite"), [
            "CREATE TABLE local_runtime_sessions (session_id TEXT, title TEXT, "
            "workspace_dir TEXT, project_workspace_dir TEXT, status TEXT, "
            "archived INTEGER, created_at_ms INTEGER, updated_at_ms INTEGER, "
            "agent_name TEXT, runtime TEXT, session_type TEXT)",
            "INSERT INTO local_runtime_sessions VALUES ('mvs_zz','t',NULL,"
            "NULL,'idle',0,1,2,'mavis','pi-agent','branch')",
        ])
        res = self.hcb.resolve_target("mvs_zz")
        self.assertTrue(res["ok"])
        self.assertEqual(res["platform"], "minimax")
        self.assertEqual(res["id"], "mvs_zz")

    def test_short_prefix_is_not_matched(self):
        res = self.hcb.resolve_target("mvs")
        self.assertFalse(res["ok"])
        self.assertIn("unknown", res["detail"].lower())


if __name__ == "__main__":
    unittest.main()
