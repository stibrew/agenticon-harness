"""The verification ledger: every check that was run, with how it was run.

Without a record, a failing check can be rerun with a looser tolerance, a
smaller variable list or a relaxed timing rule until it passes, and only the
pass reaches log.md. The ledger makes that visible: `icon verify` and
`icon quality` append one record per invocation, whatever the outcome, to
lab_record/verify/ledger.jsonl (evidence: only the CLIs write it, see
harness.guard.EVIDENCE_PATHS).

A record is canonical when it was compared against a reference or baseline,
used no override (the options that loosen a check) and ran from a harness
whose template paths were committed: every record carries the harness commit
and its dirty flag, so a check made by modified tooling is never evidence. Only a canonical pass
counts as evidence for a definition-of-done item (harness.dod) and for the
verifier agent. `shopping(...)` finds the pattern a reviewer should ask
about: a run that failed a canonical check and later passed a non-canonical
one.
"""
import json
from pathlib import Path

from harness import config, gitutil, machine, util

LEDGER = Path('verify') / 'ledger.jsonl'


def path(solve):
    return solve.run_root / LEDGER


def append(solve, kind, subject, passed, canonical, overrides, failures,
           detail=None):
    """Appends a record; returns its id (V-<stamp>-<n>)."""
    records = read(solve)
    record_id = f'V-{util.stamp()}-{len(records) + 1}'
    harness = harness_state(solve.root)
    if harness['dirty']:
        overrides = list(overrides) + ['harness dirty']
    record = {'id': record_id, 'kind': kind, 'subject': subject,
              'passed': bool(passed),
              'canonical': bool(canonical) and not harness['dirty'],
              'overrides': overrides, 'failures': failures[:20],
              'detail': detail or {}, 'harness_version': _version(solve),
              'harness': harness,
              'platform': machine.platform(solve.icon_machine),
              'at': util.utc_now()}
    target = path(solve)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, 'a') as f:
        f.write(json.dumps(record, sort_keys=True, default=str) + '\n')
    return record_id


def harness_state(root):
    """Commit of the harness repository and whether a template path
    (config.BOILERPLATE_PATHS, baselines excepted: they are instance state)
    has uncommitted changes. Outside git the harness cannot be shown clean,
    so it counts as dirty."""
    if not gitutil.is_repo(root):
        return {'commit': '', 'dirty': True}
    status = gitutil.git(root, 'status', '--porcelain', '--',
                         *config.BOILERPLATE_PATHS,
                         f':(exclude){config.BASELINE_DIR}', check=False)
    return {'commit': gitutil.head(root), 'dirty': bool(status.strip())}


def read(solve):
    target = path(solve)
    if not target.is_file():
        return []
    out = []
    for line in target.read_text().splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                out.append({'id': '?', 'corrupt': line[:200]})
    return out


def find(solve, record_id):
    for record in read(solve):
        if record.get('id') == record_id:
            return record
    return None


def is_evidence(record):
    """True for a canonical pass: the only kind a claim may cite."""
    return bool(record and record.get('passed') and record.get('canonical'))


def shopping(records):
    """Subjects that failed a canonical check and then passed only with
    overrides: [(subject, failed id, passed id)]."""
    out = []
    failed = {}
    for record in records:
        subject = record.get('subject')
        if record.get('canonical') and not record.get('passed'):
            failed.setdefault(subject, record.get('id'))
        elif record.get('passed') and not record.get('canonical') and \
                subject in failed:
            out.append((subject, failed[subject], record.get('id')))
        elif is_evidence(record):
            failed.pop(subject, None)
    return out


def summary(solve):
    """One line for the session context and the verifier."""
    records = read(solve)
    if not records:
        return 'verify ledger: empty'
    canonical = sum(1 for r in records if is_evidence(r))
    failed = sum(1 for r in records if not r.get('passed'))
    loose = sum(1 for r in records if r.get('passed') and
                not r.get('canonical'))
    line = (f'verify ledger: {len(records)} record(s), {canonical} canonical '
            f'pass, {loose} non-canonical pass, {failed} fail')
    shop = shopping(records)
    if shop:
        line += ('; LOOSENED AFTER FAILURE: ' + ', '.join(
            f'{s} ({a} -> {b})' for s, a, b in shop[:5]))
    return line


def _version(solve):
    try:
        return (Path(solve.root) / 'VERSION').read_text().strip()
    except OSError:
        return ''
