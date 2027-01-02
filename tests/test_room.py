# -*- coding: utf-8 -*-
"""Multi-agent room bus (``hcb room`` / alias ``hcb group``).

Covers branch ``feature/multi-agent-room-bus``:
- room create / join / leave / list / info, including bare-id platform
  resolution and room-name path-traversal refusal
- 1:N broadcast and directed ``--to`` delivery, monotonic ``seq``, sender
  exclusion, room envelope injection, pull-only members recorded as
  ``stored_for_pull`` without breaking the other members
- anti-loop: ``--reply-to`` increments ``hop`` and extends ``callerChain``,
  exceeding ``maxHops`` is refused with ``hop_limit_exceeded``, and
  ``--idempotency-key`` de-duplicates instead of pushing twice
- cursors: ``inbox`` is read-only unless ``--ack``, and ``--wait`` long
  polling picks up a message written by another thread
- concurrent ``room send`` keeps ``seq`` strictly continuous
"""
import io
import contextlib
import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

import support


class _RoomCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.addCleanup(self.tmp.cleanup)
        # 宿主 harness 注入的自身份变量会让 detect_self() 认出别的平台，
        # 单测必须与宿主环境隔离
        patcher = mock.patch.dict(os.environ, support.clean_env(), clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.dict(os.environ, {"HCB_HOME": self.home},
                                  clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.room = support.load("room")
        self.hcb = support.load("hcb")

    def capture(self, func, *args, **kwargs):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = func(*args, **kwargs)
        return code, buf.getvalue()

    def cli(self, argv):
        args = self.hcb.build_parser().parse_args(argv)
        return self.capture(self.hcb.do_room, args)


class RoomManagementTests(_RoomCase):
    def test_create_writes_meta(self):
        meta = self.room.create_room("demo", topic="hello", max_hops=3)
        self.assertEqual(meta["schema"], 1)
        self.assertEqual(meta["room"], "demo")
        self.assertEqual(meta["topic"], "hello")
        self.assertEqual(meta["maxHops"], 3)
        path = os.path.join(self.home, "rooms", "demo", "meta.json")
        self.assertTrue(os.path.isfile(path))
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["room"], "demo")

    def test_invalid_room_name_is_refused(self):
        for name in ("../evil", "a/b", "", ".hidden", "x" * 65):
            with self.assertRaises(self.room.RoomError):
                self.room.create_room(name)

    def test_cli_refuses_path_traversal(self):
        code, out = self.cli(["room", "create", "../evil"])
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertEqual(payload["status"], "failed")
        self.assertEqual(payload["detail"]["reason"], "invalid_room_name")

    def test_join_and_leave_members(self):
        self.room.create_room("demo")
        meta = self.room.join_room("demo", [{"key": "claude:abc",
                                              "platform": "claude",
                                              "id": "abc"}])
        self.assertEqual([m["key"] for m in meta["members"]], ["claude:abc"])
        res = self.room.leave_room("demo", [{"key": "claude:abc"}])
        self.assertEqual(res["removed"], 1)
        self.assertEqual(res["meta"]["members"], [])

    def test_join_is_idempotent(self):
        self.room.create_room("demo")
        member = {"key": "pi:pi-1", "platform": "pi", "id": "pi-1"}
        self.room.join_room("demo", [member])
        meta = self.room.join_room("demo", [member])
        self.assertEqual(len(meta["members"]), 1)

    def test_bare_id_resolves_platform(self):
        with mock.patch.object(self.hcb, "resolve_target",
                               return_value={"ok": True, "platform": "claude",
                                             "id": "abc"}):
            spec = self.hcb._room_resolve_member("abc")
        self.assertEqual(spec["key"], "claude:abc")
        self.assertEqual(spec["platform"], "claude")

    def test_explicit_platform_id_is_kept(self):
        spec = self.hcb._room_resolve_member("zcode:sess_1")
        self.assertEqual(spec["key"], "zcode:sess_1")
        self.assertEqual(spec["platform"], "zcode")

    def test_unknown_bare_id_stays_a_bare_member(self):
        with mock.patch.object(self.hcb, "resolve_target",
                               return_value={"ok": False, "detail": "x"}):
            spec = self.hcb._room_resolve_member("unknown-id")
        self.assertEqual(spec["key"], "unknown-id")
        self.assertIsNone(spec["platform"])

    def test_list_and_info_report_members_and_cursors(self):
        self.room.create_room("demo", topic="t")
        self.room.join_room("demo", [{"key": "claude:abc",
                                      "platform": "claude", "id": "abc"}])
        rooms = self.room.list_rooms()
        self.assertEqual(rooms[0]["room"], "demo")
        self.assertEqual(rooms[0]["members"], 1)
        self.assertEqual(rooms[0]["topic"], "t")
        info = self.room.room_info("demo")
        self.assertEqual(info["cursors"][0]["member"], "claude:abc")
        self.assertEqual(info["cursors"][0]["lastAckSeq"], 0)

    def test_info_of_missing_room_fails(self):
        code, out = self.cli(["room", "info", "nope"])
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertEqual(payload["status"], "failed")


class BroadcastTests(_RoomCase):
    def setUp(self):
        super().setUp()
        self.room.create_room("demo", members=[
            {"key": "claude:abc", "platform": "claude", "id": "abc"},
            {"key": "pi:pi-1", "platform": "pi", "id": "pi-1"},
            {"key": "minimax:mvs-1", "platform": "minimax", "id": "mvs-1"},
        ])
        self.pushed = []

    def pusher(self, member, payload):
        self.pushed.append((member["key"], payload["body"]))
        if member["platform"] == "claude":
            return {"delivery": "sent", "channel": "claude-pipe"}
        return {"delivery": "stored_for_pull"}

    def test_seq_is_monotonic_and_sender_is_excluded(self):
        first = self.room.send_event("demo", "one", sender="claude:abc",
                                     pusher=self.pusher)
        self.assertEqual([m for m, _ in self.pushed],
                         ["pi:pi-1", "minimax:mvs-1"])
        self.pushed = []
        second = self.room.send_event("demo", "two", sender="claude:abc",
                                      pusher=self.pusher)
        self.assertEqual(first["seq"], 1)
        self.assertEqual(second["seq"], 2)
        pushed_members = [m for m, _ in self.pushed]
        self.assertNotIn("claude:abc", pushed_members)

    def test_pull_members_are_stored_for_pull_without_error(self):
        verdict = self.room.send_event("demo", "hi", sender="claude:abc",
                                       pusher=self.pusher)
        by_member = {d["member"]: d for d in verdict["deliveries"]}
        self.assertEqual(by_member["pi:pi-1"]["delivery"], "stored_for_pull")
        self.assertEqual(by_member["minimax:mvs-1"]["delivery"],
                         "stored_for_pull")
        self.assertEqual(verdict["status"], "queued")
        self.assertTrue(verdict["ok"])

    def test_realtime_delivery_upgrades_status_to_sent(self):
        verdict = self.room.send_event("demo", "hi", sender="minimax:mvs-1",
                                       pusher=self.pusher)
        by_member = {d["member"]: d for d in verdict["deliveries"]}
        self.assertEqual(by_member["claude:abc"]["delivery"], "sent")
        self.assertEqual(verdict["status"], "sent")

    def test_push_body_carries_the_room_envelope(self):
        self.room.send_event("demo", "hello", sender="claude:abc",
                             pusher=self.pusher)
        body = self.pushed[0][1]
        self.assertTrue(body.startswith("[hcb room=demo seq=1 "
                                        "from=claude:abc hop=1/4"))
        self.assertIn("--reply-to evt_", body)
        self.assertIn("hello", body)

    def test_directed_send_only_reaches_the_named_member(self):
        verdict = self.room.send_event("demo", "psst", sender="claude:abc",
                                       to=["pi:pi-1"], pusher=self.pusher)
        self.assertEqual([d["member"] for d in verdict["deliveries"]],
                         ["pi:pi-1"])
        self.assertEqual([m for m, _ in self.pushed], ["pi:pi-1"])

    def test_no_push_marks_every_target_as_pull_only(self):
        verdict = self.room.send_event("demo", "hi", sender="claude:abc",
                                       no_push=True, pusher=self.pusher)
        self.assertEqual({d["delivery"] for d in verdict["deliveries"]},
                         {"stored_pull_only"})
        self.assertEqual(verdict["status"], "queued")
        self.assertEqual(self.pushed, [])

    def test_event_is_persisted_even_without_push(self):
        self.room.send_event("demo", "persisted", sender="claude:abc",
                             no_push=True)
        events = self.room.read_events("demo")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["body"], "persisted")
        self.assertEqual(events[0]["seq"], 1)
        self.assertEqual(events[0]["kind"], "message")


class AntiLoopTests(_RoomCase):
    def setUp(self):
        super().setUp()
        self.room.create_room("demo", max_hops=2, members=[
            {"key": "claude:abc", "platform": "claude", "id": "abc"},
            {"key": "pi:pi-1", "platform": "pi", "id": "pi-1"},
        ])

    def test_reply_to_increments_hop_and_extends_caller_chain(self):
        first = self.room.send_event("demo", "one", sender="claude:abc")
        reply = self.room.send_event("demo", "two", sender="pi:pi-1",
                                     reply_to=first["eventId"])
        self.assertEqual(reply["detail"]["hop"], 2)
        self.assertEqual(reply["detail"]["callerChain"],
                         ["claude:abc", "pi:pi-1"])
        self.assertEqual(self.room.read_events("demo")[1]["replyTo"],
                         first["eventId"])

    def test_hop_limit_is_refused_without_writing(self):
        first = self.room.send_event("demo", "one", sender="claude:abc")
        second = self.room.send_event("demo", "two", sender="pi:pi-1",
                                      reply_to=first["eventId"])
        verdict = self.room.send_event("demo", "three", sender="claude:abc",
                                       reply_to=second["eventId"])
        self.assertFalse(verdict["ok"])
        self.assertEqual(verdict["status"], "failed")
        self.assertEqual(verdict["detail"]["reason"], "hop_limit_exceeded")
        self.assertEqual(verdict["detail"]["hop"], 3)
        self.assertEqual(verdict["detail"]["maxHops"], 2)
        self.assertEqual(len(self.room.read_events("demo")), 2)

    def test_cli_hop_limit_exits_with_code_two(self):
        code, out = self.cli(["room", "send", "demo", "one",
                               "--from", "claude:abc"])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        code, out = self.cli(["room", "send", "demo", "two",
                               "--from", "pi:pi-1", "--no-push",
                               "--reply-to", payload["eventId"]])
        payload = json.loads(out)
        self.assertEqual(payload["detail"]["hop"], 2)
        code, out = self.cli(["room", "send", "demo", "three",
                               "--from", "claude:abc",
                               "--reply-to", payload["eventId"]])
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertEqual(payload["status"], "failed")
        self.assertEqual(payload["detail"]["reason"], "hop_limit_exceeded")

    def test_idempotency_key_dedupes_without_a_second_push(self):
        pushed = []

        def pusher(member, payload):
            pushed.append(member["key"])
            return {"delivery": "sent", "channel": "test"}

        first = self.room.send_event("demo", "same", sender="claude:abc",
                                     idempotency_key="k1", pusher=pusher)
        second = self.room.send_event("demo", "same", sender="claude:abc",
                                      idempotency_key="k1", pusher=pusher)
        self.assertEqual(second["eventId"], first["eventId"])
        self.assertEqual(second["seq"], first["seq"])
        self.assertTrue(second["detail"]["deduped"])
        self.assertEqual(len(self.room.read_events("demo")), 1)
        self.assertEqual(pushed, ["pi:pi-1"])


class CursorAndWaitTests(_RoomCase):
    def setUp(self):
        super().setUp()
        self.room.create_room("demo", members=[
            {"key": "claude:abc", "platform": "claude", "id": "abc"},
            {"key": "claude:def", "platform": "claude", "id": "def"},
        ])

    def test_inbox_is_read_only_until_acked(self):
        self.room.send_event("demo", "one", sender="claude:def")
        events, next_seq, cursor = self.room.inbox_events(
            "demo", key="claude:abc", sid="abc")
        self.assertEqual(len(events), 1)
        self.assertEqual(cursor, 0)
        self.assertEqual(self.room.read_cursor("demo", "claude:abc")
                         ["lastAckSeq"], 0)
        events, next_seq, cursor = self.room.inbox_events(
            "demo", key="claude:abc", sid="abc", ack=True)
        self.assertEqual(self.room.read_cursor("demo", "claude:abc")
                         ["lastAckSeq"], 1)
        events, next_seq, cursor = self.room.inbox_events(
            "demo", key="claude:abc", sid="abc")
        self.assertEqual(events, [])
        self.assertEqual(next_seq, 1)

    def test_directed_message_is_invisible_to_others(self):
        self.room.send_event("demo", "psst", sender="claude:abc",
                             to=["claude:def"])
        events, _, _ = self.room.inbox_events("demo", key="claude:def",
                                               sid="def")
        self.assertEqual(len(events), 1)
        events, _, _ = self.room.inbox_events("demo", key="claude:zzz",
                                               sid="zzz")
        self.assertEqual(events, [])

    def test_since_reads_without_a_member(self):
        self.room.send_event("demo", "one", sender="claude:abc")
        events, _, _ = self.room.inbox_events("demo", since=0)
        self.assertEqual(len(events), 1)
        events, _, _ = self.room.inbox_events("demo", since=1)
        self.assertEqual(events, [])

    def test_wait_picks_up_a_message_written_by_another_thread(self):
        def writer():
            time.sleep(0.2)
            self.room.send_event("demo", "late", sender="claude:def")

        thread = threading.Thread(target=writer)
        thread.start()
        started = time.time()
        events, next_seq, _ = self.room.inbox_events(
            "demo", key="claude:abc", sid="abc", wait=5, ack=True)
        elapsed = time.time() - started
        thread.join()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["body"], "late")
        self.assertLess(elapsed, 4)

    def test_wait_returns_empty_after_the_deadline(self):
        started = time.time()
        events, _, _ = self.room.inbox_events("demo", key="claude:abc",
                                               sid="abc", wait=1)
        self.assertEqual(events, [])
        self.assertLess(time.time() - started, 4)

    def test_cli_inbox_requires_a_member_or_since(self):
        code, out = self.cli(["room", "inbox", "demo"])
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertEqual(payload["detail"]["reason"], "member_required")


class ConcurrencyTests(_RoomCase):
    def test_concurrent_sends_keep_seq_continuous(self):
        self.room.create_room("demo", members=[
            {"key": "pi:pi-1", "platform": "pi", "id": "pi-1"}])
        errors = []

        def worker(index):
            try:
                self.room.send_event("demo", "m%d" % index,
                                     sender="claude:abc")
            except Exception as exc:  # pragma: no cover - 只在失败时记录
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,))
                   for i in range(10)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        events = self.room.read_events("demo")
        seqs = sorted(e["seq"] for e in events)
        self.assertEqual(seqs, list(range(1, 11)))
        self.assertEqual(len({e["eventId"] for e in events}), 10)


class CliRoomTests(_RoomCase):
    def test_group_alias_is_accepted(self):
        args = self.hcb.build_parser().parse_args(["group", "list"])
        self.assertEqual(args.cmd, "group")

    def test_room_create_and_list(self):
        code, out = self.cli(["room", "create", "demo", "--topic", "hi",
                               "--members", "pi:pi-1"])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(payload["status"], "created")
        self.assertEqual(payload["members"], ["pi:pi-1"])
        code, out = self.cli(["room", "list", "--json"])
        payload = json.loads(out)
        self.assertEqual(payload["rooms"][0]["room"], "demo")

    def test_room_send_returns_deliveries(self):
        self.cli(["room", "create", "demo", "--members", "pi:pi-1,claude:abc"])
        code, out = self.cli(["room", "send", "demo", "hello",
                               "--from", "claude:abc", "--no-push"])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(payload["action"], "room")
        self.assertEqual(payload["status"], "queued")
        self.assertEqual(payload["seq"], 1)
        self.assertTrue(payload["eventId"].startswith("evt_"))
        self.assertEqual({d["delivery"] for d in payload["deliveries"]},
                         {"stored_pull_only"})

    def test_desktop_hold_keeps_room_event_and_reports_failed_push(self):
        # Run the actual native child with an isolated registry and no key.
        env = dict(HOME=self.home, USERPROFILE=self.home, LOCALAPPDATA=self.home)
        support.write(os.path.join(self.home, ".claude", "sessions", "7.json"),
                      json.dumps(dict(sessionId="abc", entrypoint="claude-desktop",
                                      messagingSocketPath="fake-pipe")))
        support.write(os.path.join(self.home, ".claude", "settings.json"),
                      '{"crossSessionInbound":"hold"}')
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(self.hcb, "_claude_matches", return_value=[]):
            self.cli(["room", "create", "demo", "--members", "pi:pi-1,claude:abc"])
            _, out = self.cli(["room", "send", "demo", "hello", "--from", "pi:pi-1"])
        delivery, = json.loads(out)["deliveries"]
        self.assertEqual(delivery["delivery"], "failed")
        self.assertEqual(self.room.read_events("demo")[0]["body"], "hello")
        self.assertIsInstance(delivery["detail"], dict)
        self.assertEqual(delivery["detail"]["reason"],
                         "claude_desktop_inbound_held_unsupported")

    def test_room_send_to_directed_member(self):
        self.cli(["room", "create", "demo", "--members", "pi:pi-1,claude:abc"])
        code, out = self.cli(["room", "send", "demo", "psst",
                               "--from", "claude:abc", "--to", "pi:pi-1",
                               "--no-push"])
        payload = json.loads(out)
        self.assertEqual([d["member"] for d in payload["deliveries"]],
                         ["pi:pi-1"])

    def test_room_history_returns_events(self):
        self.cli(["room", "create", "demo", "--members", "pi:pi-1"])
        self.cli(["room", "send", "demo", "one", "--from", "claude:abc"])
        code, out = self.cli(["room", "history", "demo"])
        payload = json.loads(out)
        self.assertEqual(len(payload["messages"]), 1)
        self.assertEqual(payload["messages"][0]["body"], "one")

    def test_room_join_without_member_uses_self_identity(self):
        self.cli(["room", "create", "demo"])
        with mock.patch.object(self.hcb, "detect_self",
                               return_value={"platform": "claude",
                                             "id": "me-1"}):
            code, out = self.cli(["room", "join", "demo"])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(payload["members"], ["claude:me-1"])


class RoomRoleTests(_RoomCase):
    def test_create_members_accepts_at_role_sugar(self):
        code, out = self.cli([
            "room", "create", "roles", "--members",
            "agy:id1@主控,claude:id2@审查员",
        ])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(payload["status"], "created")
        meta = self.room.read_meta("roles")
        roles = {m["key"]: m.get("role") for m in meta["members"]}
        self.assertEqual(roles, {"agy:id1": "主控",
                                 "claude:id2": "审查员"})

    def test_join_role_and_existing_custom_role_is_preserved(self):
        self.cli(["room", "create", "roles"])
        code, out = self.cli([
            "room", "join", "roles", "codex:id3", "--role", "执行者",
        ])
        self.assertEqual(code, 0)
        meta = self.room.read_meta("roles")
        self.assertEqual(meta["members"][0]["role"], "执行者")
        code, out = self.cli(["room", "role", "roles", "codex:id3", "首相"])
        self.assertEqual(code, 0)
        code, out = self.cli(["room", "join", "roles", "codex:id3"])
        self.assertEqual(code, 0)
        meta = self.room.read_meta("roles")
        self.assertEqual(meta["members"][0]["role"], "首相")

    def test_room_role_command_updates_meta_and_persists(self):
        self.room.create_room("roles", members=[
            {"key": "claude:id2", "platform": "claude", "id": "id2"},
        ])
        code, out = self.cli(["room", "role", "roles", "claude:id2", "首相"])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["action"], "room")
        self.assertEqual(payload["status"], "updated")
        self.assertEqual(payload["role"], "首相")
        self.assertEqual(payload["member"], "claude:id2")
        meta = self.room.read_meta("roles")
        self.assertEqual(meta["members"][0]["role"], "首相")
        code, out = self.cli(["room", "role", "roles", "claude:nope", "主控"])
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertEqual(payload["status"], "failed")

    def test_set_member_role_rejects_empty_overlong_and_missing(self):
        self.room.create_room("roles", members=[
            {"key": "claude:id2", "platform": "claude", "id": "id2"},
        ])
        with self.assertRaises(self.room.RoomError):
            self.room.set_member_role("roles", "claude:id2", "")
        with self.assertRaises(self.room.RoomError):
            self.room.set_member_role("roles", "claude:id2", "超" * 41)
        with self.assertRaises(self.room.RoomError):
            self.room.set_member_role("roles", "claude:nope", "主控")
        with self.assertRaises(self.room.RoomError):
            self.room.set_member_role("missing", "claude:id2", "主控")

    def test_set_member_role_accepts_reset_aliases(self):
        self.room.create_room("roles", members=[
            {"key": "claude:id2", "platform": "claude", "id": "id2"},
        ])
        aliases = ("member", "auto", "default", "Member")
        for alias in aliases:
            code, _ = self.cli(["room", "role", "roles", "claude:id2", "首相"])
            self.assertEqual(code, 0)
            code, out = self.cli(["room", "role", "roles", "claude:id2", alias])
            payload = json.loads(out)
            self.assertEqual(code, 0, alias)
            self.assertEqual(payload["role"], "member", alias)
            meta = self.room.read_meta("roles")
            self.assertEqual(meta["members"][0]["role"], "member", alias)
        # Blank roles must still be rejected to prevent accidental submits.
        for blank in ("", "   "):
            with self.assertRaises(self.room.RoomError):
                self.room.set_member_role("roles", "claude:id2", blank)

    def test_send_role_is_recorded_and_syncs_member_role(self):
        self.room.create_room("roles", members=[
            {"key": "agy:id1", "platform": "agy", "id": "id1"},
        ])
        code, out = self.cli([
            "room", "send", "roles", "hello", "--from", "agy:id1",
            "--role", "主控", "--no-push",
        ])
        self.assertEqual(code, 0)
        events = self.room.read_events("roles")
        self.assertEqual(events[0]["role"], "主控")
        meta = self.room.read_meta("roles")
        self.assertEqual(meta["members"][0]["role"], "主控")
        # A later send without --role snapshots the member's current role.
        self.room.send_event("roles", "again", sender="agy:id1", no_push=True)
        events = self.room.read_events("roles")
        self.assertEqual(events[1]["role"], "主控")


class RoomGovernanceTests(_RoomCase):
    def test_default_permissions_and_presets_on_add(self):
        self.assertEqual(self.room.DEFAULT_PERMISSIONS, {
            "accessLevel": "member", "canSend": True,
            "canMentionAll": True, "allowResume": False})
        self.assertEqual(self.room.PERMISSION_PRESETS["admin"], {
            "accessLevel": "admin", "canSend": True,
            "canMentionAll": True, "allowResume": True})
        self.assertEqual(self.room.PERMISSION_PRESETS["observer"], {
            "accessLevel": "observer", "canSend": False,
            "canMentionAll": False, "allowResume": False})
        meta = self.room.create_room("gov", members=[
            {"platform": "codex", "id": "t1", "model": "gpt-5.4",
             "role": "执行", "permissions": {"accessLevel": "admin"}},
            {"platform": "claude", "id": "c1"},
        ])
        by_key = {m["key"]: m for m in meta["members"]}
        codex = by_key["codex:t1"]
        self.assertEqual(codex["model"], "gpt-5.4")
        self.assertEqual(codex["role"], "执行")
        self.assertTrue(codex["permissions"]["allowResume"])
        claude = by_key["claude:c1"]
        self.assertEqual(claude["model"], "")
        self.assertEqual(claude["permissions"],
                         self.room.DEFAULT_PERMISSIONS)

    def test_read_meta_backfills_legacy_permissions(self):
        self.room.create_room("legacy")
        path = os.path.join(self.home, "rooms", "legacy", "meta.json")
        raw = {"schema": 1, "room": "legacy", "topic": "", "maxHops": 4,
               "members": [{"key": "codex:old", "platform": "codex",
                            "id": "old", "role": "member", "push": True}]}
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(raw, fh)
        meta = self.room.read_meta("legacy")
        member = meta["members"][0]
        self.assertEqual(member["permissions"],
                         self.room.DEFAULT_PERMISSIONS)
        self.assertEqual(member["model"], "")

    def test_update_room_and_validation(self):
        self.room.create_room("gov", topic="old", max_hops=3)
        meta = self.room.update_room("gov", topic="new", max_hops=6)
        self.assertEqual(meta["topic"], "new")
        self.assertEqual(meta["maxHops"], 6)
        meta = self.room.update_room("gov", topic="")
        self.assertEqual(meta["topic"], "")
        self.assertEqual(meta["maxHops"], 6)
        for bad in (0, -1, "x", True, 1.5, 1001):
            with self.subTest(bad=bad), self.assertRaises(self.room.RoomError):
                self.room.update_room("gov", max_hops=bad)
        with self.assertRaises(self.room.RoomError):
            self.room.update_room("gov", topic=123)
        with self.assertRaises(self.room.RoomError):
            self.room.update_room("missing", topic="x")

    def test_delete_room_is_whitelisted(self):
        self.room.create_room("demo")
        self.room.create_room("keep")
        res = self.room.delete_room("demo")
        self.assertTrue(res["deleted"])
        self.assertFalse(os.path.exists(
            os.path.join(self.home, "rooms", "demo")))
        self.assertTrue(os.path.isdir(
            os.path.join(self.home, "rooms", "keep")))
        for bad in ("../evil", "a/b", "", ".hidden", "x" * 65):
            with self.subTest(bad=bad), self.assertRaises(self.room.RoomError):
                self.room.delete_room(bad)
        with self.assertRaises(self.room.RoomError):
            self.room.delete_room("missing")

    def test_set_member_config_updates_fields(self):
        self.room.create_room("gov", members=[
            {"platform": "claude", "id": "id2"},
        ])
        entry = self.room.set_member_config(
            "gov", "claude:id2", role="首相", model="gpt-5.4",
            push=False, permissions={"accessLevel": "observer"})
        self.assertEqual(entry["role"], "首相")
        self.assertEqual(entry["model"], "gpt-5.4")
        self.assertFalse(entry["push"])
        self.assertEqual(entry["permissions"], {
            "accessLevel": "observer", "canSend": False,
            "canMentionAll": False, "allowResume": False})
        entry = self.room.set_member_config(
            "gov", "claude:id2", permissions={
                "accessLevel": "admin", "canSend": False})
        self.assertEqual(entry["permissions"], {
            "accessLevel": "admin", "canSend": False,
            "canMentionAll": True, "allowResume": True})
        self.assertEqual(entry["role"], "首相")
        entry = self.room.set_member_config("gov", "claude:id2", model="")
        self.assertEqual(entry["model"], "")
        entry = self.room.set_member_config(
            "gov", "claude:id2", role="default")
        self.assertEqual(entry["role"], "member")
        persisted = self.room.read_meta("gov")["members"][0]
        self.assertEqual(persisted["permissions"]["accessLevel"], "admin")
        self.assertFalse(persisted["push"])

    def test_set_member_config_validates(self):
        self.room.create_room("gov", members=[
            {"platform": "claude", "id": "id2"},
        ])
        bad_calls = (
            dict(role=""), dict(role="超" * 41), dict(model="x" * 81),
            dict(model=123), dict(model="bad\nmodel"), dict(push="yes"),
            dict(permissions="observer"),
            dict(permissions={"accessLevel": "god"}),
            dict(permissions={"canSend": 1}),
            dict(permissions={"canMentionAll": "false"}),
        )
        for kwargs in bad_calls:
            with self.subTest(kwargs=kwargs), \
                    self.assertRaises(self.room.RoomError):
                self.room.set_member_config("gov", "claude:id2", **kwargs)
        with self.assertRaises(self.room.RoomError):
            self.room.set_member_config("gov", "claude:nope", role="主控")
        with self.assertRaises(self.room.RoomError):
            self.room.set_member_config("missing", "claude:id2", role="主控")

    def test_set_member_config_persists_reasoning_effort_and_clears(self):
        self.assertEqual(self.room.VALID_REASONING_EFFORTS,
                         ("", "low", "medium", "high", "xhigh", "max"))
        self.room.create_room("gov", members=[
            {"platform": "claude", "id": "id2"},
        ])
        entry = self.room.set_member_config(
            "gov", "claude:id2", reasoning_effort="high")
        self.assertEqual(entry["reasoningEffort"], "high")
        persisted = self.room.read_meta("gov")["members"][0]
        self.assertEqual(persisted["reasoningEffort"], "high")
        entry = self.room.set_member_config(
            "gov", "claude:id2", reasoning_effort="max")
        self.assertEqual(entry["reasoningEffort"], "max")
        entry = self.room.set_member_config(
            "gov", "claude:id2", reasoning_effort="")
        self.assertEqual(entry["reasoningEffort"], "")
        persisted = self.room.read_meta("gov")["members"][0]
        self.assertEqual(persisted["reasoningEffort"], "")
        # model/other fields remain untouched when only effort changes
        self.assertEqual(persisted["role"], "member")

    def test_set_member_config_validates_reasoning_effort(self):
        self.room.create_room("gov", members=[
            {"platform": "claude", "id": "id2"},
        ])
        for bad in ("ultra", "HIGH", " high", "high ", 1, True, []):
            with self.subTest(bad=bad), self.assertRaises(self.room.RoomError):
                self.room.set_member_config(
                    "gov", "claude:id2", reasoning_effort=bad)

    def test_set_member_config_persists_custom_avatar_and_clears_it(self):
        self.room.create_room("gov", members=[
            {"platform": "claude", "id": "id2"},
        ])
        avatar = "/api/rooms/gov/avatars/claude_id2-ab12cd34ef56.png?v=123"
        entry = self.room.set_member_config(
            "gov", "claude:id2", avatar=avatar)
        self.assertEqual(entry["avatar"], avatar)
        self.assertEqual(self.room.read_meta("gov")["members"][0]["avatar"],
                         avatar)
        entry = self.room.set_member_config("gov", "claude:id2", avatar="")
        self.assertEqual(entry["avatar"], "")
        self.assertEqual(self.room.read_meta("gov")["members"][0]["avatar"],
                         "")

    def test_set_member_config_rejects_external_or_malformed_avatar_urls(self):
        self.room.create_room("gov", members=[
            {"platform": "claude", "id": "id2"},
        ])
        for bad in (
                "https://evil.example/avatar.png",
                "data:image/png;base64,AA==",
                "/api/rooms/other/avatars/claude_id2-ab12cd34ef56.png?v=1",
                "/api/rooms/gov/avatars/../meta.json",
                "/api/rooms/gov/avatars/claude_id2.png",
                "x" * 300, 1, None):
            if bad is None:
                continue  # None means leave the existing value unchanged.
            with self.subTest(bad=bad), self.assertRaises(self.room.RoomError):
                self.room.set_member_config(
                    "gov", "claude:id2", avatar=bad)

    def test_send_permission_guards(self):
        self.room.create_room("gov", members=[
            {"platform": "claude", "id": "obs",
             "permissions": {"accessLevel": "observer"}},
            {"platform": "claude", "id": "quiet",
             "permissions": {"accessLevel": "member",
                             "canMentionAll": False}},
            {"platform": "claude", "id": "adm",
             "permissions": {"accessLevel": "admin"}},
        ])
        blocked = self.room.send_event(
            "gov", "hi", sender="claude:obs", no_push=True)
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["status"], "failed")
        self.assertEqual(blocked["detail"]["reason"],
                         "member_send_forbidden")
        blocked = self.room.send_event(
            "gov", "hi all", sender="claude:quiet", no_push=True)
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["detail"]["reason"],
                         "member_broadcast_forbidden")
        self.assertEqual(self.room.read_events("gov"), [])
        directed = self.room.send_event(
            "gov", "only adm", sender="claude:quiet", to=["claude:adm"],
            no_push=True)
        self.assertTrue(directed["ok"])
        self.assertEqual(len(self.room.read_events("gov")), 1)
        ok = self.room.send_event(
            "gov", "all hands", sender="claude:adm", no_push=True)
        self.assertTrue(ok["ok"])
        human = self.room.send_event(
            "gov", "human", sender="user:ui", no_push=True)
        self.assertTrue(human["ok"])
        self.assertEqual(len(self.room.read_events("gov")), 3)

    def test_fan_out_respects_allow_resume(self):
        targets = [
            {"key": "claude:obs", "platform": "claude", "id": "obs",
             "permissions": {"accessLevel": "observer", "canSend": False,
                             "canMentionAll": False, "allowResume": False}},
            {"key": "claude:adm", "platform": "claude", "id": "adm",
             "permissions": {"accessLevel": "admin", "canSend": True,
                             "canMentionAll": True, "allowResume": True}},
            {"key": "claude:legacy", "platform": "claude", "id": "legacy"},
        ]
        seen = {}

        def pusher(member, payload):
            seen[member["key"]] = payload.get("resume")
            return {"delivery": "sent"}

        self.room.fan_out("demo", {"eventId": "evt_1", "body": "hi"},
                          targets, resume=True, pusher=pusher)
        self.assertEqual(seen, {"claude:obs": False, "claude:adm": True,
                                "claude:legacy": True})
        seen.clear()
        self.room.fan_out("demo", {"eventId": "evt_1", "body": "hi"},
                          targets, resume=True, pusher=pusher,
                          force_resume=True)
        self.assertEqual(seen, {"claude:obs": True, "claude:adm": True,
                                "claude:legacy": True})



class FanOutParallelTests(_RoomCase):
    """并发扇出与异步落盘：慢速冷唤醒不得阻塞在线成员与 HTTP 响应。"""

    def test_parallel_fanout_runs_pushers_concurrently_and_keeps_order(self):
        targets = [
            {"key": "claude:a", "platform": "claude", "id": "a", "push": True},
            {"key": "claude:b", "platform": "claude", "id": "b", "push": True},
            {"key": "claude:c", "platform": "claude", "id": "c", "push": True},
        ]
        barrier = threading.Barrier(len(targets))

        def pusher(member, payload):
            # 串行实现会在这里超时；并发实现三路同时到达后放行。
            barrier.wait(timeout=2)
            return {"delivery": "sent", "channel": "fake"}

        deliveries = self.room.fan_out(
            "demo", {"eventId": "evt_1", "seq": 1, "body": "hi"}, targets,
            pusher=pusher)
        self.assertEqual([d["member"] for d in deliveries],
                         ["claude:a", "claude:b", "claude:c"])
        self.assertEqual([d["delivery"] for d in deliveries],
                         ["sent", "sent", "sent"])

    def test_parallel_fanout_isolates_one_member_exception(self):
        targets = [
            {"key": "claude:wait", "platform": "claude", "id": "wait"},
            {"key": "claude:boom", "platform": "claude", "id": "boom"},
            {"key": "claude:ok", "platform": "claude", "id": "ok"},
        ]
        boom_ran = threading.Event()

        def pusher(member, payload):
            if member["key"] == "claude:boom":
                boom_ran.set()
                raise RuntimeError("pipe exploded")
            boom_ran.wait(timeout=2)
            return {"delivery": "sent"}

        deliveries = self.room.fan_out(
            "demo", {"eventId": "evt_1", "seq": 1, "body": "hi"}, targets,
            pusher=pusher)
        self.assertEqual([d["member"] for d in deliveries],
                         ["claude:wait", "claude:boom", "claude:ok"])
        self.assertEqual([d["delivery"] for d in deliveries],
                         ["sent", "failed", "sent"])
        self.assertEqual(deliveries[1]["detail"]["reason"],
                         "room_push_exception")
        self.assertIn("pipe exploded", deliveries[1]["detail"]["error"])

    def test_parallel_fanout_keeps_resume_permission_semantics(self):
        targets = [
            {"key": "claude:a", "platform": "claude", "id": "a",
             "permissions": {"accessLevel": "member", "allowResume": False}},
            {"key": "claude:b", "platform": "claude", "id": "b",
             "permissions": {"accessLevel": "admin", "allowResume": True}},
        ]
        seen = {}
        lock = threading.Lock()

        def pusher(member, payload):
            with lock:
                seen[member["key"]] = payload.get("resume")
            return {"delivery": "sent"}

        self.room.fan_out("demo", {"eventId": "evt_1", "body": "hi"},
                          targets, resume=True, pusher=pusher)
        self.assertEqual(seen, {"claude:a": False, "claude:b": True})

    def test_single_push_target_runs_inline_without_worker_thread(self):
        targets = [
            {"key": "claude:a", "platform": "claude", "id": "a"},
            {"key": "pi:b", "platform": "pi", "id": "b", "push": False},
        ]
        main = threading.current_thread()
        seen = []

        def pusher(member, payload):
            seen.append((member["key"], threading.current_thread() is main))
            return {"delivery": "sent"}

        deliveries = self.room.fan_out(
            "demo", {"eventId": "evt_1", "body": "hi"}, targets, pusher=pusher)
        self.assertEqual(seen, [("claude:a", True)])
        self.assertEqual([d["delivery"] for d in deliveries],
                         ["sent", "stored_pull_only"])

    def test_directed_to_calls_pusher_only_for_selected_members(self):
        self.room.create_room("fan", members=[
            {"key": "claude:a", "platform": "claude", "id": "a"},
            {"key": "claude:b", "platform": "claude", "id": "b"},
            {"key": "claude:c", "platform": "claude", "id": "c"},
        ])
        meta = self.room.read_meta("fan")
        picked = self.room.select_targets(meta, "user:ui", ["claude:b"])
        self.assertEqual([m["key"] for m in picked], ["claude:b"])
        calls = []

        def pusher(member, payload):
            calls.append(member["key"])
            return {"delivery": "sent"}

        verdict = self.room.send_event(
            "fan", "only b", sender="user:ui", to=["claude:b"],
            pusher=pusher)
        self.assertTrue(verdict["ok"])
        self.assertEqual(calls, ["claude:b"])
        self.assertEqual([d["member"] for d in verdict["deliveries"]],
                         ["claude:b"])

    def test_async_fanout_returns_before_slow_pusher_and_persists_receipt(self):
        self.room.create_room("async", members=[
            {"key": "zcode:cold", "platform": "zcode", "id": "cold"},
            {"key": "claude:live", "platform": "claude", "id": "live"},
        ])
        gate = threading.Event()
        self.addCleanup(gate.set)
        started = threading.Event()

        def slow_pusher(member, payload):
            started.set()
            gate.wait(timeout=5)
            return {"delivery": "sent", "channel": "fake"}

        began = time.time()
        verdict = self.room.send_event(
            "async", "quick", sender="user:ui", pusher=slow_pusher,
            async_fanout=True)
        elapsed = time.time() - began
        self.assertTrue(verdict["ok"])
        self.assertEqual(verdict["status"], "queued")
        self.assertEqual(verdict["deliveries"], [])
        self.assertIs(verdict["detail"]["pendingFanout"], True)
        self.assertLess(elapsed, 1.0)
        self.assertTrue(started.wait(timeout=2))
        self.assertEqual(self.room.read_receipts("async"), {})
        self.assertEqual([e["seq"] for e in self.room.read_events("async")],
                         [verdict["seq"]])
        gate.set()
        deadline = time.time() + 3
        receipts = {}
        while time.time() < deadline:
            receipts = self.room.read_receipts("async")
            if receipts.get(verdict["eventId"]):
                break
            time.sleep(0.02)
        rec = receipts.get(verdict["eventId"])
        self.assertIsNotNone(rec)
        self.assertEqual([d["member"] for d in rec["deliveries"]],
                         ["zcode:cold", "claude:live"])
        self.assertTrue(all(d["delivery"] == "sent"
                            for d in rec["deliveries"]))

    def test_async_fanout_keeps_sync_validation_and_no_push_paths(self):
        self.room.create_room("guard", max_hops=1, members=[
            {"platform": "claude", "id": "obs",
             "permissions": {"accessLevel": "observer"}},
            {"platform": "claude", "id": "ok"},
        ])
        calls = []

        def pusher(member, payload):
            calls.append(member["key"])
            return {"delivery": "sent"}

        denied = self.room.send_event(
            "guard", "nope", sender="claude:obs", pusher=pusher,
            async_fanout=True)
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["detail"]["reason"], "member_send_forbidden")
        self.assertEqual(self.room.read_events("guard"), [])
        root = self.room.send_event(
            "guard", "root", sender="user:ui", no_push=True,
            async_fanout=True)
        self.assertTrue(root["ok"])
        over = self.room.send_event(
            "guard", "loop", sender="user:ui", reply_to=root["eventId"],
            no_push=True, pusher=pusher, async_fanout=True)
        self.assertFalse(over["ok"])
        self.assertEqual(over["detail"]["reason"], "hop_limit_exceeded")
        self.assertEqual(len(self.room.read_events("guard")), 1)
        pull = self.room.send_event(
            "guard", "pull only", sender="user:ui", no_push=True,
            pusher=pusher, async_fanout=True)
        self.assertTrue(pull["ok"])
        self.assertEqual([d["member"] for d in pull["deliveries"]],
                         ["claude:obs", "claude:ok"])
        self.assertEqual([d["delivery"] for d in pull["deliveries"]],
                         ["stored_pull_only", "stored_pull_only"])
        rec = self.room.read_receipts("guard").get(pull["eventId"])
        self.assertIsNotNone(rec)
        self.assertEqual(calls, [])

    def test_async_fanout_worker_crash_still_writes_failed_receipt(self):
        self.room.create_room("crash", members=[
            {"key": "claude:a", "platform": "claude", "id": "a"},
        ])
        with mock.patch.object(self.room, "fan_out",
                               side_effect=RuntimeError("worker boom")):
            verdict = self.room.send_event(
                "crash", "hi", sender="user:ui", async_fanout=True)
            self.assertTrue(verdict["ok"])
            deadline = time.time() + 3
            rec = None
            while time.time() < deadline:
                rec = self.room.read_receipts("crash").get(verdict["eventId"])
                if rec:
                    break
                time.sleep(0.02)
        self.assertIsNotNone(rec)
        self.assertEqual(rec["deliveries"][0]["member"], "claude:a")
        self.assertEqual(rec["deliveries"][0]["delivery"], "failed")
        self.assertEqual(rec["deliveries"][0]["detail"]["reason"],
                         "room_fanout_exception")

if __name__ == "__main__":
    unittest.main()
