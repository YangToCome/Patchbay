# -*- coding: utf-8 -*-
"""Identity resolution: exact ids, unique prefixes, ambiguity refusal.

Covers branch ``fix/identity-and-acc-bindings``:
- Antigravity conversation ids (exact / prefix >= 6 / ambiguity / LIKE escaping)
- Claude session ids (pid, sessionId, unique prefix, duplicate names)
- Codex thread ids (strict rollout filename regex, prefix, ambiguity)
- cross-platform arbitration and the ``record`` unwrapping bug in acc_bindings()
"""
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


def _make_agy_db(path, ids):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path)
    try:
        con.execute("CREATE TABLE conversation_summaries "
                    "(conversation_id TEXT PRIMARY KEY)")
        con.executemany("INSERT INTO conversation_summaries VALUES (?)",
                        [(i,) for i in ids])
        con.commit()
    finally:
        con.close()


class _TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.addCleanup(self.tmp.cleanup)

    def patch(self, obj, name, value):
        p = mock.patch.object(obj, name, value, create=True)
        p.start()
        self.addCleanup(p.stop)


class AgyIdentityTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.hcb = support.load("hcb")
        self.db = os.path.join(self.root, "conversation_summaries.db")
        self.patch(self.hcb, "AGY_DB", self.db)

    def test_exact_id_wins(self):
        _make_agy_db(self.db, ["conv-abcdef", "conv-abcdef-2"])
        self.assertEqual(self.hcb._agy_matches("conv-abcdef-2"),
                         ["conv-abcdef-2"])

    def test_unique_prefix_of_at_least_six(self):
        _make_agy_db(self.db, ["conv-abcdef", "other-xyz"])
        self.assertEqual(self.hcb._agy_matches("conv-a"), ["conv-abcdef"])

    def test_ambiguous_prefix_reports_all(self):
        _make_agy_db(self.db, ["conv-abcdef-1", "conv-abcdef-2"])
        self.assertEqual(sorted(self.hcb._agy_matches("conv-a")),
                         ["conv-abcdef-1", "conv-abcdef-2"])

    def test_prefix_shorter_than_six_is_not_guessed(self):
        _make_agy_db(self.db, ["conv-abcdef"])
        self.assertEqual(self.hcb._agy_matches("conv"), [])

    def test_like_wildcards_are_escaped(self):
        _make_agy_db(self.db, ["abc%def-conv", "abcXdef-conv",
                               "abc_def-conv", "abcYdef-conv"])
        self.assertEqual(self.hcb._agy_matches("abc%de"), ["abc%def-conv"])
        self.assertEqual(self.hcb._agy_matches("abc_de"), ["abc_def-conv"])

    def test_missing_db_is_empty(self):
        self.assertEqual(self.hcb._agy_matches("anything"), [])


class ClaudeIdentityTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.hcb = support.load("hcb")
        self.nc = support.load("claude")
        self.sessions = os.path.join(self.root, "sessions")
        self.patch(self.nc, "SESSIONS_DIR", self.sessions)
        self.patch(self.nc, "USER_SETTINGS_PATH", os.path.join(self.root, "settings.json"))
        self.patch(self.nc, "HOST_SESSIONS_DIR", os.path.join(self.root, "host"))
        self.patch(self.nc, "PROJECTS_DIR", os.path.join(self.root, "projects"))
        self.patch(self.hcb, "_load_native_claude", lambda: self.nc)
        self._session(111, "sid-aaaaaa", "项目分析")
        self._session(222, "sid-bbbbbb", "项目分析")
        self._session(333, "sid-cccccc", "solo")
        self._session(444, "sid-aaaa11", "other")

    def _session(self, pid, sid, name):
        session = dict(sessionId=sid, name=name, cwd=os.path.join(self.root, sid),
                       status="idle", updatedAt=pid, messagingSocketPath="fake-pipe")
        support.write(os.path.join(self.sessions, "%d.json" % pid),
                      json.dumps(session))

    def test_exact_pid(self):
        self.assertEqual(self.nc.find_matches("111")[0]["pid"], 111)

    def test_exact_session_id(self):
        self.assertEqual(self.nc.find_matches("sid-bbbbbb")[0]["pid"], 222)

    def test_unique_session_id_prefix(self):
        self.assertEqual(self.nc.find_matches("sid-cc")[0]["pid"], 333)

    def test_ambiguous_prefix_is_not_resolved(self):
        self.assertEqual(len(self.nc.find_matches("sid-bb")), 1)
        self.assertEqual(len(self.nc.find_matches("sid-aa")), 2)
        self.assertIsNone(self.nc._resolve("sid-aa"))

    def test_duplicate_name_is_refused(self):
        matches = self.nc.find_matches("项目分析")
        self.assertEqual({s["pid"] for s in matches}, {111, 222})
        self.assertIsNone(self.nc._resolve("项目分析"))

    def test_unique_name_is_used(self):
        self.assertEqual(self.nc.find_matches("solo")[0]["pid"], 333)
        self.assertEqual(self.nc._resolve("solo")["pid"], 333)

    def test_hcb_reports_claude_ambiguity(self):
        res = self.hcb.resolve_target("项目分析")
        self.assertFalse(res["ok"])
        self.assertIn("ambiguous", res["detail"].lower())
        self.assertEqual(len(res["candidates"]), 2)


class CodexIdentityTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.hcb = support.load("hcb")
        self.sessions = os.path.join(self.root, "codex")
        self.patch(self.hcb, "CODEX_SESSIONS", self.sessions)

    def _rollout(self, day, uuid, rel="2026/01/02"):
        path = os.path.join(self.sessions, *rel.split("/"),
                            "rollout-%sT00-00-00-%s.jsonl" % (day, uuid))
        support.write(path, "{}\n")
        return path

    def test_exact_thread_id(self):
        self._rollout("2026-01-02", UUID_A)
        self.assertEqual(self.hcb._codex_matches(UUID_A), [UUID_A])

    def test_unique_prefix(self):
        self._rollout("2026-01-02", UUID_A)
        self._rollout("2026-01-03", UUID_B)
        self.assertEqual(self.hcb._codex_matches("aaaaaa"), [UUID_A])

    def test_ambiguous_prefix(self):
        self._rollout("2026-01-02", UUID_A)
        self._rollout("2026-01-03", UUID_B)
        self.assertEqual(sorted(self.hcb._codex_matches("a")),
                         [])
        twin_a = "abcdef01-1111-2222-3333-444444444444"
        twin_b = "abcdef02-1111-2222-3333-444444444444"
        self._rollout("2026-01-04", twin_a)
        self._rollout("2026-01-05", twin_b)
        self.assertEqual(sorted(self.hcb._codex_matches("abcdef")),
                         [twin_a, twin_b])

    def test_date_fragments_do_not_match(self):
        self._rollout("2026-01-02", UUID_A)
        self.assertEqual(self.hcb._codex_matches("2026"), [])
        self.assertEqual(self.hcb._codex_matches("11"), [])
        bad = os.path.join(self.sessions, "2026", "01", "02",
                           "rollout-2026-11-05T00-00-00-not-a-uuid.jsonl")
        support.write(bad, "{}\n")
        self.assertEqual(self.hcb._codex_matches("11"), [])

    def test_duplicate_rollouts_for_same_thread_collapse(self):
        self._rollout("2026-01-02", UUID_A)
        self._rollout("2026-01-03", UUID_A)
        self.assertEqual(self.hcb._codex_matches(UUID_A), [UUID_A])

    def test_rollout_regex_extracts_full_uuid(self):
        path = self._rollout("2026-01-02", UUID_C)
        m = self.hcb.ROLLOUT_RE.match(os.path.basename(path))
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), UUID_C)


class CrossPlatformTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.hcb = support.load("hcb")

    def test_single_platform_hit_resolves_full_id(self):
        self.patch(self.hcb, "_agy_matches", lambda tid: ["conv-full-id"])
        self.patch(self.hcb, "_claude_matches", lambda tid: [])
        self.patch(self.hcb, "_codex_matches", lambda tid: [])
        res = self.hcb.resolve_target("conv-")
        self.assertTrue(res["ok"])
        self.assertEqual(res["platform"], "agy")
        self.assertEqual(res["id"], "conv-full-id")

    def test_cross_platform_hit_is_refused(self):
        self.patch(self.hcb, "_agy_matches", lambda tid: ["conv-full-id"])
        self.patch(self.hcb, "_claude_matches",
                   lambda tid: [{"pid": 7, "sessionId": "sid-7", "name": "x",
                                 "cwd": "C:/x"}])
        self.patch(self.hcb, "_codex_matches", lambda tid: [])
        res = self.hcb.resolve_target("same-prefix")
        self.assertFalse(res["ok"])
        self.assertIn("ambiguous", res["detail"].lower())
        self.assertEqual({c["platform"] for c in res["candidates"]},
                         {"agy", "claude"})

    def test_single_platform_ambiguity_is_refused(self):
        self.patch(self.hcb, "_agy_matches", lambda tid: ["a-1", "a-2"])
        self.patch(self.hcb, "_claude_matches", lambda tid: [])
        self.patch(self.hcb, "_codex_matches", lambda tid: [])
        res = self.hcb.resolve_target("a-")
        self.assertFalse(res["ok"])
        self.assertEqual(len(res["candidates"]), 2)

    def test_unknown_id(self):
        self.patch(self.hcb, "_agy_matches", lambda tid: [])
        self.patch(self.hcb, "_claude_matches", lambda tid: [])
        self.patch(self.hcb, "_codex_matches", lambda tid: [])
        res = self.hcb.resolve_target("nope")
        self.assertFalse(res["ok"])
        self.assertIn("unknown", res["detail"].lower())

    def test_resolve_platform_wrapper(self):
        self.patch(self.hcb, "resolve_target",
                   lambda tid: {"ok": True, "platform": "codex",
                                "id": UUID_A})
        self.assertEqual(self.hcb._resolve_platform("aaaaaa"), "codex")


class AccBindingsTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.ns = support.load("sessions")
        self.acc = os.path.join(self.root, "acc", "workspaces")
        self.patch(self.ns, "ACC_DATA", self.acc)

    def test_nested_record_is_unwrapped(self):
        ws = os.path.join(self.acc, "workspace_W1")
        support.write(os.path.join(ws, "state", "session", "a.json"),
                      '{"record": {"sessionId": "sess-1", '
                      '"participantId": "part-1"}}\n')
        support.write(os.path.join(ws, "ephemeral", "session", "b.json"),
                      '{"sessionId": "sess-2", "participantId": "part-2"}\n')
        support.write(os.path.join(ws, "bindings", "one.json"),
                      '{"harnessSessionId": "conv-1", '
                      '"accSessionId": "sess-1", "generation": "g1"}\n')
        support.write(os.path.join(ws, "bindings", "two.json"),
                      '{"harnessSessionId": "conv-2", '
                      '"accSessionId": "sess-2", "generation": "g2"}\n')
        bindings = self.ns.acc_bindings()
        self.assertEqual(bindings["conv-1"]["participant"], "part-1")
        self.assertEqual(bindings["conv-2"]["participant"], "part-2")
        self.assertEqual(bindings["conv-1"]["workspace"], "workspace_W1")

    def test_unknown_binding_stays_none(self):
        ws = os.path.join(self.acc, "workspace_W2")
        support.write(os.path.join(ws, "bindings", "x.json"),
                      '{"harnessSessionId": "conv-x", '
                      '"accSessionId": "missing"}\n')
        self.assertIsNone(self.ns.acc_bindings()["conv-x"]["participant"])


if __name__ == "__main__":
    unittest.main()
