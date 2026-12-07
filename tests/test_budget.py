"""allowed-scope.budget is enforced: sessions and GPU hours."""
import datetime
import json
import unittest

from harness import HarnessError, budget, session, util
from harness.config import Solve
from tests import support


class BudgetTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()

    def tearDown(self):
        support.remove(self.root)

    def solve(self, caps):
        data = json.loads((self.root / 'solve.json').read_text())
        data['allowed-scope'] = {'budget': caps}
        (self.root / 'solve.json').write_text(json.dumps(data))
        return Solve.load(self.root)

    def add_run(self, run_id, kind, wall_s):
        run_dir = self.root / 'lab_record' / 'runs' / run_id
        run_dir.mkdir(parents=True)
        util.write_json(run_dir / 'job.json', {'build_kind': kind})
        util.write_json(run_dir / 'status.json', {'state': 'finished',
                                                  'wall_s': wall_s})

    def add_session(self, n):
        with open(self.root / 'session_stats.csv', 'a') as f:
            f.write(f's{n},2026-01-01,2026-01-01,claude,1,1,x,,,,,0\n')

    def test_no_caps_is_no_limit(self):
        solve = self.solve({'max-sessions': None, 'max-gpu-hours': 0})
        self.add_session(1)
        budget.check(solve)
        self.assertIn('no caps', budget.summary(solve))

    def test_gpu_hours_count_only_gpu_runs(self):
        solve = self.solve({'max-gpu-hours': 1})
        self.add_run('r1', 'gpu', 1800)
        self.add_run('r2', 'cpu', 7200)
        self.assertAlmostEqual(budget.gpu_hours_used(solve), 0.5)
        budget.check(solve)
        self.add_run('r3', 'gpu', 1800)
        with self.assertRaises(HarnessError) as ctx:
            budget.check(solve, gpu=True, what='a run of x')
        self.assertIn('max-gpu-hours 1 of 1', str(ctx.exception))
        budget.check(solve, gpu=False)  # a CPU run or a build still goes
        self.assertIn('BUDGET REACHED', budget.summary(solve))

    def test_sessions_cap(self):
        solve = self.solve({'max-sessions': 2})
        self.add_session(1)
        budget.check(solve, gpu=False)
        self.add_session(2)
        with self.assertRaises(HarnessError):
            budget.check(solve, gpu=False, what='a build')

    def test_bad_cap_is_an_error(self):
        for cap in ('many', -1):
            with self.subTest(cap=cap):
                solve = self.solve({'max-sessions': cap})
                with self.assertRaises(HarnessError):
                    budget.status(solve)

    def test_the_old_key_names_are_an_error(self):
        for old in ('sessions', 'gpu-hours'):
            with self.subTest(old=old):
                solve = self.solve({old: 3})
                with self.assertRaises(HarnessError) as ctx:
                    budget.check(solve)
                self.assertIn('max-' + old, str(ctx.exception))

    def test_a_running_gpu_run_counts_its_elapsed_time(self):
        solve = self.solve({'max-gpu-hours': 1})
        run_dir = self.root / 'lab_record' / 'runs' / 'r1'
        run_dir.mkdir(parents=True)
        util.write_json(run_dir / 'job.json', {'build_kind': 'gpu'})
        started = datetime.datetime.now(
            datetime.timezone.utc) - datetime.timedelta(hours=2)
        util.write_json(run_dir / 'status.json', {
            'state': 'running',
            'updated': started.strftime('%Y-%m-%dT%H:%M:%SZ')})
        self.assertAlmostEqual(budget.gpu_hours_used(solve), 2.0, places=2)
        with self.assertRaises(HarnessError):
            budget.check(solve, gpu=True)

    def test_started_sessions_count_without_an_end(self):
        # opencode has no SessionEnd hook: a session that started and never
        # ran `harness session end` still uses up one of the cap.
        solve = self.solve({'max-sessions': 2})
        session.start(self.root, 'a')
        budget.check(solve, gpu=False)
        session.start(self.root, 'b')
        budget.check(solve, gpu=False)
        session.start(self.root, 'b')  # a resume is the same session
        budget.check(solve, gpu=False)
        session.start(self.root, 'c')
        with self.assertRaises(HarnessError):
            budget.check(solve, gpu=False)


if __name__ == '__main__':
    unittest.main()
