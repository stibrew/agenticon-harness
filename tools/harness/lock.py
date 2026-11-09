"""One machine, one GPU: a pid-checked lock shared by builds and runs.

A holder whose pid is gone is stale and dropped. A holder that is alive but
hung (a wedged ICON run, a stalled runner) is caught by a heartbeat: the
holder touches the lock file's mtime while it works, and a lock whose mtime is
older than `stale_after_s` is treated as abandoned. Both are needed because a
hung process keeps its pid alive forever.
"""
import json
import os
import time

from harness import HarnessError, util

# A build or run touches the heartbeat every few seconds; a lock quiet for
# this long is considered abandoned. Generous so a slow build step does not
# look stale, short enough that a dead session does not block the machine for
# a whole session cycle.
STALE_AFTER_S = 900.0


class Lock:

    def __init__(self, path, stale_after_s=STALE_AFTER_S):
        self.path = path
        self.stale_after_s = stale_after_s

    def heartbeat(self):
        """Marks the lock as actively held; safe to call from any thread."""
        try:
            os.utime(self.path, None)
        except OSError:
            pass

    def age_s(self):
        """Seconds since the last heartbeat, or None if the lock is absent."""
        try:
            return max(0.0, time.time() - self.path.stat().st_mtime)
        except OSError:
            return None

    def _is_stale(self, data):
        """A holder with a dead pid, or an alive one gone quiet too long."""
        if not util.pid_alive(data.get('pid')):
            return True, 'holder pid is gone'
        age = self.age_s()
        if age is not None and age > self.stale_after_s:
            return True, (f'holder pid {data.get("pid")} alive but no '
                          f'heartbeat for {age:.0f}s')
        return False, ''

    def status(self):
        """Holder as a dict, or None. A stale holder is dropped and noted."""
        try:
            data = json.loads(self.path.read_text())
        except FileNotFoundError:
            return None
        except json.JSONDecodeError:
            self.path.unlink(missing_ok=True)
            return None
        stale, reason = self._is_stale(data)
        if stale:
            self.path.unlink(missing_ok=True)
            data['_reclaimed_reason'] = reason
            return None
        return data

    def acquire(self, owner, pid=None):
        held = self.status()
        if held:
            raise HarnessError(
                f"machine lock held by {held['owner']} (pid {held['pid']}) "
                f"since {held['since']}; one build or run at a time")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {'owner': owner, 'pid': pid or os.getpid(),
                'since': util.utc_now()}
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise HarnessError('machine lock taken concurrently; retry')
        with os.fdopen(fd, 'w') as f:
            json.dump(data, f)
        return data

    def acquire_wait(self, owner, timeout_s, poll_s=5.0, on_wait=None):
        """Acquires the lock, waiting up to timeout_s for the holder to finish.

        Raises HarnessError when the lock is still held at the deadline. Two
        waiters race for a freed lock; acquire's O_EXCL keeps it one at a
        time, but the order between waiters is not first come first served.
        on_wait(holder) is called once, the first time the lock is busy.
        """
        deadline = time.time() + timeout_s
        notified = False
        while True:
            try:
                return self.acquire(owner)
            except HarnessError as e:
                if time.time() >= deadline:
                    raise HarnessError(f'{e}; gave up after {timeout_s:g}s')
                if on_wait and not notified:
                    on_wait(self.status())
                    notified = True
                time.sleep(poll_s)

    def release(self, owner=None):
        held = self.status()
        if held and (owner is None or held['owner'] == owner):
            self.path.unlink(missing_ok=True)
