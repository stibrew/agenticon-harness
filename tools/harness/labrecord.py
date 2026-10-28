"""lab_record helpers: log entries, STATE.md needs-human items, outcomes."""
from pathlib import Path

from harness import util

LOG = Path('lab_record') / 'log.md'
STATE = Path('lab_record') / 'STATE.md'
NEEDS_HUMAN = '## Needs human'

# What a fresh instance starts with (harness init writes these).
TEMPLATES = {
    'STATE.md': """# State
Task: (not started) - fill solve.json, then rewrite this file at the end of the first session
Updated: never

## Status
No session has run yet. The harness is set up; ICON source and build paths
are to be provided in solve.json.

## Next step
Read solve.json. If icon.source-dir is set, run tools/bin/icon status and
write lab_record/plan.md from the definition of done. Run
`tools/bin/harness dod init` once solve.json has a definition-of-done, so the
task cannot be closed before every item is ticked.

## Open questions
- none

## Needs human
- none

## Runs of note
- none
""",
    'log.md': """# Log

Append-only. One entry per event, newest last. Format and tags: see the
lab-record skill.
""",
    'plan.md': """# Plan: (none yet)
Definition of done: (copy from solve.json)

### Task 1: (write the plan from solve.json)
- [ ] read solve.json and tools/bin/icon status
- [ ] write the tasks, each ending in a verification
- [ ] have the plan-review agent check it
""",
}


def append_log(root, tag, title, body=''):
    path = Path(root) / LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'a') as f:
        f.write(f'\n## {util.utc_now()[:16]}Z [{tag}] {title}\n')
        if body:
            f.write(body.rstrip() + '\n')


def last_entries(root, n):
    try:
        text = (Path(root) / LOG).read_text()
    except FileNotFoundError:
        return ''
    entries = text.split('\n## ')
    return '\n## '.join(entries[-n:]) if len(entries) > 1 else ''


# Tags whose entries a later session must not have to rediscover: the calls
# already made and the traps already hit. Kept visible at session start even
# when they are old (drift fix D6).
DECISION_TAGS = ('decision', 'deviation', 'dead-end', 'refused', 'needs-human')


def entries_with_tags(root, tags, n=12):
    """The last n entries carrying any of `tags`, newest last."""
    try:
        text = (Path(root) / LOG).read_text()
    except FileNotFoundError:
        return ''
    entries = ['## ' + e for e in text.split('\n## ')[1:]]
    wanted = [e for e in entries
              if any(f'[{tag}]' in e.splitlines()[0] for tag in tags)]
    return '\n'.join(wanted[-n:])


def state_mtime(root):
    try:
        return (Path(root) / STATE).stat().st_mtime
    except FileNotFoundError:
        return 0.0


def latest_mtime(path):
    """Newest mtime under `path` (file or tree), or 0.0 if it does not exist.

    Used to tell whether a session changed the lab record: the instance files
    are gitignored in the template, so `git status` cannot see them.
    """
    path = Path(path)
    if path.is_file():
        return path.stat().st_mtime
    if not path.is_dir():
        return 0.0
    newest = 0.0
    for child in path.rglob('*'):
        try:
            newest = max(newest, child.stat().st_mtime)
        except OSError:
            continue
    return newest


def add_needs_human(root, command, why):
    """Adds a bullet under '## Needs human' in STATE.md and logs it."""
    path = Path(root) / STATE
    text = path.read_text() if path.exists() else '# State\n'
    if NEEDS_HUMAN not in text:
        text = text.rstrip('\n') + f'\n\n{NEEDS_HUMAN}\n'
    head, marker, rest = text.partition(NEEDS_HUMAN + '\n')
    section, next_marker, tail = rest.partition('\n## ')
    lines = [l for l in section.splitlines() if l.strip() != '- none']
    lines.append(f'- `{command}` - {why}')
    section = '\n'.join(lines).rstrip('\n') + '\n'
    text = head + marker + section + (next_marker + tail if next_marker else '')
    path.write_text(text)
    append_log(root, 'needs-human', command, why)
