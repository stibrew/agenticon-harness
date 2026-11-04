"""The definition of done as a gate, not documentation (drift fix D4).

solve.json `definition-of-done` is prose, so it cannot be checked literally.
What can be checked is that the agent has confronted each item: lab_record/dod.md
mirrors the list as checkboxes, and `harness session end --task-complete`
refuses while any box is unticked. The box is the agent's claim, made once per
item, and it is visible in the lab record; the alternative today is nothing.
"""
import re
from pathlib import Path

from harness import HarnessError, util
from harness.config import Solve

# A ticked item may end in "(evidence: V-..., V-...)": ids of ledger records
# (verification.ledger). Every cited id must be a canonical pass, whatever
# the setting; with solve.json verify.dod-evidence = "required" every ticked
# item must cite at least one. Without this the box is a bare claim.
EVIDENCE = re.compile(r'\s*\(evidence:\s*([^)]*)\)\s*$')

DOD = Path('lab_record') / 'dod.md'
CHECKED = '[x]'
UNCHECKED = '[ ]'


def _items(root):
    return Solve.load(root).definition_of_done


def render(root):
    """The dod.md text for the current solve.json definition of done."""
    items = _items(root)
    lines = ['# Definition of done',
             '',
             'One box per solve.json `definition-of-done` entry, in order. Tick',
             'an item only when its evidence is in log.md, and cite the ledger',
             'records that prove it: `- [x] item (evidence: V-..., V-...)`.',
             '`harness session end --task-complete` refuses while any box is',
             'unticked or a cited record is not a canonical pass.',
             '']
    for item in items:
        lines.append(f'- {UNCHECKED} {item}')
    return '\n'.join(lines) + '\n'


def write(root, force=False):
    """Creates or refreshes dod.md; returns the path and whether it changed.

    Existing ticks are preserved by position when the item text is unchanged,
    so refreshing does not silently reset progress.
    """
    path = Path(root) / DOD
    new = render(root)
    if path.is_file() and not force:
        old = parse(root)
        if [t for _, t in old] == _items(root):
            return path, False
        # Preserve ticks where the item text at the same slot matches.
        new_lines = new.splitlines()
        boxes = [t for _, t in old]
        out = []
        slot = 0
        for line in new_lines:
            if line.startswith(f'- {UNCHECKED} '):
                text = line[len(f'- {UNCHECKED} '):]
                if slot < len(boxes) and boxes[slot] == text and \
                        old[slot][0]:
                    ids = cited(root)[slot][2]
                    line = f'- {CHECKED} {text}' + (
                        f" (evidence: {', '.join(ids)})" if ids else '')
                slot += 1
            out.append(line)
        new = '\n'.join(out) + '\n'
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
    problems = []
    for done, text, ids in cited(root):
        if not done:
            continue
        if required and not ids:
            problems.append(f'{text}: no evidence cited (verify.dod-evidence '
                            'is required; append "(evidence: <ledger id>)")')
        for record_id in ids:
            record = ledger.find(solve, record_id)
            if record is None:
                problems.append(f'{text}: {record_id} is not in the ledger')
            elif not ledger.is_evidence(record):
                why = 'failed' if not record.get('passed') else (
                    'non-canonical: ' + (', '.join(record.get('overrides'))
                                         or 'no reference'))
                problems.append(f'{text}: {record_id} is not evidence '
                                f'({why})')
    return problems


def status(root):
    """(done, total, [undone texts]) for the current checklist."""
    boxes = parse(root)
    undone = [t for done, t in boxes if not done]
    return len(boxes) - len(undone), len(boxes), undone


def check_complete(root):
    """Raises unless every definition-of-done item is ticked.

    A definition-of-done that is empty, or a missing dod.md, is an error: the
    gate must not pass by absence.
    """
    items = _items(root)
    if not items:
        raise HarnessError('solve.json definition-of-done is empty; '
                           '--task-complete has nothing to check')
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


def summary(root):
    """One line for the session-start context."""
    if not _items(root):
        return 'definition of done: solve.json has none'
    boxes = parse(root)
    if not boxes:
        return ('definition of done: lab_record/dod.md missing; run '
                '`tools/bin/harness dod`')
    done, total, _ = status(root)
    return f'definition of done: {done}/{total} ticked (lab_record/dod.md)'
