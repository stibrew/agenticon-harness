"""The definition of done as a gate, not documentation (drift fix D4).

solve.json `definition-of-done` is prose, so it cannot be checked literally.
What can be checked is that the agent has confronted each item: lab_record/dod.md
mirrors the list as checkboxes, and `harness session end --task-complete`
refuses while any box is unticked. The box is the agent's claim, made once per
item, and it is visible in the lab record; the alternative today is nothing.
"""
from pathlib import Path

from harness import HarnessError, util
from harness.config import Solve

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
             'an item only when its evidence is in log.md. `harness session end',
             '--task-complete` refuses while any box is unticked.',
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
                    line = f'- {CHECKED} {text}'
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
                found.append((mark == CHECKED, text[len(prefix):]))
                break
    return found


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
    done, total, undone = status(root)
    if undone:
        lines = '\n'.join(f'  - {t}' for t in undone)
        raise HarnessError(f'{len(undone)} of {total} definition-of-done '
                           f'item(s) unticked in lab_record/dod.md:\n{lines}')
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
