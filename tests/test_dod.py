"""The definition of done gate (drift fix D4)."""
import unittest

from harness import HarnessError, dod, session
from tests import support


def _solve(items):
    return {'name': 't', 'icon': {}, 'git': {},
            'definition-of-done': items}


class DodTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root(
            solve=_solve(['first item', 'second item']))

    def tearDown(self):
        support.remove(self.root)

    def test_init_creates_unchecked_checklist(self):
        path, changed = dod.write(self.root)
        self.assertTrue(changed)
        self.assertTrue(path.is_file())
        self.assertEqual(dod.status(self.root), (0, 2, ['first item',
                                                        'second item']))

    def test_ticks_preserved_on_refresh(self):
        dod.write(self.root)
        path = self.root / dod.DOD
        path.write_text(path.read_text().replace('- [ ] first item',
                                                 '- [x] first item'))
        # Same solve.json: refresh keeps the tick.
        _, changed = dod.write(self.root)
        self.assertFalse(changed)
        self.assertTrue(dod.parse(self.root)[0][0])

    def test_force_resets(self):
        dod.write(self.root)
        path = self.root / dod.DOD
        path.write_text(path.read_text().replace('- [ ] first item',
                                                 '- [x] first item'))
        dod.write(self.root, force=True)
        self.assertFalse(dod.parse(self.root)[0][0])

    def test_check_complete_refuses_unticked(self):
        dod.write(self.root)
        with self.assertRaises(HarnessError) as err:
            dod.check_complete(self.root)
        self.assertIn('unticked', str(err.exception))

    def test_check_complete_passes_when_all_ticked(self):
        dod.write(self.root)
        path = self.root / dod.DOD
        path.write_text(path.read_text().replace('- [ ]', '- [x]'))
        self.assertEqual(dod.check_complete(self.root), (2, 2))

    def test_missing_checklist_is_an_error(self):
        with self.assertRaises(HarnessError) as err:
            dod.check_complete(self.root)
        self.assertIn('dod.md is missing', str(err.exception))

    def test_empty_dod_is_an_error(self):
        root = support.make_root(solve=_solve([]))
        self.addCleanup(support.remove, root)
        with self.assertRaises(HarnessError) as err:
            dod.check_complete(root)
        self.assertIn('empty', str(err.exception))

    def test_session_end_task_complete_is_gated(self):
        dod.write(self.root)
        with self.assertRaises(HarnessError):
            session.end(self.root, 'done', task_complete=True)
        # With every box ticked it proceeds.
        path = self.root / dod.DOD
        path.write_text(path.read_text().replace('- [ ]', '- [x]'))
        session_id, _ = session.end(self.root, 'done', task_complete=True)
        self.assertTrue(session_id)


if __name__ == '__main__':
    unittest.main()
