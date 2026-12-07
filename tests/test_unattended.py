"""allowed-scope.max-unattended-hours: the one cap, on time without a human."""
import json
import time
import unittest

from harness import HarnessError, hooks, unattended
from harness.config import Solve
from tests import support


class UnattendedTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root(git=True)

    def tearDown(self):
        support.remove(self.root)

    def scope(self, **scope):
        data = json.loads((self.root / 'solve.json').read_text())
        data['allowed-scope'] = scope
        (self.root / 'solve.json').write_text(json.dumps(data))

    def tool(self, name, tool_input):
        return hooks.handle({'hook_event_name': 'PreToolUse',
                             'tool_name': name, 'tool_input': tool_input},
                            self.root)

    def test_no_cap_by_default(self):
        unattended.human_seen(self.root, now=0)
        self.assertEqual(unattended.reached(self.root), '')
        self.assertIn('none', unattended.summary(self.root))

    def test_cap_values(self):
        for value in (None, '', 0):
            self.scope(**{'max-unattended-hours': value})
            self.assertIsNone(unattended.cap_hours(Solve.load(self.root)))
        for value in (True, 'eight', -1):
            self.scope(**{'max-unattended-hours': value})
            with self.assertRaises(HarnessError):
                unattended.cap_hours(Solve.load(self.root))

    def test_cap_denies_all_but_notes_and_a_message_extends_it(self):
        self.scope(**{'max-unattended-hours': 2})
        unattended.human_seen(self.root, now=time.time() - 3 * 3600)
        code, _, err = self.tool('Bash', {'command': 'git status'})
        self.assertEqual(code, 2)
        self.assertIn('max-unattended-hours', err)
        for path in ('lab_record/STATE.md', 'lab_record/log.md'):
            self.assertEqual(self.tool('Write', {'file_path': path})[0], 0)
        self.assertEqual(self.tool(
            'Write', {'file_path': 'lab_record/runs/x/notes.md'})[0], 2)
        hooks.handle({'hook_event_name': 'UserPromptSubmit',
                      'prompt': 'carry on'}, self.root)
        self.assertEqual(self.tool('Bash', {'command': 'git status'})[0], 0)

    def test_under_the_cap_nothing_changes(self):
        self.scope(**{'max-unattended-hours': 2})
        unattended.human_seen(self.root, now=time.time() - 3600)
        self.assertEqual(self.tool('Bash', {'command': 'git status'})[0], 0)

    def test_retired_budget_is_reported(self):
        self.scope(budget={'max-sessions': 3})
        self.assertIn('no longer caps', unattended.summary(self.root))


if __name__ == '__main__':
    unittest.main()
