"""allowed-scope.unattended: sessions and GPU hours since the human's last
message, whatever the wall-clock time."""
import json
import os
import time
import unittest
from unittest import mock

from harness import HarnessError, hooks, unattended, util
from harness.config import Solve
from tests import support


class UnattendedTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root(git=True)

    def tearDown(self):
        support.remove(self.root)

    def caps(self, **caps):
        data = json.loads((self.root / 'solve.json').read_text())
        data['allowed-scope'] = {'unattended': caps}
        (self.root / 'solve.json').write_text(json.dumps(data))

    def tool(self, name='Bash', tool_input=None):
        return hooks.handle({'hook_event_name': 'PreToolUse',
                             'tool_name': name,
                             'tool_input': tool_input
                             or {'command': 'git status'}}, self.root)

    def human(self):
        hooks.handle({'hook_event_name': 'UserPromptSubmit',
                      'prompt': 'carry on'}, self.root)

    def add_run(self, run_id, kind, wall_s, ended_ago_s=0, state='finished'):
        run_dir = self.root / 'lab_record' / 'runs' / run_id
        run_dir.mkdir(parents=True)
        util.write_json(run_dir / 'job.json', {'build_kind': kind})
        updated = time.strftime('%Y-%m-%dT%H:%M:%SZ',
                                time.gmtime(time.time() - ended_ago_s))
        util.write_json(run_dir / 'status.json', {
            'state': state, 'wall_s': wall_s, 'updated': updated})

    def test_no_caps_by_default(self):
        self.assertEqual(unattended.reached(self.root), '')
        self.assertIn('no caps', unattended.summary(self.root))

    def test_cap_values(self):
        for value in (None, '', 0):
            self.caps(**{'max-sessions': value})
            self.assertEqual(unattended.caps(Solve.load(self.root)), {})
        for value in (True, 'three', -1):
            self.caps(**{'max-sessions': value})
            with self.assertRaises(HarnessError):
                unattended.caps(Solve.load(self.root))

    def test_sessions_since_the_human_count(self):
        self.caps(**{'max-sessions': 2})
        self.human()
        unattended.session_started(self.root, 'a')
        unattended.session_started(self.root, 'a', 'resume')
        unattended.session_started(self.root, 'b')
        unattended.session_started(self.root, 'b', 'compact')
        self.assertEqual(unattended.sessions_used(self.root), 2)
        self.assertEqual(self.tool()[0], 0)
        unattended.session_started(self.root, 'c')
        code, _, err = self.tool()
        self.assertEqual(code, 2)
        self.assertIn('max-sessions 3 of 2', err)
        self.assertEqual(self.tool('Write', {
            'file_path': 'lab_record/STATE.md'})[0], 0)
        self.assertEqual(self.tool('Write', {
            'file_path': 'lab_record/runs/x/notes.md'})[0], 2)
        time.sleep(0.01)
        self.human()
        self.assertEqual(self.tool()[0], 0)

    def test_autopilot_prompts_are_not_the_human(self):
        self.caps(**{'max-sessions': 1})
        self.human()
        unattended.session_started(self.root, 'a')
        unattended.session_started(self.root, 'b')
        with mock.patch.dict(os.environ, {unattended.AUTOPILOT: '1'}):
            self.human()
        self.assertEqual(self.tool()[0], 2)

    def test_gpu_hours_only_gpu_runs_inside_the_window(self):
        self.caps(**{'max-gpu-hours': 1})
        unattended.human_seen(self.root, now=time.time() - 3 * 3600)
        self.add_run('old', 'gpu', 3600, ended_ago_s=4 * 3600)  # before
        self.add_run('cpu', 'cpu', 7200)
        self.add_run('half', 'gpu', 3600, ended_ago_s=2.5 * 3600)  # half in
        solve = Solve.load(self.root)
        self.assertAlmostEqual(
            unattended.gpu_hours_used(solve, unattended.since(self.root)),
            0.5, places=2)
        self.assertEqual(self.tool()[0], 0)
        unattended.check_run(solve, gpu=True)
        self.add_run('now', 'gpu', 0, ended_ago_s=1800, state='running')
        self.assertEqual(self.tool()[0], 2)
        with self.assertRaises(HarnessError):
            unattended.check_run(solve, gpu=True)
        unattended.check_run(solve, gpu=False)

    def test_retired_keys_are_reported(self):
        data = json.loads((self.root / 'solve.json').read_text())
        data['allowed-scope'] = {'budget': {'max-sessions': 3}}
        (self.root / 'solve.json').write_text(json.dumps(data))
        line = unattended.summary(self.root)
        self.assertIn('allowed-scope.budget', line)


if __name__ == '__main__':
    unittest.main()
