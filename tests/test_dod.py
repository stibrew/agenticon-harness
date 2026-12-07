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

    def _tick_with(self, evidence):
        dod.write(self.root, force=True)
        path = self.root / dod.DOD
        path.write_text(path.read_text().replace(
            '- [ ] first item', f'- [x] first item (evidence: {evidence})')
            .replace('- [ ] second item', '- [x] second item'))

    def _ledger(self, **record):
        import json
        target = self.root / 'lab_record' / 'verify' / 'ledger.jsonl'
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, 'a') as f:
            f.write(json.dumps({'subject': 'r1', **record}) + '\n')

    def test_cited_evidence_must_be_a_canonical_pass(self):
        self._ledger(id='V-ok', passed=True, canonical=True)
        self._ledger(id='V-loose', passed=True, canonical=False,
                     overrides=['atol=1'])
        self._tick_with('V-ok')
        self.assertEqual(dod.check_complete(self.root), (2, 2))
        self.assertEqual(dod.parse(self.root)[0], (True, 'first item'))
        for bad in ('V-loose', 'V-missing'):
            self._tick_with(bad)
            with self.assertRaises(HarnessError) as err:
                dod.check_complete(self.root)
            self.assertIn('evidence does not hold', str(err.exception))

    def test_required_evidence(self):
        import json
        data = _solve(['first item', 'second item'])
        data['verify'] = {'dod-evidence': 'required'}
        (self.root / 'solve.json').write_text(json.dumps(data))
        self._ledger(id='V-ok', passed=True, canonical=True)
        self._tick_with('V-ok')
        with self.assertRaises(HarnessError) as err:
            dod.check_complete(self.root)
        self.assertIn('second item: no evidence cited', str(err.exception))

    def test_deleting_an_item_does_not_close_the_task(self):
        dod.write(self.root)
        path = self.root / dod.DOD
        path.write_text(path.read_text().replace('- [ ] second item\n', '')
                        .replace('- [ ] first item', '- [x] first item'))
        with self.assertRaisesRegex(HarnessError, 'does not match'):
            dod.check_complete(self.root)

    def test_evidence_survives_refresh(self):
        self._tick_with('V-ok')
        dod.write(self.root)
        self.assertEqual(dod.cited(self.root)[0][2], ['V-ok'])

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


RUN_ITEM = {'item': 'Ocean-only run matches the Fortran baseline',
            'evidence': {'kind': 'run', 'exp': 'omip_r2b4',
                         'against': 'baseline'}}
QUALITY_ITEM = {'item': 'The port passes the quality gate',
                'evidence': [{'kind': 'quality'},
                             {'kind': 'compare', 'subject': '*/savepoints/*',
                              'min': 2}]}


class SessionStartDodTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root(
            solve=_solve(['first item', 'second item']))

    def tearDown(self):
        support.remove(self.root)

    def test_first_session_writes_the_checklist(self):
        path = self.root / dod.DOD
        self.assertFalse(path.exists())
        context = session.start(self.root, 's1')
        self.assertIn('- [ ] first item', path.read_text())
        self.assertIn('0/2 ticked', context)

    def test_later_session_leaves_the_checklist_alone(self):
        session.start(self.root, 's1')
        path = self.root / dod.DOD
        ticked = path.read_text().replace('- [ ] first', '- [x] first')
        path.write_text(ticked)
        session.start(self.root, 's2')
        self.assertEqual(path.read_text(), ticked)


class StructuredDodTest(unittest.TestCase):
    """A structured item accepts only evidence about that item."""

    def setUp(self):
        self.root = support.make_root(solve=_solve(
            [RUN_ITEM, QUALITY_ITEM, 'a prose item']))
        self.ledger = self.root / 'lab_record' / 'verify' / 'ledger.jsonl'
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        dod.write(self.root)

    def tearDown(self):
        support.remove(self.root)

    def record(self, record_id, kind, subject, passed=True, canonical=True,
               **detail):
        import json
        with open(self.ledger, 'a') as f:
            f.write(json.dumps({'id': record_id, 'kind': kind,
                                'subject': subject, 'passed': passed,
                                'canonical': canonical,
                                'detail': detail}) + '\n')

    def tick(self, run_ids, quality_ids):
        path = self.root / dod.DOD
        text = path.read_text()
        for item, ids in ((RUN_ITEM['item'], run_ids),
                          (QUALITY_ITEM['item'], quality_ids)):
            cite = f" (evidence: {', '.join(ids)})" if ids else ''
            text = text.replace(f'- [ ] {item}', f'- [x] {item}{cite}')
        path.write_text(text.replace('- [ ] a prose item',
                                     '- [x] a prose item'))

    def problems(self):
        with self.assertRaises(HarnessError) as err:
            dod.check_complete(self.root)
        return str(err.exception)

    def seed(self):
        self.record('V-run', 'run', 'omip-1', exp_id='omip_r2b4',
                    baseline='omip-0')
        self.record('V-q', 'quality', 'quality')
        self.record('V-s1', 'compare', 'ref/savepoints/a vs port/savepoints/a')
        self.record('V-s2', 'compare', 'ref/savepoints/b vs port/savepoints/b')

    def test_checklist_shows_item_text(self):
        self.assertEqual([t for _, t in dod.parse(self.root)],
                         [RUN_ITEM['item'], QUALITY_ITEM['item'],
                          'a prose item'])

    def test_matching_evidence_closes(self):
        self.seed()
        self.tick(['V-run'], ['V-q', 'V-s1', 'V-s2'])
        self.assertEqual(dod.check_complete(self.root), (3, 3))

    def test_structured_item_needs_a_citation(self):
        self.seed()
        self.tick([], ['V-q', 'V-s1', 'V-s2'])
        self.assertIn('Ocean-only run matches the Fortran baseline: needs',
                      self.problems())

    def test_unrelated_canonical_pass_is_refused(self):
        self.seed()
        # Bit-identical savepoint compare: canonical, but not this claim.
        self.tick(['V-s1'], ['V-q', 'V-s1', 'V-s2'])
        text = self.problems()
        self.assertIn('V-s1 does not match', text)
        self.assertIn('kind run', text)

    def test_wrong_experiment_or_no_baseline_is_refused(self):
        self.seed()
        self.record('V-other', 'run', 'cpl-1', exp_id='cpl_r2b4',
                    baseline='cpl-0')
        self.record('V-ref', 'run', 'omip-2', exp_id='omip_r2b4',
                    baseline='', ref='omip-1')
        for cite in ('V-other', 'V-ref'):
            with self.subTest(cite=cite):
                self.tick([cite], ['V-q', 'V-s1', 'V-s2'])
                self.assertIn(f'{cite} does not match', self.problems())
                dod.write(self.root, force=True)

    def test_every_requirement_and_minimum_count(self):
        self.seed()
        self.tick(['V-run'], ['V-q', 'V-s1'])
        self.assertIn('needs 2 canonical pass(es) of kind compare',
                      self.problems())
        dod.write(self.root, force=True)
        self.tick(['V-run'], ['V-s1', 'V-s2'])
        self.assertIn('kind quality', self.problems())

    def test_a_matching_failure_is_still_refused(self):
        self.seed()
        self.record('V-fail', 'run', 'omip-3', passed=False,
                    exp_id='omip_r2b4', baseline='omip-0')
        self.tick(['V-fail'], ['V-q', 'V-s1', 'V-s2'])
        self.assertIn('V-fail is not evidence', self.problems())

    def test_malformed_item_is_an_error(self):
        import json
        for bad in ({'evidence': {'kind': 'run'}},
                    {'item': 'x', 'evidence': {'kind': 'nonsense'}},
                    {'item': 'x', 'evidence': {'kind': 'run', 'colour': 1}}):
            with self.subTest(bad=bad):
                (self.root / 'solve.json').write_text(json.dumps(
                    _solve([bad])))
                with self.assertRaises(HarnessError):
                    dod.write(self.root, force=True)
