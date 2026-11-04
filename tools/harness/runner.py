"""Detached executor for a build or run job directory.

Started by harness.icon.spawn in its own session, so it outlives the agent
session that launched it. Usage: python3 -m harness.runner <job_dir>
"""
import sys
import traceback
from pathlib import Path

from harness import HarnessError, icon, util
from harness.config import Solve


def main(argv):
    job_dir = Path(argv[1]).resolve()
    job = util.read_json(job_dir / 'job.json')
    if not job:
        print(f'{job_dir}: no job.json', file=sys.stderr)
        return 2
    try:
        # Load solve.json inside the try: a missing or invalid file must be
        # recorded as a failed status, not an uncaught abort, so the job is
        # never lost (and a bare template clone with no solve.json behaves).
        solve = Solve.load()
        if job['kind'] == 'build':
            return icon.execute_build(solve, job_dir)
        if job['kind'] == 'run':
            return icon.execute_run(solve, job_dir)
        raise HarnessError(f"unknown job kind {job['kind']!r}")
    except HarnessError as e:
        icon.set_status(job_dir, 'failed', error=str(e))
        print(f'[agenticon] {e}', file=sys.stderr)
        return 1
    except Exception:
        icon.set_status(job_dir, 'failed', error=traceback.format_exc())
        raise


if __name__ == '__main__':
    sys.exit(main(sys.argv))
