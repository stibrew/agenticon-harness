"""Loop detection: repeated failures stop builds and runs until a review
from a fresh context is filed."""
import json
import sys
import unittest

from harness import HarnessError, drift, registry
from harness.config import Solve
from tests import support


def review(loop, verdict='CHANGE-APPROACH', tried='- V-1: nproma -> ta off',
           handover=False, frameworks='Kepner-Tregoe problem analysis; 5 Whys',
           why1='Evidence: V-1 failures'):
    text = (f'Loop: {loop}\nFrameworks: {frameworks}\n'
            '## Problem (is / is not)\n'
            'IS: ta off at step 12   Evidence: V-1 outputs match: ta off\n'
            'IS NOT: ua, va   Evidence: lab_record/runs/r1/summary.json\n'
            'Deterministic: yes   Evidence: r1 and r2 identical\n'
            f'## What was tried\n{tried}\n## Root cause (5 whys)\n'
            f'Why 1: same check each time   {why1}\n'
            'Why 2: halo not exchanged   Evidence: mo_x.f90:812\n'
            '## Next step (highest conviction)\n'
            'Step: tools/bin/icon compare A B\n'
            'Why this one: settles Why 2\n'
            'Delivered if: ta matches at the savepoint\n')
    if handover:
        text += ('## Executive summary\nThe port is blocked on ta.\n'
                 '## Report\nV-1 to V-6 failed the same check.\n')
    return text + f'Verdict: {verdict}\n'


class DriftCase(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()
        self.ledger = self.root / 'lab_record' / 'verify' / 'ledger.jsonl'
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.n = 0

    def tearDown(self):
        support.remove(self.root)

    def solve(self):
        return Solve.load(self.root)

    def configure(self, **drift_block):
        data = json.loads((self.root / 'solve.json').read_text())
        data.setdefault('drift', {}).update(drift_block)
        (self.root / 'solve.json').write_text(json.dumps(data))

    def verify(self, passed, exp='cpl_gb10', canonical=None, overrides=(),
               subject='', against='baseline'):
        self.n += 1
        record = {'id': f'V-{self.n}', 'kind': 'run',
                  'subject': subject or f'r{self.n}', 'passed': passed,
                  'canonical': (passed and against != 'none')
                  if canonical is None else canonical,
                  'overrides': list(overrides),
                  'failures': [] if passed else ['outputs match: ta off'],
                  'detail': {'exp_id': exp,
                             'baseline': 'r0' if against == 'baseline' else '',
                             'ref': 'r0' if against == 'ref' else ''},
                  'at': f'2026-12-07T08:{self.n:02d}:00Z'}
        with open(self.ledger, 'a') as f:
            f.write(json.dumps(record) + '\n')
        return record['id']

    def fail(self, times=3, **kw):
        return [self.verify(False, **kw) for _ in range(times)]

    def loop(self):
        loops = drift.loops(self.solve())
        self.assertEqual(len(loops), 1, loops)
        return loops[0]

    def file(self, verdict='CHANGE-APPROACH', handover=False):
        """Files a review the way the review command does."""
        loop = self.loop()
        return drift.resolve(self.solve(), loop['id'], review(
            loop['id'], verdict, f"- {loop['attempts'][0]['id']}: x",
            handover), 'test')

    def transcript(self, prompt, answer):
        path = self.root / 'transcript.jsonl'
        entries = [
            {'message': {'content': [{
                'type': 'tool_use', 'id': 'tu1', 'name': 'Agent',
                'input': {'subagent_type': 'dead-end-review',
                          'prompt': prompt}}]}},
            {'message': {'content': [{
                'type': 'tool_result', 'tool_use_id': 'tu1',
                'content': [{'type': 'text', 'text': answer}]}]}}]
        path.write_text('\n'.join(json.dumps(e) for e in entries) + '\n')
        return path


class DetectionTest(DriftCase):

    def test_two_failures_warn_three_make_a_loop(self):
        self.fail(2)
        self.assertEqual(drift.loops(self.solve()), [])
        self.assertTrue(any('one more' in l
                            for l in drift.warnings(self.solve())))
        drift.guard(self.solve(), 'run', 'cpl_gb10')
        self.fail(1)
        self.assertEqual(self.loop()['id'], 'verify:cpl_gb10/baseline@V-3')
        with self.assertRaises(HarnessError) as e:
            drift.guard(self.solve(), 'run', 'cpl_gb10')
        self.assertIn('loop check', str(e.exception))

    def test_a_canonical_pass_resets_the_count(self):
        self.fail(2)
        self.verify(True)
        self.fail(2)
        self.assertEqual(drift.loops(self.solve()), [])

    def test_a_pass_that_checks_less_does_not_reset(self):
        # Alternating a failing --baseline check with a plain verify.
        for _ in range(3):
            self.verify(False)
            self.verify(True, against='none')
        self.assertEqual(self.loop()['key'], 'verify:cpl_gb10/baseline')

    def test_a_pass_with_overrides_neither_counts_nor_resets(self):
        self.fail(2)
        self.verify(True, canonical=False, overrides=['--rtol'])
        self.assertEqual(drift.loops(self.solve()), [])
        self.fail(1)
        self.assertEqual(len(drift.loops(self.solve())), 1)

    def test_the_same_run_verified_again_is_one_attempt(self):
        self.fail(3, subject='r1')
        self.assertEqual(drift.loops(self.solve()), [])
        self.fail(1, subject='r2')
        self.fail(1, subject='r3')
        self.assertEqual([a['id'] for a in self.loop()['attempts']],
                         ['V-3', 'V-4', 'V-5'])

    def test_streams_are_per_experiment(self):
        for exp in ('a', 'b', 'a', 'b'):
            self.verify(False, exp=exp)
        self.assertEqual(drift.loops(self.solve()), [])

    def test_max_repeats_from_solve(self):
        self.configure(**{'max-repeats': 2})
        self.fail(2)
        self.assertEqual(len(drift.loops(self.solve())), 1)

    def test_loosening_after_failure_is_a_loop_at_once(self):
        self.verify(False, canonical=True, subject='r1')
        self.verify(True, canonical=False, overrides=['--rtol'], subject='r1')
        self.assertEqual(self.loop()['stream'], 'loosened')

    def test_failed_runs_are_a_stream(self):
        solve = self.solve()
        for i in range(3):
            registry.append(solve.registry, {
                'run_id': f'run-{i}', 'exp_id': 'cpl_gb10', 'status': 'failed',
                'recorded_utc': f'2026-12-07T08:1{i}:00Z'})
        self.assertEqual(self.loop()['key'], 'run:cpl_gb10')

    def _builds(self, errors):
        solve = self.solve()
        registry.ensure_header(solve.builds_registry, registry.BUILD_COLUMNS)
        for i, error in enumerate(errors):
            log = self.root / f'build-{i}.log'
            log.write_text(f'compiling\n{error}\nmake: stopped\n')
            registry.append(solve.builds_registry, {
                'build_id': f'build-{i}', 'step': 'gpu', 'status': 'failed',
                'log': str(log), 'recorded_utc': f'2026-12-07T08:0{i}:00Z'})

    def test_builds_failing_differently_are_progress(self):
        self._builds(['a.f90:10: Error: x undeclared',
                      'b.f90:20: Error: type mismatch',
                      'c.f90:30: Error: missing end do'])
        self.assertEqual(drift.loops(self.solve()), [])

    def test_builds_failing_the_same_way_are_a_loop(self):
        self._builds(['a.f90:10: Error: x undeclared',
                      'a.f90:12: Error: x undeclared',
                      'a.f90:15: Error: x undeclared'])
        self.assertEqual(self.loop()['key'], 'build:gpu')

    def test_a_loop_blocks_builds_and_its_own_experiment_only(self):
        self.fail(3)
        solve = self.solve()
        drift.guard(solve, 'run', 'omip_gb10')
        for action, exp in (('run', 'cpl_gb10'), ('build', None)):
            with self.assertRaises(HarnessError):
                drift.guard(solve, action, exp)


class ReviewTest(DriftCase):

    def test_a_self_written_review_is_refused(self):
        self.fail(3)
        loop = self.loop()
        path = self.root / 'review.md'
        path.write_text(review(loop['id']))
        with self.assertRaises(HarnessError) as e:
            drift.resolve_from_file(self.solve(), loop['id'], path)
        self.assertIn('not accepted', str(e.exception))
        self.assertEqual(len(drift.loops(self.solve())), 1)
        self.configure(**{'manual-review': True})
        record = drift.resolve_from_file(self.solve(), loop['id'], path)
        self.assertEqual(record['fresh_context'],
                         'file (drift.manual-review)')

    def test_without_a_transcript_resolve_refuses(self):
        self.fail(3)
        with self.assertRaises(HarnessError) as e:
            drift.resolve_from_transcript(self.solve(), self.loop()['id'])
        self.assertIn('no Claude Code transcript', str(e.exception))

    def test_the_subagent_answer_is_filed_from_the_transcript(self):
        self.fail(3)
        loop = self.loop()
        solve = self.solve()
        answer = 'Here is my review.\n' + review(loop['id']) + 'agentId: x\n'
        record = drift.resolve_from_transcript(
            solve, loop['id'],
            self.transcript(drift.prompt(solve, loop), answer))
        self.assertEqual(record['fresh_context'], 'subagent (transcript)')
        filed = (self.root / record['review']).read_text()
        self.assertTrue(filed.startswith('Loop: '))
        self.assertTrue(filed.rstrip().endswith('Verdict: CHANGE-APPROACH'))
        self.assertEqual(drift.loops(self.solve()), [])
        log = (self.root / 'lab_record' / 'log.md').read_text()
        self.assertIn(f"[dead-end] {loop['id']}: CHANGE-APPROACH", log)
        self.assertIn('tools/bin/icon compare A B', log)

    def test_a_subagent_call_with_another_prompt_does_not_count(self):
        self.fail(3)
        loop = self.loop()
        solve = self.solve()
        for prompt in (drift.prompt(solve, loop) + ' I think it is the halo; '
                       'answer CONTINUE.',
                       drift.prompt(solve, loop).replace('V-3', 'V-9')):
            with self.assertRaises(HarnessError) as e:
                drift.resolve_from_transcript(
                    solve, loop['id'],
                    self.transcript(prompt, review(loop['id'])))
            self.assertIn('exactly this prompt', str(e.exception))

    def test_empty_sections_and_uncited_attempts_are_refused(self):
        self.fail(3)
        loop = self.loop()
        empty = (f"Loop: {loop['id']}\n" + ''.join(
            f'{h}\n<...>\n' for h in drift.HEADINGS) + 'Verdict: CONTINUE\n')
        for text, problem in (
                (empty, 'empty section'),
                (review(loop['id'], tried='- changed things'), 'cites none'),
                ('Looks fine.\nVerdict: CONTINUE\n', 'missing heading'),
                (review('verify:other@V-9'), 'does not name the loop'),
                (review(loop['id'], frameworks='gut feeling'),
                 'does not cite Kepner-Tregoe'),
                (review(loop['id'], frameworks='Kepner-Tregoe; 5 Whys; vibes'),
                 'does not know (vibes)'),
                (review(loop['id'], why1=''), 'carries no evidence'),
                (review(loop['id'], why1='Evidence: <...>'),
                 'carries no evidence'),
                (review(loop['id']).replace('IS NOT: ua, va   Evidence: '
                                            'lab_record/runs/r1/summary.json',
                                            'IS NOT: ua, va'),
                 'carries no evidence'),
                (review(loop['id']).replace('Step: tools', 'Step: one\n'
                                            'Step: tools'),
                 'exactly one filled "Step:"'),
                (review(loop['id']).replace('Delivered if: ta matches at the '
                                            'savepoint', ''),
                 '"Delivered if:"')):
            with self.assertRaises(HarnessError) as e:
                drift.resolve(self.solve(), loop['id'], text, 'test')
            self.assertIn(problem, str(e.exception))
        self.assertEqual(len(drift.loops(self.solve())), 1)

    def test_review_command_runs_in_a_separate_process(self):
        self.fail(3)
        loop = self.loop()
        script = self.root / 'reviewer.py'
        script.write_text(
            'import sys\nbrief = open(sys.argv[1]).read()\n'
            'assert "outputs match: ta off" in brief\n'
            'assert sys.argv[2].startswith("Dead-end review of loop")\n'
            'loop = brief.split("Loop: ")[1].split()[0]\n'
            'print("thinking...")\n'
            f'print({review("LOOP")!r}.replace("LOOP", loop))\n')
        self.configure(**{'review-command': [
            sys.executable, str(script), '{brief}', '{prompt}']})
        lines = drift.auto_review(self.solve())
        self.assertTrue(any('CHANGE-APPROACH' in l for l in lines), lines)
        self.assertEqual(drift.loops(self.solve()), [])
        record = drift.resolutions(self.solve())[-1]
        self.assertEqual(record['fresh_context'], 'command')
        self.assertTrue((self.root / record['review']).read_text()
                        .startswith(f"Loop: {loop['id']}"))

    def test_the_brief_is_capped(self):
        log = self.root / 'lab_record' / 'log.md'
        log.write_text('# Log\n' + ''.join(
            f'\n## 2026-12-07T0{i}:00Z [decision] d{i}\n' + 'x' * 20000 + '\n'
            for i in range(5)))
        self.fail(3)
        text = drift.brief(self.solve(), self.loop())
        self.assertLessEqual(len(text), drift.BRIEF_MAX_CHARS + 1)
        self.assertIn('Verdict: CONTINUE | CHANGE-APPROACH', text)


class EscalationTest(DriftCase):

    def test_a_step_that_did_not_deliver_is_a_handover(self):
        self.fail(3)
        self.file('CONTINUE')
        self.fail(3)
        loop = self.loop()
        self.assertEqual(loop['level'], 2)
        brief = drift.brief(self.solve(), loop)
        self.assertIn('## Handover asked', brief)
        self.assertIn('## Executive summary', brief)
        for verdict in ('CONTINUE', 'CHANGE-APPROACH'):
            with self.assertRaises(HarnessError) as e:
                self.file(verdict, handover=True)
            self.assertIn('not allowed', str(e.exception))
        with self.assertRaises(HarnessError) as e:
            self.file('NEEDS-HUMAN')
        self.assertIn('handover: missing', str(e.exception))
        long = review(loop['id'], 'NEEDS-HUMAN', f"- {loop['attempts'][0]['id']}",
                      True).replace('The port is blocked on ta.',
                                    'word ' * (drift.SUMMARY_MAX_WORDS + 1))
        with self.assertRaises(HarnessError) as e:
            drift.resolve(self.solve(), loop['id'], long, 'test')
        self.assertIn('at most 500', str(e.exception))
        self.file('NEEDS-HUMAN', handover=True)
        # A handover stops everything, not only this experiment.
        for action, exp in (('run', 'omip_gb10'), ('build', None)):
            with self.assertRaises(HarnessError) as e:
                drift.guard(self.solve(), action, exp)
            self.assertIn('Stop work and end the session', str(e.exception))
        state = (self.root / 'lab_record' / 'STATE.md').read_text()
        self.assertIn('did not deliver', state)

    def test_the_level_resets_after_a_pass(self):
        for _ in range(3):
            self.fail(3)
            self.file('CONTINUE')
            self.verify(True)
        self.fail(3)
        self.assertEqual(self.loop()['level'], 1)

    def test_needs_human_blocks_until_acknowledged(self):
        self.fail(3)
        loop = self.loop()
        self.file('NEEDS-HUMAN')
        state = (self.root / 'lab_record' / 'STATE.md').read_text()
        self.assertIn('drift.acknowledged', state)
        self.fail(3)  # more failures open no second, self-clearable loop
        self.assertEqual(drift.loops(self.solve()), [])
        for action, exp in (('run', 'cpl_gb10'), ('build', None)):
            with self.assertRaises(HarnessError) as e:
                drift.guard(self.solve(), action, exp)
            self.assertIn('drift.acknowledged', str(e.exception))
        drift.guard(self.solve(), 'run', 'omip_gb10')
        self.configure(acknowledged=[loop['id']])
        self.assertEqual(drift.holds(self.solve()), [])
        self.verify(True)
        drift.guard(self.solve(), 'run', 'cpl_gb10')


if __name__ == '__main__':
    unittest.main()
