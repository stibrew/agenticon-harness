"""One machine, one GPU: a pid-checked lock shared by builds and runs."""
import json
import os

from harness import HarnessError, util


class Lock:

    def __init__(self, path):
        self.path = path

    def status(self):
        """Holder as a dict, or None. A holder whose pid is gone is dropped."""
        try:
            data = json.loads(self.path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return None
        if not util.pid_alive(data.get('pid')):
            self.path.unlink(missing_ok=True)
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

    def release(self, owner=None):
        held = self.status()
        if held and (owner is None or held['owner'] == owner):
            self.path.unlink(missing_ok=True)
