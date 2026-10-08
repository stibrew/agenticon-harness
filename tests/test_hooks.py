import json
import os
import time
import unittest

from harness import gitutil, guard, hooks, labrecord, session
from tests import support


class HookTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root(git=True)
        self.transcript = self.root / 'transcript.jsonl'
        self.transcript.write_text('\n'.join(json.dumps(e) for e in [
            {'type': 'user', 'message': {'role': 'user', 'content': 'go'}},
            {'type': 'assistant', 'message': {
                'role': 'assistant', 'model': 'claude-test',
                'usage': {'input_tokens': 100, 'cache_read_input_tokens': 50,
                          'output_tokens': 20}}},
            {'type': 'user', 'message': {'role': 'user', 'content': [
                {'type': 'tool_result', 'content': 'x'}]}},
            {'type': 'user', 'message': {'role': 'user', 'content': 'again'}},
            {'type': 'assistant', 'message': {
                'role': 'assistant', 'model': 'claude-test',
                'usage': {'input_tokens': 10, 'output_tokens': 5}}},
        ]) + '\n')

    def tearDown(self):
        support.remove(self.root)

    def start(self):
        return hooks.handle({'hook_event_name': 'SessionStart',
                             'session_id': 's1',
                             'transcript_path': str(self.transcript)},
                            self.root)

    def test_session_start_context(self):
        code, out, err = self.start()
        self.assertEqual(code, 0)
        self.assertIn('task "test": test goal', out)
        self.assertIn('--- lab_record/STATE.md ---', out)
        self.assertEqual(session.current(self.root)['id'], 's1')

    def test_prompt_reminder_and_shutdown(self):
        self.start()
        code, out, _ = hooks.handle({'hook_event_name': 'UserPromptSubmit',
                                     'prompt': 'x'}, self.root)
        self.assertEqual(code, 0)
        self.assertIn('skills/', out)
        for _ in range(3):
            guard.strike(self.root, 'sudo', 'do it', session_id='s1')
        code, _, err = hooks.handle({'hook_event_name': 'UserPromptSubmit',
                                     'prompt': 'x'}, self.root)
        self.assertEqual(code, 2)
        self.assertIn('SHUTDOWN', err)

    def test_pre_tool_use(self):
        allowed = hooks.handle({'hook_event_name': 'PreToolUse',
                                'tool_name': 'Bash',
                                'tool_input': {'command': 'git status'}},
                               self.root)
        denied = hooks.handle({'hook_event_name': 'PreToolUse',
                               'tool_name': 'Bash',
                               'tool_input': {'command': 'git push'}},
                              self.root)
        other = hooks.handle({'hook_event_name': 'PreToolUse',
                              'tool_name': 'Edit',
                              'tool_input': {'file_path': 'sudo.md',
                                             'old_string': 'git push'}},
                             self.root)
        self.assertEqual(allowed[0], 0)
        self.assertEqual(denied[0], 2)
        self.assertIn('human-only', denied[2])
        self.assertEqual(other[0], 0)

    def test_stop_gate(self):
        self.start()
        clean = hooks.handle({'hook_event_name': 'Stop'}, self.root)
        self.assertEqual(clean[0], 0)
        (self.root / 'lab_record' / 'plan.md').write_text('# Plan\n')
        blocked = hooks.handle({'hook_event_name': 'Stop'}, self.root)
        self.assertEqual(blocked[0], 2)
        self.assertIn('STATE.md was not rewritten', blocked[2])
        self.assertIn('harness session end was not run', blocked[2])
        time.sleep(0.01)
        state = self.root / 'lab_record' / 'STATE.md'
        state.write_text(state.read_text() + '\nupdated\n')
        os.utime(state, None)
        os.environ['HARNESS_RUNTIME'] = 'claude-code'
        try:
            session.end(self.root, 'did things')
        finally:
            del os.environ['HARNESS_RUNTIME']
        released = hooks.handle({'hook_event_name': 'Stop'}, self.root)
        self.assertEqual(released[0], 0)
        self.assertIn('[session] s1 ended', labrecord.last_entries(
            self.root, 1))

    def test_stop_gate_gives_up_after_limit(self):
        self.start()
        (self.root / 'lab_record' / 'plan.md').write_text('# Plan\n')
        for _ in range(hooks.STOP_BLOCK_LIMIT):
            self.assertEqual(hooks.handle({'hook_event_name': 'Stop',
                                           'stop_hook_active': True},
                                          self.root)[0], 2)
        self.assertEqual(hooks.handle({'hook_event_name': 'Stop',
                                       'stop_hook_active': True},
                                      self.root)[0], 0)

    def test_session_end_appends_and_commits_stats(self):
        self.start()
        os.environ['HARNESS_RUNTIME'] = 'claude-code'
        try:
            session.end(self.root, 'outcome line', comment='c',
                        skills_gained='skills/x')
        finally:
            del os.environ['HARNESS_RUNTIME']
        code, out, _ = hooks.handle({'hook_event_name': 'SessionEnd',
                                     'session_id': 's1',
                                     'transcript_path': str(self.transcript)},
                                    self.root)
        self.assertEqual(code, 0)
        row = json.loads(out)
        self.assertEqual(row['tokens-in'], 160)
        self.assertEqual(row['tokens-out'], 25)
        self.assertEqual(row['human-interventions'], 1)
        self.assertEqual(row['new-outcome'], 'outcome line')
        self.assertEqual(row['path-to-skills-gained'], 'skills/x')
        self.assertTrue(row['runtime'].startswith('claude-code/'))
        self.assertEqual(gitutil.git(self.root, 'status', '--porcelain',
                                     '--', 'session_stats.csv').strip(), '')
        log = gitutil.git(self.root, 'log', '--format=%s%n%b', '-1')
        self.assertIn('Record session stats', log)
        self.assertNotIn('Co-Authored-By', log)

    def test_broken_payload_never_fails(self):
        self.assertEqual(hooks.handle({'hook_event_name': 'SessionEnd'},
                                      self.root / 'missing')[0], 0)


if __name__ == '__main__':
    unittest.main()
