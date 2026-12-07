"""Loop detection: the harness, not the agent, notices a course of action
that keeps failing, and makes a fresh-context look happen before it is
repeated.

A long session drifts into a dead end by repeating itself: a strict
`icon verify` fails, the agent changes something small, rebuilds, reruns and
fails the same check again. The `debugging` skill describes the reset, but an
agent deep in the loop does not invoke it. So the records decide.

Streams. Attempts are read from the evidence only the CLIs write:
- `verify:<exp>/<baseline|ref|none>`: ledger `run` records, one attempt per
  run id (verifying one run again is not a new attempt). Against a reference
  only a canonical pass ends a series of failures; a pass with overrides or
  an unproven reference neither counts nor resets.
- `run:<exp>`: failed runs in runs.csv. `build:<step>`: failed builds in
  builds.csv, counted only while the first error line of the build log
  stays the same (fixing compile errors one by one is progress).
- `compare:<reference>` and `quality:quality`: ledger records.
- `loosened:<run>`: a check that failed canonically and then passed only
  with overrides (ledger.shopping). A loop at once.

A loop is `max-repeats` (default 3) failures in a row in one stream. While
it is open `icon build` refuses, and so does `icon run` of the experiment
the stream belongs to; other experiments keep running.

The fresh-context look is enforced, not requested. The harness writes the
brief under lab_record/verify/drift/ (evidence: the agent cannot edit it)
and accepts a review only from a context that is provably not the stuck
agent's:
- `harness drift review LOOP` runs `drift.review-command` in a separate
  process and files its output; `icon verify` does this itself when a
  failure opens a loop.
- Under Claude Code, `harness drift resolve LOOP` takes the answer of the
  `dead-end-review` subagent from the session transcript. It must have been
  called with exactly the prompt `harness drift show` prints (the loop id
  and the brief's path, nothing else), so the stuck agent cannot pass its
  theory along, and what is filed is what the subagent returned.
- `resolve --review FILE` files a hand-written review only when the human
  set solve.json `drift.manual-review`.
A review must name the loop, fill every section, cite an attempt and end in
an allowed verdict. Filing writes the review next to the brief, the
`[dead-end]` entry in log.md and, for NEEDS-HUMAN, the needs-human item.

Escalation counts the reviews of a stream since its last pass: the first
allows CONTINUE, the second does not, from the third only NEEDS-HUMAN.
A NEEDS-HUMAN verdict keeps the stream blocked until the human adds the
loop id to solve.json `drift.acknowledged` (solve.json is outside the
agent's write scope).

solve.json `drift` (all optional):
  max-repeats        failures in a row that make a loop (default 3, min 2)
  review-command     argv of the reviewer; `{prompt}` is replaced by the
                     one-line prompt, `{brief}` by the brief's path. Unset,
                     and without a Claude Code transcript, `opencode run
                     --agent dead-end-review {prompt}` when opencode is
                     installed.
  review-timeout-s   timeout of review-command (default 1800)
  manual-review      true: the human accepts `resolve --review FILE`
  acknowledged       loop ids whose NEEDS-HUMAN verdict the human answered
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

from harness import HarnessError, labrecord, registry, session, util
from verification import ledger

DRIFT = Path('verify') / 'drift.jsonl'
REVIEWS = Path('verify') / 'drift'
DEFAULT_MAX_REPEATS = 3
DEFAULT_REVIEW_TIMEOUT_S = 1800
AGENT = 'dead-end-review'
OPENCODE_COMMAND = ['opencode', 'run', '--agent', AGENT, '{prompt}']
VERDICTS = ('CONTINUE', 'CHANGE-APPROACH', 'NEEDS-HUMAN')
HEADINGS = ('## Problem (is / is not)', '## What was tried',
            '## Root cause (5 whys)', '## Alternatives',
            '## Recommendation')
FAILURES_SHOWN = 4
DECISIONS_SHOWN = 6
BRIEF_MAX_CHARS = 24000
BUILD_LOG_BYTES = 4 * 1024 * 1024
ERROR_LINE = re.compile(r'\b(error|fatal|undefined reference)\b', re.I)
WHAT = {'verify': 'failed verifications', 'run': 'failed runs',
        'build': 'failed builds with the same first error',
        'compare': 'failed comparisons', 'quality': 'failed quality gates',
        'loosened': 'a check loosened after it failed'}


def _drift(solve, key, default=None):
    return solve.get('drift', key, default=default)


def max_repeats(solve):
    try:
        n = int(_drift(solve, 'max-repeats') or DEFAULT_MAX_REPEATS)
    except (TypeError, ValueError):
        n = DEFAULT_MAX_REPEATS
    return max(2, n)


# --- streams of attempts -------------------------------------------------

def _attempt(record_id, ok, at, failures=(), note='', sig=None):
    return {'id': record_id, 'ids': [record_id], 'ok': ok, 'at': at,
            'failures': list(failures)[:FAILURES_SHOWN], 'note': note,
            'sig': sig}


def _stream(out, key, stream, subject, exp=None):
    return out.setdefault(key, {'key': key, 'stream': stream,
                                'subject': subject, 'exp': exp,
                                'attempts': []})


def _verify_record(out, record, runs, by_run):
    detail = record.get('detail') or {}
    run_id = record.get('subject')
    exp = detail.get('exp_id') or (runs.get(run_id) or {}).get('exp_id') \
        or run_id
    against = ('baseline' if detail.get('baseline') else
               'ref' if detail.get('ref') else 'none')
    if not record.get('passed'):
        ok = False
    elif against == 'none' or ledger.is_evidence(record):
        ok = True
    else:
        ok = None  # passed, but not as evidence: neither a failure nor a reset
    key = f'verify:{exp}/{against}'
    seen = by_run.get((key, run_id))
    if seen is not None:  # the same run verified again: the same attempt
        seen['ids'].append(record.get('id', '?'))
        if ok is not None:
            seen['ok'] = ok
            seen['id'] = record.get('id', '?')
            seen['failures'] = (record.get('failures') or [])[:FAILURES_SHOWN]
        return
    if ok is None:
        return
    change = (runs.get(run_id) or {}).get('change', '')
    attempt = _attempt(record.get('id', '?'), ok, record.get('at', ''),
                       record.get('failures') or [],
                       f'run {run_id}' + (f': {change}' if change else ''))
    by_run[(key, run_id)] = attempt
    _stream(out, key, 'verify', f'{exp} against {against}',
            exp)['attempts'].append(attempt)


def build_signature(root, log):
    """The first error line of a build log, digits masked; '' if unreadable."""
    for path in (Path(log), Path(root) / log):
        try:
            with open(path, errors='replace') as f:
                text = f.read(BUILD_LOG_BYTES)
        except OSError:
            continue
        for line in text.splitlines():
            if ERROR_LINE.search(line):
                return re.sub(r'\d+', 'N', line.strip())[:200]
        return ''
    return ''


def streams(solve):
    """{key: stream} with the attempts of each in record order."""
    out, by_run = {}, {}
    runs = {r.get('run_id'): r for r in registry.rows(solve.registry)}
    for record in ledger.read(solve):
        kind = record.get('kind')
        if kind == 'run':
            _verify_record(out, record, runs, by_run)
        elif kind in ('compare', 'quality'):
            # A comparison is keyed by its reference; candidates change.
            subject = str(record.get('subject', '')).split(' vs ')[0]
            _stream(out, f'{kind}:{subject}', kind, subject)[
                'attempts'].append(_attempt(
                    record.get('id', '?'), bool(record.get('passed')),
                    record.get('at', ''), record.get('failures') or [],
                    str(record.get('subject', ''))))
    for row in runs.values():
        if row.get('status') in ('finished', 'failed'):
            exp = row.get('exp_id', '?')
            _stream(out, f'run:{exp}', 'run', exp, exp)['attempts'].append(
                _attempt(row.get('run_id', '?'), row['status'] == 'finished',
                         row.get('recorded_utc', ''),
                         [row['notes']] if row.get('notes') else [],
                         row.get('change', '')))
    for row in registry.rows(solve.builds_registry):
        if row.get('status') in ('finished', 'failed'):
            failed = row['status'] == 'failed'
            sig = build_signature(solve.root, row.get('log', '')) \
                if failed and row.get('log') else ''
            step = row.get('step', '?')
            _stream(out, f'build:{step}', 'build', step)['attempts'].append(
                _attempt(row.get('build_id', '?'), not failed,
                         row.get('recorded_utc', ''),
                         [sig or f"log {row.get('log', '?')}"] if failed
                         else [], sig=sig))
    return out


# --- resolutions ---------------------------------------------------------

def path(solve):
    return solve.run_root / DRIFT


def resolutions(solve):
    target = path(solve)
    if not target.is_file():
        return []
    out = []
    for line in target.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def slug(loop_id):
    return re.sub(r'[^A-Za-z0-9._-]+', '_', loop_id).strip('_')[:120]


def acknowledged(solve):
    value = _drift(solve, 'acknowledged', default=[]) or []
    return set(value) if isinstance(value, list) else {str(value)}


def holds(solve):
    """NEEDS-HUMAN verdicts the human has not acknowledged: the stream stays
    blocked. Returns loop-shaped dicts."""
    done = acknowledged(solve)
    return [{'id': r.get('loop'), 'key': r.get('key'), 'held': True,
             'stream': str(r.get('key', '')).split(':')[0],
             'exp': r.get('exp'), 'review': r.get('review', '')}
            for r in resolutions(solve)
            if r.get('verdict') == 'NEEDS-HUMAN' and r.get('loop') not in done]


# --- loops ---------------------------------------------------------------

def _position(attempts, record_id):
    for i, attempt in enumerate(attempts):
        if record_id in attempt['ids']:
            return i
    return -1


def _trailing(stream, done):
    """(failures in a row since the last review or pass that share the last
    failure's signature, reviews since the last pass)."""
    attempts = stream['attempts']
    reviewed = [_position(attempts, r.get('covers')) for r in done
                if r.get('key') == stream['key']]
    last_ok = max((i for i, a in enumerate(attempts) if a['ok']), default=-1)
    trailing = []
    for attempt in attempts[max(reviewed, default=-1) + 1:]:
        trailing = [] if attempt['ok'] else trailing + [attempt]
    if trailing and trailing[-1]['sig'] is not None:
        same = []
        for attempt in reversed(trailing):
            if attempt['sig'] != trailing[-1]['sig']:
                break
            same.insert(0, attempt)
        trailing = same
    return trailing, sum(1 for i in reviewed if i > last_ok)


def loops(solve):
    """Open loops, oldest first. A stream held by a NEEDS-HUMAN verdict
    opens no new loop: it is blocked already (holds)."""
    n = max_repeats(solve)
    done = resolutions(solve)
    covered = {r.get('covers') for r in done}
    held = {h['key'] for h in holds(solve)}
    out = []
    for stream in streams(solve).values():
        if stream['key'] in held:
            continue
        trailing, reviews = _trailing(stream, done)
        if len(trailing) >= n:
            out.append(_loop(stream, trailing, reviews))
    runs = {r.get('run_id'): r for r in registry.rows(solve.registry)}
    for subject, failed_id, passed_id in ledger.shopping(ledger.read(solve)):
        key = f'loosened:{subject}'
        if passed_id in covered or key in held:
            continue
        stream = {'key': key, 'stream': 'loosened', 'subject': subject,
                  'exp': (runs.get(subject) or {}).get('exp_id')}
        attempts = [
            _attempt(failed_id, False, '', ['failed a canonical check'],
                     f'run {subject}'),
            _attempt(passed_id, False, '', ['then passed only with '
                                            'overrides'], f'run {subject}')]
        out.append(_loop(stream, attempts, sum(
            1 for r in done if r.get('key') == key)))
    return sorted(out, key=lambda l: l['attempts'][-1]['at'])


def _loop(stream, attempts, reviews):
    last = attempts[-1]['id']
    return {'id': f"{stream['key']}@{last}", 'key': stream['key'],
            'stream': stream['stream'], 'subject': stream['subject'],
            'exp': stream['exp'], 'covers': last, 'level': reviews + 1,
            'attempts': attempts, 'held': False}


def allowed_verdicts(level):
    if level >= 3:
        return ('NEEDS-HUMAN',)
    if level == 2:
        return ('CHANGE-APPROACH', 'NEEDS-HUMAN')
    return VERDICTS


def describe(loop):
    if loop.get('held'):
        return (f"{loop['id']}: reviewed NEEDS-HUMAN ({loop['review']}); "
                'blocked until the human adds this loop id to solve.json '
                'drift.acknowledged')
    ids = ', '.join(a['id'] for a in loop['attempts'])
    count = '' if loop['stream'] == 'loosened' else \
        f"{len(loop['attempts'])} "
    return (f"{loop['id']}: {count}{WHAT[loop['stream']]} in a row for "
            f"{loop['subject']} ({ids}); review {loop['level']} of this "
            'stream since its last pass')


def find(solve, loop_id):
    open_loops = loops(solve)
    for loop in open_loops:
        if loop['id'] == loop_id:
            return loop
    known = ', '.join(l['id'] for l in open_loops) or 'none'
    raise HarnessError(f'no open loop {loop_id!r} (open: {known})')


def _blocks(loop, action, exp):
    """A loop stops every build (the fix it is looping on is a rebuild) and
    the runs of its own experiment; other experiments continue."""
    if action == 'build':
        return True
    if loop['stream'] in ('build', 'compare', 'quality'):
        return False
    return loop.get('exp') is None or loop['exp'] == exp


def review_command(solve):
    command = _drift(solve, 'review-command', default=[]) or []
    if isinstance(command, list) and command:
        return [str(a) for a in command]
    if not _transcript(solve) and shutil.which(OPENCODE_COMMAND[0]):
        return list(OPENCODE_COMMAND)
    return []


def how_to_clear(solve, loop):
    """The lines that say how this loop is reviewed, most enforced first."""
    quoted = f"'{loop['id']}'"
    if loop.get('held'):
        return [f'the human reads {loop["review"]} and adds "{loop["id"]}" '
                'to solve.json drift.acknowledged; it is under Needs human '
                'in STATE.md']
    lines = []
    if review_command(solve):
        lines.append(f'tools/bin/harness drift review {quoted}  (runs the '
                     'reviewer in a separate process and files its answer)')
    if _transcript(solve):
        lines += [f'tools/bin/harness drift show {quoted}  (writes the brief, '
                  'prints the prompt)',
                  f'call the {AGENT} subagent with exactly that prompt and '
                  'nothing else',
                  f'tools/bin/harness drift resolve {quoted}  (files the '
                  "subagent's answer from the transcript)"]
    if not lines:
        lines.append('no reviewer is available: the human sets solve.json '
                     'drift.review-command, or drift.manual-review to accept '
                     f'`harness drift resolve {quoted} --review FILE`')
    return lines


def guard(solve, action, exp=None):
    """Raises HarnessError when an open loop or a held stream covers
    `action` ('build' or 'run' of experiment `exp`)."""
    blocking = [l for l in loops(solve) + holds(solve)
                if _blocks(l, action, exp)]
    if not blocking:
        return
    first = blocking[0]
    raise HarnessError(
        f'icon {action} refused by the loop check (harness drift), not by '
        'the unattended allowance or the lock.\n- '
        + '\n- '.join(describe(l) for l in blocking)
        + '\nRepeating the same course of action will not help; a review '
          'from a fresh context comes first:\n  '
        + '\n  '.join(how_to_clear(solve, first))
        + ('' if first.get('held') else '\nAllowed verdicts: '
           + ', '.join(allowed_verdicts(first['level'])) + '.')
        + '\nWork that this does not block continues meanwhile.')


def warnings(solve):
    """Lines for open loops, held streams and streams one failure short."""
    n = max_repeats(solve)
    lines = [f'[agenticon] drift: OPEN LOOP {describe(l)}'
             for l in loops(solve)]
    lines += [f'[agenticon] drift: HELD {describe(h)}' for h in holds(solve)]
    done = resolutions(solve)
    held = {h['key'] for h in holds(solve)}
    for stream in streams(solve).values():
        trailing, _ = _trailing(stream, done)
        if len(trailing) == n - 1 and stream['key'] not in held:
            lines.append(
                f"[agenticon] drift: {stream['key']} has failed "
                f'{len(trailing)} time(s) in a row; one more and builds'
                + (f" and runs of {stream['exp']}" if stream['exp'] else '')
                + ' stop until a fresh-context review. Before the next '
                  'attempt, say what it changes that the last ones did not.')
    return lines


def summary(solve):
    """One line for the session context."""
    blocking = loops(solve) + holds(solve)
    line = (f'drift: {len(blocking)} open loop(s), '
            f'{len(resolutions(solve))} reviewed')
    if blocking:
        line += ('; BLOCKING builds and their runs: '
                 + '; '.join(describe(l) for l in blocking[:3]))
    return line


# --- brief ---------------------------------------------------------------

def brief_path(solve, loop_id):
    return solve.run_root / REVIEWS / f'{slug(loop_id)}.brief.md'


def _rel(solve, target):
    try:
        return Path(target).relative_to(solve.root).as_posix()
    except ValueError:
        return str(target)


def prompt(solve, loop):
    """The whole prompt the reviewer gets: the loop and where its brief is.
    Fixed, so nothing of the stuck agent's theory travels with it."""
    return (f"Dead-end review of loop {loop['id']}. Read "
            f"{_rel(solve, brief_path(solve, loop['id']))} and follow it "
            'exactly; it is your whole assignment.')


def brief(solve, loop):
    """What the fresh-context reviewer reads: the records of the loop, and
    nothing of the conversation that walked into it."""
    lines = [f'# Dead-end review: {loop["id"]}', '',
             f'Task goal (solve.json): {solve.goal or "(not set)"}', '',
             '## The loop', describe(loop), '']
    for a in loop['attempts']:
        lines.append(f"- {a['id']} {a['at']} {a['note']}".rstrip())
        lines += [f'    {f}' for f in a['failures']]
    earlier = [r for r in resolutions(solve) if r.get('key') == loop['key']]
    if earlier:
        lines += ['', '## Earlier reviews of this stream']
        lines += [f"- {r.get('loop')}: {r.get('verdict')} ({r.get('review')})"
                  for r in earlier]
    decisions = labrecord.entries_with_tags(
        solve.root, ('decision', 'deviation', 'dead-end'), DECISIONS_SHOWN)
    tail = ['', '## Read for yourself',
            '- solve.json, lab_record/plan.md, lab_record/STATE.md, the '
            'tail of lab_record/log.md',
            '- each attempt above: lab_record/runs/<id>/ (run.log, '
            'summary.json, source.diff), lab_record/builds/<id>/, '
            'lab_record/verify/ledger.jsonl',
            '- git log and git diff in the ICON checkout (solve.json '
            'icon.source-dir)', '',
            '## Answer in exactly this format, nothing before it',
            f'Loop: {loop["id"]}']
    tail += [f'{h}\n<...>' for h in HEADINGS]
    tail.append('Verdict: ' + ' | '.join(allowed_verdicts(loop['level'])))
    head = '\n'.join(lines)
    tail = '\n'.join(tail) + '\n'
    if decisions:
        room = BRIEF_MAX_CHARS - len(head) - len(tail) - 200
        text = decisions.strip()
        if len(text) > room:
            text = '(older entries cut)\n...' + text[-max(room, 0):]
        head += ('\n\n## Recent decisions, deviations and dead ends '
                 '(lab_record/log.md)\n' + text)
    return head[:BRIEF_MAX_CHARS - len(tail)] + '\n' + tail


def write_brief(solve, loop):
    target = brief_path(solve, loop['id'])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(brief(solve, loop))
    return target


# --- the review's form ---------------------------------------------------

def trim_review(text):
    """The review proper: from its `Loop:` line to its verdict line."""
    start = re.search(r'^[ \t>*]*Loop:', text, re.M)
    text = text[start.start():] if start else text
    ends = list(re.finditer(r'^[ \t>*]*Verdict.*$', text, re.M))
    return (text[:ends[-1].end()] if ends else text).strip() + '\n'


def parse_verdict(text):
    found = re.findall(r'^[ \t>*]*Verdict:?\**\s*:?\s*\**([A-Z-]+)', text,
                       re.M)
    return found[-1] if found else ''


def _section(text, heading):
    _, _, rest = text.partition(heading)
    rest = re.split(r'^[ \t>*]*Verdict', rest.split('\n## ')[0], flags=re.M)[0]
    return '\n'.join(l for l in rest.splitlines()
                     if l.strip() and l.strip() != '<...>').strip()


def check_review(text, loop):
    """Problems with a review's form; empty when it can be filed."""
    problems = []
    if loop['id'] not in text:
        problems.append(f"does not name the loop {loop['id']}")
    for heading in HEADINGS:
        if heading not in text:
            problems.append(f'missing heading {heading!r}')
        elif not _section(text, heading):
            problems.append(f'empty section {heading!r}')
    ids = {i for a in loop['attempts'] for i in a['ids']}
    if '## What was tried' in text and not any(
            i in _section(text, '## What was tried') for i in ids):
        problems.append('"What was tried" cites none of the attempts ('
                        + ', '.join(sorted(ids)) + ')')
    verdict = parse_verdict(text)
    allowed = allowed_verdicts(loop['level'])
    if not verdict:
        problems.append('no "Verdict:" line')
    elif verdict not in allowed:
        problems.append(f'verdict {verdict} not allowed for review '
                        f"{loop['level']} of this stream since its last pass "
                        f"(allowed: {', '.join(allowed)})")
    return problems


# --- filing --------------------------------------------------------------

def resolve(solve, loop_id, review_text, fresh_context):
    """Files a review: the copy under lab_record/verify/drift/, the drift
    record, the [dead-end] log entry, a needs-human item if asked for.
    Callers establish where the text came from (`fresh_context`)."""
    loop = find(solve, loop_id)
    review_text = trim_review(review_text)
    problems = check_review(review_text, loop)
    if problems:
        raise HarnessError('review not filed: ' + '; '.join(problems))
    verdict = parse_verdict(review_text)
    target = solve.run_root / REVIEWS / f'{slug(loop_id)}.md'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(review_text)
    review_rel = _rel(solve, target)
    record = {'event': 'resolved', 'loop': loop_id, 'key': loop['key'],
              'exp': loop['exp'], 'covers': loop['covers'],
              'level': loop['level'],
              'attempts': [a['id'] for a in loop['attempts']],
              'verdict': verdict, 'review': review_rel,
              'fresh_context': fresh_context, 'at': util.utc_now()}
    with open(path(solve), 'a') as f:
        f.write(json.dumps(record, sort_keys=True) + '\n')
    labrecord.append_log(
        solve.root, 'dead-end', f'{loop_id}: {verdict}',
        f'{describe(loop)}\n'
        f'Fresh-context review ({fresh_context}): {review_rel}\n'
        f"Recommendation: {_section(review_text, '## Recommendation')}")
    if verdict == 'NEEDS-HUMAN':
        labrecord.add_needs_human(
            solve.root,
            f'add "{loop_id}" to solve.json drift.acknowledged',
            f'the fresh-context review {review_rel} needs a human decision; '
            'builds and the runs of this stream stay refused until then')
    return record


def _transcript(solve):
    """The Claude Code transcript of the current session, or None."""
    name = session.current(solve.root).get('transcript')
    return Path(name) if name and Path(name).is_file() else None


def subagent_answers(transcript):
    """[(prompt, answer)] of every dead-end-review subagent call in a Claude
    Code transcript whose result is in, in order."""
    calls, out = {}, []
    try:
        lines = Path(transcript).read_text(errors='replace').splitlines()
    except OSError:
        return out
    for line in lines:
        if 'tool_use' not in line and 'tool_result' not in line:
            continue
        try:
            content = (json.loads(line).get('message') or {}).get('content')
        except (json.JSONDecodeError, AttributeError):
            continue
        for item in content if isinstance(content, list) else []:
            if not isinstance(item, dict):
                continue
            given = item.get('input') or {}
            if item.get('type') == 'tool_use' and \
                    given.get('subagent_type') == AGENT:
                calls[item.get('id')] = str(given.get('prompt', ''))
            elif item.get('type') == 'tool_result' and \
                    item.get('tool_use_id') in calls and \
                    not item.get('is_error'):
                body = item.get('content')
                if isinstance(body, list):
                    body = '\n'.join(str(b.get('text', '')) for b in body
                                     if isinstance(b, dict))
                out.append((calls[item['tool_use_id']], str(body or '')))
    return out


def _squash(text):
    return ' '.join(text.split())


def resolve_from_transcript(solve, loop_id, transcript=None):
    """Files what the dead-end-review subagent answered for this loop. The
    subagent must have been given exactly `prompt(...)`."""
    loop = find(solve, loop_id)
    transcript = transcript or _transcript(solve)
    if transcript is None:
        raise HarnessError(
            'no Claude Code transcript for this session, so a subagent '
            'review cannot be shown to be one:\n  '
            + '\n  '.join(how_to_clear(solve, loop)))
    wanted = _squash(prompt(solve, loop))
    answers = [a for p, a in subagent_answers(transcript)
               if _squash(p) == wanted]
    if not answers:
        raise HarnessError(
            f'the transcript holds no finished {AGENT} subagent call for '
            f'this loop. Call it with exactly this prompt and nothing else '
            f'(`harness drift show` writes the brief it points to):\n'
            f'  {prompt(solve, loop)}')
    return resolve(solve, loop_id, answers[-1], 'subagent (transcript)')


def resolve_from_file(solve, loop_id, review_path):
    """A hand-written review: only when the human allows it."""
    if _drift(solve, 'manual-review') is not True:
        loop = find(solve, loop_id)
        raise HarnessError(
            'a review from a file is not accepted: nothing shows it comes '
            'from a fresh context (the human can allow it with solve.json '
            'drift.manual-review). Instead:\n  '
            + '\n  '.join(how_to_clear(solve, loop)))
    return resolve(solve, loop_id, Path(review_path).read_text(),
                   'file (drift.manual-review)')


def review(solve, loop_id):
    """Runs the review command on the brief in a separate process and files
    its output."""
    loop = find(solve, loop_id)
    command = review_command(solve)
    if not command:
        raise HarnessError('no review command (solve.json '
                           'drift.review-command):\n  '
                           + '\n  '.join(how_to_clear(solve, loop)))
    target = write_brief(solve, loop)
    argv = [a.replace('{prompt}', prompt(solve, loop)).replace(
        '{brief}', str(target)) for a in command]
    try:
        timeout = float(_drift(solve, 'review-timeout-s')
                        or DEFAULT_REVIEW_TIMEOUT_S)
    except (TypeError, ValueError):
        timeout = DEFAULT_REVIEW_TIMEOUT_S
    try:
        done = subprocess.run(argv, cwd=solve.root, capture_output=True,
                              text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise HarnessError(f'review command failed: {e}')
    if done.returncode != 0:
        raise HarnessError(f'review command exited {done.returncode}: '
                           f'{done.stderr.strip()[-500:]}')
    return resolve(solve, loop_id, done.stdout, 'command')


def auto_review(solve):
    """Runs the review command for every open loop, when there is one. Called
    by `icon verify` so the block arrives with its review. Returns lines."""
    if not review_command(solve):
        return []
    lines = []
    for loop in loops(solve):
        lines.append(f"[agenticon] drift: loop {loop['id']} opened; running "
                     'the fresh-context review')
        try:
            record = review(solve, loop['id'])
            lines.append(f"[agenticon] drift: {record['verdict']}; read "
                         f"{record['review']} before the next step")
        except HarnessError as e:
            lines.append(f'[agenticon] drift: review not filed: {e}')
    return lines
