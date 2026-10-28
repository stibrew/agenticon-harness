"""A throwaway harness root with a solve.json and an empty runs.csv."""
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from harness import registry, stats

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

RUNS_HEADER = ','.join(registry.RUN_COLUMNS) + '\n'
STATS_HEADER = stats.HEADER


def make_root(solve=None, git=False):
    root = Path(tempfile.mkdtemp(prefix='harness-test-'))
    (root / 'lab_record' / 'runs').mkdir(parents=True)
    (root / 'lab_record' / 'runs.csv').write_text(RUNS_HEADER)
    (root / 'lab_record' / 'STATE.md').write_text(
        '# State\n\n## Needs human\n- none\n\n## Runs of note\n- none\n')
    (root / 'lab_record' / 'log.md').write_text('# Log\n')
    (root / 'session_stats.csv').write_text(STATS_HEADER)
    (root / '.gitignore').write_text('.harness/\ntranscript.jsonl\n')
    (root / 'solve.json').write_text(json.dumps(solve or {
        'name': 'test', 'goal': 'test goal', 'icon': {}, 'git': {
            'user-name': 'Test Agent', 'user-email': 'agent@example.org'}}))
    if git:
        for args in (['init', '-q'], ['add', '.'],
                     ['-c', 'user.name=t', '-c', 'user.email=t@t',
                      'commit', '-q', '-m', 'init']):
            subprocess.run(['git', '-C', str(root), *args], check=True,
                           capture_output=True)
    return root


def remove(root):
    shutil.rmtree(root, ignore_errors=True)


def bare_root(git=False):
    """A template clone before `harness init`: no instance files at all."""
    root = Path(tempfile.mkdtemp(prefix='harness-bare-'))
    if git:
        for args in (['init', '-q'], ['-c', 'user.name=t', '-c',
                                      'user.email=t@t', 'commit', '-q',
                                      '--allow-empty', '-m', 'init']):
            subprocess.run(['git', '-C', str(root), *args], check=True,
                           capture_output=True)
    return root
