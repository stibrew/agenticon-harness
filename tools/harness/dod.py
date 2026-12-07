"""The definition of done as a gate, not documentation (drift fix D4).

solve.json `definition-of-done` is prose, so it cannot be checked literally.
What can be checked is that the agent has confronted each item: lab_record/dod.md
mirrors the list as checkboxes, and `harness session end --task-complete`
refuses while any box is unticked. The box is the agent's claim, made once per
item, and it is visible in the lab record; the alternative today is nothing.
"""
import fnmatch
import re
from pathlib import Path

from harness import HarnessError
from harness.config import Solve

# A ticked item may end in "(evidence: V-..., V-...)": ids of ledger records
# (verification.ledger). Every cited id must be a canonical pass, whatever
# the setting; with solve.json verify.dod-evidence = "required" every ticked
# item must cite at least one. Without this the box is a bare claim.
EVIDENCE = re.compile(r'\s*\(evidence:\s*([^)]*)\)\s*$')

DOD = Path('lab_record') / 'dod.md'
CHECKED = '[x]'
UNCHECKED = '[ ]'


# A definition-of-done item is prose (a string) or structured:
#   {"item": "<text>", "evidence": <requirement> | [<requirement>, ...]}
# A requirement names what a cited ledger record must be about:
#   kind     the ledger record's kind: run, compare, or one an extension
#            records
#   exp      run: the experiment id the run verified
#   against  run: "baseline" or "ref" (what it was compared with)
#   env      run: the build environment of the run
#   subject  fnmatch pattern on the record's subject
#   min      how many distinct cited records must match (default 1)
# A ticked structured item must cite canonical passes that satisfy every
# requirement, and every id it cites must match one of them: an unrelated
# canonical pass (a bit-identical savepoint compare) is not evidence for a
# run-level claim.
REQUIREMENT_KEYS = {'kind', 'exp', 'against', 'env', 'subject', 'min'}
RUN_ONLY = {'exp', 'against', 'env'}


def _requirements(item):
    """(text, [requirement]) of one item; raises on a malformed item."""
    if isinstance(item, str):
        return item, []
    if not isinstance(item, dict) or not isinstance(item.get('item'), str) \
            or not item['item'].strip():
        raise HarnessError(f'definition-of-done item {item!r}: a structured '
                           'item needs an "item" text')
    text, evidence = item['item'].strip(), item.get('evidence') or []
    reqs = evidence if isinstance(evidence, list) else [evidence]
    for req in reqs:
        where = f'definition-of-done item {text!r}'
        if not isinstance(req, dict) or not isinstance(req.get('kind'), str) \
                or not req['kind'].strip():
            raise HarnessError(f'{where}: evidence {req!r} needs "kind" '
                               '(run, compare, or a kind an extension '
                               'records)')
        unknown = set(req) - REQUIREMENT_KEYS
        if unknown:
            raise HarnessError(f'{where}: unknown evidence key(s) '
                               f'{sorted(unknown)}')
        if req['kind'] != 'run' and set(req) & RUN_ONLY:
            raise HarnessError(f'{where}: {sorted(set(req) & RUN_ONLY)} '
                               'apply to kind run only')
        if req.get('against', 'baseline') not in ('baseline', 'ref'):
            raise HarnessError(f'{where}: against must be baseline or ref')
        if not isinstance(req.get('min', 1), int) or req.get('min', 1) < 1:
            raise HarnessError(f'{where}: min must be a positive integer')
    return text, [dict(r) for r in reqs]


def validate(item):
    """Raises HarnessError when a definition-of-done item is malformed."""
    _requirements(item)


def item_specs(root):
    """[(text, [requirement])] for every definition-of-done item: the
    solve.json list first, then the GitHub source's issues (harness.issues),
    as of the last `harness dod sync`."""
    from harness import issues  # local: issues imports this module
    items = list(Solve.load(root).definition_of_done)
    items += issues.snapshot_items(root)
    return [_requirements(item) for item in items]


def _items(root):
    return [text for text, _ in item_specs(root)]


def describe(req):
    """'kind run, exp omip_r2b4, against baseline' for a requirement."""
    parts = [f"kind {req['kind']}"] + [
        f'{key} {req[key]}' for key in ('exp', 'against', 'env', 'subject')
        if key in req]
    return ', '.join(parts)


def matches(req, record):
    """True when a ledger record is about what the requirement names."""
    detail = record.get('detail') or {}
    if record.get('kind') != req['kind']:
        return False
    if 'subject' in req and not fnmatch.fnmatchcase(
            str(record.get('subject', '')), req['subject']):
        return False
    if 'exp' in req and detail.get('exp_id') != req['exp']:
        return False
    if 'env' in req and detail.get('env') != req['env']:
        return False
    if 'against' in req and not detail.get(req['against']):
        return False
    return True


def render(root):
    """The dod.md text for the current solve.json definition of done."""
    specs = item_specs(root)
    lines = ['# Definition of done',
             '',
             'One box per solve.json `definition-of-done` entry, in order. Tick',
             'an item only when its evidence is in log.md, and cite the ledger',
             'records that prove it: `- [x] item (evidence: V-..., V-...)`.',
             '`harness session end --task-complete` refuses while any box is',
             'unticked or a cited record is not a canonical pass. An item',
             'with a "needs" line accepts only records that match it.',
             '']
    for text, reqs in specs:
        lines.append(f'- {UNCHECKED} {text}')
        for req in reqs:
            count = req.get('min', 1)
            lines.append(f'  - needs {count} canonical pass(es) of '
                         f'{describe(req)}')
    return '\n'.join(lines) + '\n'


def write(root, force=False):
    """Creates or refreshes dod.md; returns the path and whether it changed.

    Ticks and citations are kept for every item whose key is unchanged: the
    text for a solve.json item, `owner/name#N` for a GitHub issue (so a
    retitled issue keeps its tick). force resets every box.
    """
    from harness import issues
    path = Path(root) / DOD
    lines = render(root).splitlines()
    if path.is_file() and not force:
        kept = {issues.key(text): (done, ids)
                for done, text, ids in cited(root)}
        for n, line in enumerate(lines):
            prefix = f'- {UNCHECKED} '
            if not line.startswith(prefix):
                continue
            text = line[len(prefix):]
            done, ids = kept.get(issues.key(text), (False, []))
            if done:
                lines[n] = f'- {CHECKED} {text}' + (
                    f" (evidence: {', '.join(ids)})" if ids else '')
    new = '\n'.join(lines) + '\n'
    old_text = path.read_text() if path.is_file() else ''
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new)
    return path, new != old_text


def parse(root):
    """[(done, text)] for the checkbox lines in dod.md, in file order."""
    path = Path(root) / DOD
    if not path.is_file():
        return []
    found = []
    for line in path.read_text().splitlines():
        text = line.strip()
        for mark in (CHECKED, UNCHECKED):
            prefix = f'- {mark} '
            if text.startswith(prefix):
                found.append((mark == CHECKED,
                              EVIDENCE.sub('', text[len(prefix):])))
                break
    return found


def cited(root):
    """[(done, text, [ledger ids])] for the checkbox lines in dod.md."""
    path = Path(root) / DOD
    if not path.is_file():
        return []
    out = []
    for line in path.read_text().splitlines():
        text = line.strip()
        for mark in (CHECKED, UNCHECKED):
            prefix = f'- {mark} '
            if text.startswith(prefix):
                body = text[len(prefix):]
                match = EVIDENCE.search(body)
                ids = [i.strip() for i in match.group(1).split(',')
                       if i.strip()] if match else []
                out.append((mark == CHECKED, EVIDENCE.sub('', body), ids))
                break
    return out


def evidence_problems(root):
    """Why the ticked items' evidence does not hold, as text lines."""
    from verification import ledger  # local: keeps dod import-light
    solve = Solve.load(root)
    required = str(solve.verify.get('dod-evidence', 'optional')) == 'required'
    needs = dict(item_specs(root))
    problems = []
    for done, text, ids in cited(root):
        if not done:
            continue
        reqs = needs.get(text, [])
        if (required or reqs) and not ids:
            problems.append(f'{text}: no evidence cited (append "(evidence: '
                            '<ledger id>)")')
        good = []
        for record_id in ids:
            record = ledger.find(solve, record_id)
            if record is None:
                problems.append(f'{text}: {record_id} is not in the ledger')
            elif not ledger.is_evidence(record):
                why = 'failed' if not record.get('passed') else (
                    'non-canonical: ' + (', '.join(record.get('overrides')
                                                   or []) or 'no reference'))
                problems.append(f'{text}: {record_id} is not evidence '
                                f'({why})')
            elif reqs and not any(matches(r, record) for r in reqs):
                problems.append(
                    f'{text}: {record_id} does not match the item '
                    f"(it is kind {record.get('kind')}, subject "
                    f"{record.get('subject')!r}; the item needs "
                    + '; '.join(describe(r) for r in reqs) + ')')
            else:
                good.append(record)
        for req in reqs:
            count = len({r.get('id') for r in good if matches(req, r)})
            if count < req.get('min', 1):
                problems.append(
                    f"{text}: needs {req.get('min', 1)} canonical pass(es) "
                    f'of {describe(req)}, cited {count}')
    return problems


def status(root):
    """(done, total, [undone texts]) for the current checklist."""
    boxes = parse(root)
    undone = [t for done, t in boxes if not done]
    return len(boxes) - len(undone), len(boxes), undone


def check_complete(root, transport=None):
    """Raises unless every definition-of-done item is ticked.

    A definition-of-done that is empty, or a missing dod.md, is an error: the
    gate must not pass by absence. With a GitHub source the issues are read
    again first, so an issue added since the last sync is an unticked item;
    when GitHub cannot be read the task cannot close.
    """
    from harness import issues
    issues.sync(root, transport=transport)
    items = _items(root)
    if not items:
        raise HarnessError('the definition of done is empty (solve.json '
                           'and its GitHub source); --task-complete has '
                           'nothing to check')
    boxes = parse(root)
    if not boxes:
        raise HarnessError('lab_record/dod.md is missing; run '
                           '`tools/bin/harness dod` to create it from '
                           'solve.json')
    texts = [t for _, t in boxes]
    if texts != list(items):
        raise HarnessError('lab_record/dod.md does not match solve.json '
                           'definition-of-done (an item was removed, added, '
                           'reordered or reworded); run `tools/bin/harness '
                           'dod init` to restore it')
    done, total, undone = status(root)
    if undone:
        lines = '\n'.join(f'  - {t}' for t in undone)
        raise HarnessError(f'{len(undone)} of {total} definition-of-done '
                           f'item(s) unticked in lab_record/dod.md:\n{lines}')
    problems = evidence_problems(root)
    if problems:
        lines = '\n'.join(f'  - {p}' for p in problems)
        raise HarnessError('definition-of-done evidence does not hold:\n'
                           + lines)
    return done, total


def issue_items(root, repo, number):
    """The checklist texts that belong to issue repo#number (harness.issues
    writes them as "<repo>#<N>: <line>" or "<repo>#<N> <title>")."""
    head = re.compile(rf'^{re.escape(repo)}#{number}(?::|\s)')
    return [text for text in _items(root) if head.match(text)]


def check_issue_complete(root, repo, number, transport=None, sync=True):
    """As check_complete, for the items of one issue only: one pull request
    per finished issue. Returns (done, total) of that issue. `sync=False`
    when the caller has just re-read GitHub (a packet of issues)."""
    from harness import issues
    if sync:
        issues.sync(root, transport=transport)
    wanted = issue_items(root, repo, number)
    if not wanted:
        raise HarnessError(f'{repo}#{number} has no definition-of-done items '
                           '(not an issue of solve.json github, or not '
                           'synced)')
    boxes = parse(root)
    if [t for _, t in boxes] != _items(root):
        raise HarnessError('lab_record/dod.md does not match the definition '
                           'of done; run `tools/bin/harness dod init`')
    undone = [t for done, t in boxes if t in wanted and not done]
    if undone:
        lines = '\n'.join(f'  - {t}' for t in undone)
        raise HarnessError(f'{len(undone)} of {len(wanted)} item(s) of '
                           f'{repo}#{number} unticked in lab_record/dod.md:\n'
                           + lines)
    problems = [p for p in evidence_problems(root)
                if any(p.startswith(t + ':') for t in wanted)]
    if problems:
        lines = '\n'.join(f'  - {p}' for p in problems)
        raise HarnessError(f'{repo}#{number}: definition-of-done evidence '
                           'does not hold:\n' + lines)
    return len(wanted), len(wanted)


def summary(root):
    """One line for the session-start context."""
    try:
        items = _items(root)
    except HarnessError as e:
        return f'definition of done: {e}'
    if not items:
        return 'definition of done: solve.json has none'
    boxes = parse(root)
    if not boxes:
        return ('definition of done: lab_record/dod.md missing; run '
                '`tools/bin/harness dod`')
    done, total, _ = status(root)
    return f'definition of done: {done}/{total} ticked (lab_record/dod.md)'
