"""session_stats.csv: one row per agent session."""
import json
import os
import subprocess
from pathlib import Path

from harness import gitutil, registry

STATS = 'session_stats.csv'
# The canonical header. The leading comment notes that columns from
# human-interventions on were added after the first sessions; registry.header
# skips '#' lines, so both old and new files parse.
HEADER = ('# optional from the 5th column\n'
          'session_id,started,ended,runtime,tokens-in,tokens-out,'
          'checkpoint-path,diff-to-previous-state,comments,'
          'new-outcome,path-to-skills-gained,human-interventions\n')
# The SessionEnd hook has a fixed timeout; a huge transcript must not blow it.
# Tokens sit in the assistant messages near the end, so reading the tail is
# enough. Override with HARNESS_TRANSCRIPT_TAIL_BYTES.
DEFAULT_TRANSCRIPT_TAIL_BYTES = 32 * 1024 * 1024
TRANSCRIPT_TAIL_ENV = 'HARNESS_TRANSCRIPT_TAIL_BYTES'


def _tail_bytes():
    try:
        return int(os.environ.get(TRANSCRIPT_TAIL_ENV,
                                  DEFAULT_TRANSCRIPT_TAIL_BYTES))
    except ValueError:
        return DEFAULT_TRANSCRIPT_TAIL_BYTES


def _read_transcript_tail(path):
    """Text of the transcript, capped to the trailing N bytes at a line edge.

    A partial first line after the cap is dropped so every line parses.
    """
    cap = _tail_bytes()
    try:
        with open(path, 'rb') as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            if size > cap:
                f.seek(size - cap)
                data = f.read()
                newline = data.find(b'\n')
                if newline >= 0:
                    data = data[newline + 1:]
            else:
                f.seek(0)
                data = f.read()
    except (FileNotFoundError, TypeError, OSError):
        return ''
    return data.decode(errors='replace')


def transcript_usage(path):
    """Token totals, human message count and model from a Claude Code
    transcript (JSONL). Missing or unreadable transcript -> zeros.

    Reads at most the trailing HARNESS_TRANSCRIPT_TAIL_BYTES so the hook
    stays inside its timeout on a very long session.
    """
    usage = {'tokens_in': 0, 'tokens_out': 0, 'human_messages': 0,
             'model': ''}
    text = _read_transcript_tail(path)
    if not text:
        return usage
    for line in text.splitlines():
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        message = entry.get('message') or {}
        if entry.get('type') == 'assistant':
            u = message.get('usage') or {}
            usage['tokens_in'] += (u.get('input_tokens', 0)
                                   + u.get('cache_creation_input_tokens', 0)
                                   + u.get('cache_read_input_tokens', 0))
            usage['tokens_out'] += u.get('output_tokens', 0)
            usage['model'] = message.get('model') or usage['model']
        elif entry.get('type') == 'user' and not entry.get('isMeta'):
            if _is_human_text(message.get('content')):
                usage['human_messages'] += 1
    return usage


def _is_human_text(content):
    if isinstance(content, str):
        return not content.startswith('<')
    if isinstance(content, list):
        return any(block.get('type') == 'text' for block in content
                   if isinstance(block, dict))
    return False


def runtime_label(model=''):
    try:
        version = subprocess.run(['claude', '--version'], capture_output=True,
                                 text=True, timeout=10).stdout.split()[0]
    except (OSError, IndexError, subprocess.TimeoutExpired):
        version = 'unknown'
    label = f'claude-code/{version}'
    return f'{label}+{model}' if model else label


def previous_checkpoint(root):
    found = registry.rows(Path(root) / STATS)
    return found[-1].get('checkpoint-path', '') if found else ''


def state_diff(root, previous):
    """'+added/-deleted' lines of STATE.md since the previous checkpoint."""
    if not previous:
        return ''
    out = gitutil.git(root, 'diff', '--numstat', previous, '--',
                      'lab_record/STATE.md', check=False).strip()
    if not out:
        return '+0/-0'
    added, deleted = out.split('\t')[:2]
    return f'+{added}/-{deleted}'


def append_row(root, row):
    registry.append(Path(root) / STATS, row)
