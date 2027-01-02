"""Room routing and cold-start identity regression tests (no live sessions)."""
import json
import os
from pathlib import Path
import sys
import tempfile
import subprocess
import unittest
from unittest import mock

import support


class HybridRoomTests(unittest.TestCase):
    def setUp(self):
        self.hcb = support.load('hcb')
        self.room = support.load('room')

    def test_child_reply_uses_resolved_thread_without_explicit_from(self):
        send = support.load('send')
        tid = 'aaaaaaaa-1111-2222-3333-444444444444'
        run = subprocess.run
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(
                os.environ, dict.fromkeys(support.SELF_ENV_VARS, 'parent')):
            os.environ['HCB_HOME'] = home
            send.CODEX_SESSIONS = home
            rollout = Path(home, 'rollout-2026-12-28T10-00-00-' + tid + '.jsonl')
            rollout.write_text(json.dumps(dict(type='session_meta', payload=dict(id=tid))),
                               encoding='utf-8')
            self.room.create_room('demo')
            first = self.room.send_event('demo', 'ping', sender='agy:parent', no_push=True)

            def simulate_codex(cmd, **kwargs):
                self.assertEqual(cmd[-2], tid)
                script = ('import sys, hcb; hcb.CODEX_SESSIONS = sys.argv.pop(1); '
                          'sys.exit(hcb.main())')
                return run([sys.executable, '-c', script, home, 'room', 'send', 'demo',
                            '--reply-to', first['eventId'], '--no-push', 'pong'],
                           cwd=support.REPO_ROOT, **kwargs)

            with mock.patch.object(send.subprocess, 'run', simulate_codex), mock.patch.object(
                    send, 'emit') as emit:
                send.resume_codex(tid, 'ping')
            self.assertEqual(emit.call_args.args[0], 'sent', emit.call_args)
            events = self.room.read_events('demo')
            self.assertEqual(len(events), 2)
            self.assertEqual(events[-1]['from'], 'codex:' + tid)
            self.assertEqual(events[-1]['callerChain'], ['agy:parent', 'codex:' + tid])

    def test_mixed_broadcast(self):
        targets = [dict(platform=p, id=i, key=p + ':' + i) for p, i in
                   [('claude', 'live'), ('claude', 'cold'), ('codex', 'offline')]]
        calls = []

        def run(cmd, body, **kwargs):
            calls.append(cmd)
            if '--codex' in cmd:
                return dict(status='failed', detail=dict(reason='daemon_unreachable'))
            return dict(status='sent')

        with mock.patch.object(self.hcb, '_room_run_child', run), mock.patch.object(
                self.hcb, '_claude_matches', lambda sid: [dict(unloaded=sid == 'cold')]):
            results = self.room.fan_out('demo', dict(eventId='evt_1', body='hi'), targets,
                                        resume=True, pusher=self.hcb._room_pusher)
        self.assertEqual([r['delivery'] for r in results], ['sent'] * 3)
        self.assertNotIn('--resume', calls[0])
        self.assertIn('--resume', calls[1])
        self.assertEqual([c[2] for c in calls[2:]], ['--codex', '--codex-resume'])

    def test_daemon_verdict(self):
        for status, reason, resume, retry in [
                ('sent', 'started_turn', True, False), ('queued', '', True, False),
                ('unknown', 'daemon_unreachable', True, False),
                ('failed', 'daemon_unreachable', False, False),
                ('failed', 'thread locked', True, False),
                ('failed', 'no root codex session', True, True),
                ('failed', 'daemon does not know this thread', True, True)]:
            with self.subTest(reason=reason, status=status), mock.patch.object(
                    self.hcb, '_room_run_child', return_value=dict(
                        status=status, detail=dict(reason=reason))) as run:
                self.hcb._room_pusher(dict(platform='codex', id='abc'), dict(resume=resume))
                self.assertEqual([c.args[0][2] for c in run.call_args_list],
                                 ['--codex'] + (['--codex-resume'] if retry else []))

    def test_codex_resume_passes_configured_model(self):
        calls = []

        def run(cmd, body, **kwargs):
            calls.append(cmd)
            if '--codex-resume' in cmd:
                return dict(status='sent', channel='codex-exec-resume')
            return dict(status='failed', detail=dict(reason='daemon_unreachable'))

        with mock.patch.object(self.hcb, '_room_run_child', side_effect=run):
            result = self.hcb._room_pusher(
                dict(platform='codex', id='abc', model='gpt-5.4'),
                dict(resume=True, body='hi'))
        self.assertEqual(result['delivery'], 'sent')
        self.assertEqual(len(calls), 2)
        resume = calls[1]
        self.assertIn('--codex-resume', resume)
        self.assertIn('--codex-model', resume)
        self.assertEqual(resume[resume.index('--codex-model') + 1], 'gpt-5.4')

        calls.clear()
        with mock.patch.object(self.hcb, '_room_run_child', side_effect=run):
            self.hcb._room_pusher(dict(platform='codex', id='abc'),
                                  dict(resume=True, body='hi'))
        self.assertNotIn('--codex-model', calls[1])

    def test_codex_resume_passes_configured_reasoning_effort(self):
        calls = []

        def run(cmd, body, **kwargs):
            calls.append(cmd)
            if '--codex-resume' in cmd:
                return dict(status='sent', channel='codex-exec-resume')
            return dict(status='failed', detail=dict(reason='daemon_unreachable'))

        with mock.patch.object(self.hcb, '_room_run_child', side_effect=run):
            result = self.hcb._room_pusher(
                dict(platform='codex', id='abc', model='gpt-6',
                     reasoningEffort='high'),
                dict(resume=True, body='hi'))
        self.assertEqual(result['delivery'], 'sent')
        resume = calls[1]
        self.assertEqual(resume[resume.index('--codex-reasoning-effort') + 1],
                         'high')
        self.assertEqual(resume[resume.index('--codex-model') + 1], 'gpt-6')

        calls.clear()
        with mock.patch.object(self.hcb, '_room_run_child', side_effect=run):
            self.hcb._room_pusher(
                dict(platform='codex', id='abc', reasoningEffort=''),
                dict(resume=True, body='hi'))
        self.assertNotIn('--codex-reasoning-effort', calls[1])

    def test_room_send_exposes_cold_codex_visibility_note(self):
        import contextlib
        import io
        detail = {
            "visibleInDesktop": False,
            "reason": "codex_not_loaded_reopen_to_view",
            "note": "该会话未在桌面端打开，需重新打开才能看到消息",
        }
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(
                os.environ, support.clean_env(HCB_HOME=home), clear=True):
            hcb = support.load('hcb')
            room = support.load('room')
            room.create_room('demo', members=[
                dict(key='codex:cold', platform='codex', id='cold')])
            args = hcb.build_parser().parse_args([
                'room', 'send', 'demo', 'hello', '--from', 'claude:source',
                '--resume'])

            def run(cmd, body, timeout=120):
                if '--codex' in cmd:
                    return dict(status='failed', detail=dict(
                        reason='daemon_unreachable'))
                return dict(status='sent', channel='codex-exec-resume',
                             detail=detail)

            output = io.StringIO()
            with mock.patch.object(hcb, '_load_native_room', return_value=room), \
                    mock.patch.object(hcb, '_room_run_child', side_effect=run), \
                    contextlib.redirect_stdout(output):
                code = hcb.do_room(args)
        self.assertEqual(code, 0)
        payload = json.loads(output.getvalue())
        receipt = payload['deliveries'][0]
        self.assertEqual(receipt['channel'], 'codex-exec-resume')
        self.assertEqual(receipt['detail'], detail)

    def test_timeout_never_authorizes_resume(self):
        mod = support.load('send')
        reason = mod._classify_send_error('could not connect: connection timed out')
        self.assertNotEqual(reason, 'daemon_unreachable')

    def test_reject_extra_body_and_conflicting_stdin(self):
        import contextlib
        import io
        parser = self.hcb.build_parser()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(['room', 'send', 'demo', '--no-push', 'one', 'two'])
        args = parser.parse_args(['room', 'send', 'demo', '--stdin', 'one'])
        with self.assertRaises(ValueError):
            self.hcb._resolve_message(args.message, args.stdin, args.message_file)

    def test_recipient_envelope(self):
        keys = ['codex:1', 'claude:2']
        messages = []
        self.room.fan_out('demo', dict(eventId='evt_1', body='hi'),
                           [dict(key=k) for k in keys],
                           pusher=lambda m, p: messages.append(p['body']))
        for key, msg in zip(keys, messages):
            self.assertIn('room send demo --from ' + key + ' --reply-to evt_1', msg)
        self.assertEqual(len(messages), 2)

    def test_option_order(self):
        opts = ['--from', 'codex:1', '--reply-to', 'evt_1', '--no-push']
        for argv in [opts + ['demo', 'msg'], ['demo'] + opts + ['msg'],
                     ['demo', 'msg'] + opts]:
            args = self.hcb.build_parser().parse_args(['room', 'send'] + argv)
            self.assertEqual((args.room, args.message, args.from_, args.reply_to, args.no_push),
                             ('demo', 'msg', 'codex:1', 'evt_1', True))


class ChildIdentityTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(os.environ, dict.fromkeys(support.SELF_ENV_VARS, 'parent'))
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch('subprocess.run', side_effect=subprocess.TimeoutExpired('stub', 1))
        self.run = patch.start()
        self.addCleanup(patch.stop)

    def check_env(self, expected):
        env = self.run.call_args.kwargs.get('env', os.environ)
        self.assertEqual({k: env[k] for k in support.SELF_ENV_VARS if k in env}, expected)
        self.assertEqual(os.environ['CODEX_THREAD_ID'], 'parent')
        self.assertEqual(env.get('PATH'), os.environ.get('PATH'))

    def test_codex(self):
        mod = support.load('send')
        with mock.patch.multiple(mod, _resolve_rollout=lambda tid: ('resolved', ['file'], None),
                                 _rollout_snapshot=lambda paths: {}, emit=mock.Mock()):
            mod.resume_codex('prefix', 'hello')
        self.check_env({'CODEX_THREAD_ID': 'resolved'})

    def test_claude(self):
        mod = support.load('claude')
        with mock.patch.multiple(mod, find_matches=lambda t: [dict(sessionId='resolved')],
                                 _is_live=lambda sid: False, _transcripts=lambda sid: ['file'],
                                 _transcript_snapshot=lambda paths: {}, _session_cwd=lambda *a: None,
                                 _find_claude_exe=lambda: 'stub'):
            mod.resume_session('prefix', 'hello')
        self.check_env({})

    def test_other_clis(self):
        mod = support.load('harnesses')
        wb = next(k for k in mod._SENDERS if k.startswith('w'))
        mocks = {'_find_' + wb + '_runner': lambda: 'stub',
                 '_' + wb + '_config_dir': lambda sid: 'config'}
        with mock.patch.multiple(mod, _node_exe=lambda: 'node', _find_zcode_cli=lambda: 'stub',
                                 _find_dsh_launcher=lambda: 'stub', _opencode_cli=lambda: 'stub',
                                 _zcode_provider_env=lambda: {}, canonical_id=lambda p, sid: 'target', **mocks):
            for platform, key in [(wb, 'CODEBUDDY_SESSION_ID'), ('zcode', 'ZCODE_SESSION_ID'),
                                  ('dsh', 'DSH_SESSION_ID'), ('opencode', 'OPENCODE_SESSION_ID')]:
                with self.subTest(platform=platform):
                    mod._SENDERS[platform]('prefix', 'hello', resume=True, cwd='stub')
                    self.check_env({key: 'session-target' if platform == 'dsh' else 'target'})
