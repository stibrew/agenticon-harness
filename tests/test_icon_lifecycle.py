"""Foreground jobs must not hold the machine lock when they die or hang.

Covers the hardening for served-model / machine stalls: the lock has a
heartbeat, a hung job is bounded by a timeout, and a signal kills the job's
process group and releases the lock.
"""
import json
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

from harness import icon
from harness.config import Solve
from harness.lock import Lock
from tests import support


class LockHeartbeatTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()
        self.path = self.root / '.harness' / 'lock'
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        support.remove(self.root)

    def test_fresh_lock_is_held(self):
        lock = Lock(self.path)
        lock.acquire('run:x')
        self.assertIsNotNone(Lock(self.path).status())

    def test_old_heartbeat_reclaims_lock(self):
        # A live pid with a heartbeat older than the threshold is abandoned.
        lock = Lock(self.path, stale_after_s=0.05)
        lock.acquire('run:x', pid=os.getpid())
        time.sleep(0.2)
        self.assertIsNone(Lock(self.path, stale_after_s=0.05).status())
        # ... and the next acquire succeeds.
        Lock(self.path, stale_after_s=0.05).acquire('run:y')

    def test_heartbeat_keeps_lock_fresh(self):
        lock = Lock(self.path, stale_after_s=0.5)
        lock.acquire('run:x', pid=os.getpid())
        time.sleep(0.3)
        lock.heartbeat()
        time.sleep(0.3)
        self.assertIsNotNone(Lock(self.path, stale_after_s=0.5).status())

    def test_dead_pid_is_reclaimed(self):
        lock = Lock(self.path)
        lock.acquire('run:x', pid=999999)
        self.assertIsNone(Lock(self.path).status())


class RunCommandTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()
        self.log = self.root / 'out.log'
        self.fh = open(self.log, 'w')

    def tearDown(self):
        self.fh.close()
        support.remove(self.root)

    def test_timeout_kills_process_group(self):
        # A child that ignores SIGTERM must still be killed (SIGKILL after the
        # grace period) and the timeout must be reported within a bounded time.
        rc_cmd = [sys.executable, '-c',
                  'import signal, time; signal.signal(signal.SIGTERM, '
                  'signal.SIG_IGN); time.sleep(30)']
        t0 = time.time()
        with self.assertRaises(icon.HarnessError):
            icon._run_command(rc_cmd, self.fh, str(self.root), 0.5, None)
        self.assertLess(time.time() - t0, icon.KILL_GRACE_S + 8)

    def test_holder_is_populated_while_running(self):
        # The signal handler reads the live child from the holder, so
        # _run_command must put it there and clear it afterwards.
        import threading

        holder = {}
        seen = {}

        def probe():
            for _ in range(100):
                if 'proc' in holder:
                    seen['proc'] = holder['proc']
                    return
                time.sleep(0.01)

        t = threading.Thread(target=probe)
        t.start()
        icon._run_command([sys.executable, '-c',
                           'import time; time.sleep(0.5)'],
                          self.fh, str(self.root), 5, holder)
        t.join()
        self.assertIn('proc', seen)
        self.assertNotIn('proc', holder)

    def test_returns_exit_code(self):
        rc = icon._run_command([sys.executable, '-c', 'raise SystemExit(3)'],
                               self.fh, str(self.root), 5, None)
        self.assertEqual(rc, 3)

    def test_signal_handler_releases_lock(self):
        path = self.root / '.harness' / 'lock'
        path.parent.mkdir(parents=True, exist_ok=True)
        lock = Lock(path)
        lock.acquire('run:x')
        holder = {}
        prev = icon._install_signal_handlers(lock, 'run:x', holder)
        try:
            os.kill(os.getpid(), signal.SIGTERM)
        except SystemExit:
            pass
        finally:
            icon._restore_signal_handlers(prev)
        self.assertFalse(path.exists())

    def test_signal_handler_kills_child_group(self):
        # The handler must reach the running child via the holder and kill it,
        # even though the parent is raising SystemExit.
        child = subprocess.Popen(
            [sys.executable, '-c', 'import time; time.sleep(30)'],
            start_new_session=True)
        holder = {'proc': child}
        path = self.root / '.harness' / 'lock'
        path.parent.mkdir(parents=True, exist_ok=True)
        lock = Lock(path)
        lock.acquire('run:x')
        prev = icon._install_signal_handlers(lock, 'run:x', holder)
        try:
            os.kill(os.getpid(), signal.SIGTERM)
        except SystemExit:
            pass
        finally:
            icon._restore_signal_handlers(prev)
        child.wait(timeout=15)
        self.assertIsNotNone(child.poll())


class SpawnTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()
        self.job = self.root / 'lab_record' / 'builds' / 'b1'
        self.job.mkdir(parents=True)
        (self.job / 'job.json').write_text('{"kind": "unknown"}')

    def tearDown(self):
        support.remove(self.root)

    def test_spawn_failure_marks_failed_when_no_status(self):
        status = icon._spawn_failure({})
        self.assertEqual(status['state'], 'failed')
        self.assertIn('runner exited', status['error'])

    def test_spawn_failure_keeps_existing_status(self):
        status = icon._spawn_failure({'state': 'failed', 'rc': 1})
        self.assertEqual(status['rc'], 1)
        self.assertNotIn('error', status)

    def test_spawn_started_on_valid_job(self):
        # A real runner on an unknown job kind writes a failed status; spawn
        # then reports started=True because a status appeared within the wait.
        import harness.icon as _icon
        old = _icon.SPAWN_WAIT_S
        _icon.SPAWN_WAIT_S = 10
        try:
            pid, status, started = _icon.spawn(self.job)
        finally:
            _icon.SPAWN_WAIT_S = old
        self.assertTrue(started)
        self.assertEqual(status.get('state'), 'failed')
        self.assertTrue((self.job / 'runner.log').exists())


class JobTimeoutConfigTest(unittest.TestCase):

    def _solve(self, data):
        root = support.make_root(solve={'name': 't', 'icon': {},
                                        'git': {}, 'run': data})
        self.addCleanup(support.remove, root)
        return Solve.load(root)

    def test_absent_timeout_is_none(self):
        solve = self._solve({})
        self.assertIsNone(icon._job_timeout(solve, 'run'))

    def test_positive_timeout(self):
        solve = self._solve({'timeout-s': 600})
        self.assertEqual(icon._job_timeout(solve, 'run'), 600.0)

    def test_zero_disables(self):
        solve = self._solve({'timeout-s': 0})
        self.assertIsNone(icon._job_timeout(solve, 'run'))


class JobStatusTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()
        self.job = self.root / 'lab_record' / 'runs' / 'j1'
        self.job.mkdir(parents=True)
        (self.job / 'job.json').write_text('{}')
        self._write_status('running', os.getpid())

    def tearDown(self):
        support.remove(self.root)

    def _write_status(self, state, pid):
        (self.job / 'status.json').write_text(json.dumps(
            {'state': state, 'pid': pid, 'updated': 't'}))

    def test_alive_pid_is_running(self):
        self.assertEqual(icon.job_status(self.job)['state'], 'running')

    def test_dead_pid_is_stale(self):
        self._write_status('running', 999999)
        self.assertEqual(icon.job_status(self.job)['state'], 'stale')

    def test_live_lock_holder_is_not_stale(self):
        # Runner pid gone, but the machine lock still names this job.
        self._write_status('running', 999999)
        holder = {'owner': 'run:j1', 'pid': 999999}
        self.assertEqual(icon.job_status(self.job, holder)['state'],
                         'running')

    def test_finished_job_untouched(self):
        self._write_status('finished', 999999)
        self.assertEqual(icon.job_status(self.job)['state'], 'finished')


class ExecuteRunTest(unittest.TestCase):
    """execute_run must keep the lock fresh through the gate and must record
    the run even when the gate itself fails."""

    def setUp(self):
        self.root = support.make_root(solve={
            'name': 't', 'icon': {}, 'git': {},
            'run-gate': {'enabled': True}})
        self.run_dir = self.root / 'lab_record' / 'runs' / 'r1'
        self.run_dir.mkdir(parents=True)
        (self.run_dir / 'run.log').write_text('Script run successfully: OK\n')
        (self.run_dir / 'job.json').write_text(json.dumps({
            'kind': 'run', 'run_id': 'r1', 'exp_id': 'exp',
            'change': 'baseline', 'previous_run': '', 'git_commit': 'abc',
            'source_dirty': 'no', 'sim_start': 't', 'time_step_s': 10,
            'simulated_s': 100, 'sample_interval': 0.05,
            'scripts_dir': str(self.run_dir), 'run_start': '/bin/true',
            'pre_script': '', 'exp_root': str(self.run_dir), 'build': {},
            'gate': True, 'dataset': '', 'notes': ''}))
        self.solve = Solve.load(self.root)

    def tearDown(self):
        support.remove(self.root)

    def _no_command(self, cmd, fh, cwd, timeout_s, on_signal, env=None):
        return 0

    def test_gate_wait_keeps_the_lock_fresh(self):
        # A gate that outlives the stale threshold must not let the lock be
        # reclaimed: the heartbeat runs through the wait. Production values are
        # heartbeat 15 s / stale 900 s; both are scaled down here.
        real_gate = icon._gate
        real_interval = icon.HEARTBEAT_INTERVAL_S
        icon.HEARTBEAT_INTERVAL_S = 0.05
        seen = {}

        def slow_gate(solve, job):
            # While gated, the lock the run holds must still look held, even at
            # a stale threshold far below the gate wait.
            lk = icon.lock(solve)
            time.sleep(0.4)
            seen['held'] = Lock(lk.path, stale_after_s=0.2).status()
            return {'gate': 'idle', 'gate_wait_s': 0, 'load_start': 0.0,
                    'gpu_start_pct': 0}

        icon._gate = slow_gate
        real_run = icon._run_command
        icon._run_command = self._no_command
        try:
            icon.execute_run(self.solve, self.run_dir)
        finally:
            icon._gate = real_gate
            icon._run_command = real_run
            icon.HEARTBEAT_INTERVAL_S = real_interval
        self.assertIsNotNone(seen.get('held'))
        self.assertEqual(seen['held']['owner'], 'run:r1')

    def test_raising_gate_still_records_the_run(self):
        def boom(solve, job):
            raise icon.HarnessError('gate exploded')

        real_gate = icon._gate
        icon._gate = boom
        try:
            rc = icon.execute_run(self.solve, self.run_dir)
        finally:
            icon._gate = real_gate
        self.assertEqual(rc, 1)
        summary = json.loads((self.run_dir / 'summary.json').read_text())
        self.assertEqual(summary['status'], 'failed')
        self.assertIn('gate exploded', summary['error'])
        rows = (self.root / 'lab_record' / 'runs.csv').read_text()
        self.assertIn('r1', rows)

    def test_pre_gate_error_still_records_the_run(self):
        # A non-HarnessError before the job starts must not lose the run.
        def boom(solve, job):
            raise OSError('no disk')

        real_gate = icon._gate
        icon._gate = boom
        try:
            rc = icon.execute_run(self.solve, self.run_dir)
        finally:
            icon._gate = real_gate
        self.assertEqual(rc, 1)
        rows = (self.root / 'lab_record' / 'runs.csv').read_text()
        self.assertIn('r1', rows)


    def test_busy_lock_queues_then_fails_loudly(self):
        # Feedback 0.8.0: a run started while another held the lock exited 0
        # and never ran. It must queue, then fail with a recorded reason.
        other = Lock(icon.lock(self.solve).path)
        other.acquire('run:other', pid=os.getpid())
        real_poll = icon.LOCK_POLL_S
        icon.LOCK_POLL_S = 0.05
        self.solve.data['run-gate']['lock-wait-s'] = 0.2
        try:
            rc = icon.execute_run(self.solve, self.run_dir)
        finally:
            icon.LOCK_POLL_S = real_poll
            other.release()
        self.assertEqual(rc, 1)
        status = json.loads((self.run_dir / 'status.json').read_text())
        self.assertEqual(status['state'], 'failed')
        self.assertIn('machine lock held by run:other', status['error'])
        rows = (self.root / 'lab_record' / 'runs.csv').read_text()
        self.assertIn('r1', rows)
        self.assertIn('did not start', rows)

    def test_queued_run_starts_when_the_lock_frees(self):
        other = Lock(icon.lock(self.solve).path)
        other.acquire('run:other', pid=os.getpid())
        real_poll, real_gate = icon.LOCK_POLL_S, icon._gate
        real_run = icon._run_command
        icon.LOCK_POLL_S = 0.05
        icon._gate = lambda solve, job: {'gate': 'skipped'}
        icon._run_command = self._no_command
        timer = threading.Timer(0.2, other.release)
        timer.start()
        try:
            rc = icon.execute_run(self.solve, self.run_dir)
        finally:
            timer.join()
            icon.LOCK_POLL_S, icon._gate = real_poll, real_gate
            icon._run_command = real_run
        self.assertEqual(rc, 0)
        summary = json.loads((self.run_dir / 'summary.json').read_text())
        self.assertEqual(summary['status'], 'finished')

class FindOutputsTest(unittest.TestCase):
    """Output discovery for the run template that writes per-chunk dirs."""

    def setUp(self):
        self.root = support.make_root()
        self.exp = self.root / 'cpl_x'

    def tearDown(self):
        support.remove(self.root)

    def _touch(self, rel):
        path = self.exp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('x')
        return path

    def test_chunk_dir_outputs_when_outdata_is_empty(self):
        # cpl_r2b4_gb10: 24 outputs in work/run_<chunk>/ next to linked inputs.
        (self.exp / 'outdata').mkdir(parents=True)
        out = self._touch('work/run_20140120T000000-20140120T025920/'
                          'cpl_x_atm_2d_mean_20140120T000000Z.nc')
        src = self._touch('inputs/bc_sst.nc')
        link = self.exp / 'work/run_20140120T000000-20140120T025920/bc_sst.nc'
        link.symlink_to(src)
        linked_named = (self.exp / 'work/run_20140120T000000-20140120T025920/'
                        'cpl_x_linked.nc')
        linked_named.symlink_to(src)
        found = icon.find_outputs(self.exp)
        self.assertEqual(list(found), [str(out.relative_to(self.exp))])

    def test_coupling_yaml_kept_with_the_run_record(self):
        out = self._touch('work/run_20140120T000000-20140120T025920/'
                          'coupling.yaml')
        run_dir = self.root / 'rec'
        run_dir.mkdir()
        digest = icon._capture_coupling_yaml(self.exp, run_dir)
        self.assertEqual((run_dir / 'coupling.yaml').read_text(), 'x')
        self.assertEqual(len(digest), 64)
        self.assertEqual(icon._capture_coupling_yaml(self.root / 'none',
                                                     run_dir), '')
        self.assertTrue(out.is_file())

    def test_outdata_wins_over_chunk_dirs(self):
        # OMIP configs write to outdata/; their baselines must not change.
        out = self._touch('outdata/cpl_x_oce_20100101T000000Z.nc')
        self._touch('work/run_20100101T000000-20100101T235959/cpl_x_y.nc')
        self.assertEqual(list(icon.find_outputs(self.exp)),
                         [str(out.relative_to(self.exp))])


if __name__ == '__main__':
    unittest.main()
