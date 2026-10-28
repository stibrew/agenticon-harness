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


if __name__ == '__main__':
    unittest.main()
