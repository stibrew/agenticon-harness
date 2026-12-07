"""Small shared helpers."""
import datetime
import json
import os
import re
from pathlib import Path


def utc_now():
    """UTC timestamp, ISO-8601 with seconds and a Z suffix."""
    return datetime.datetime.now(datetime.timezone.utc).strftime(
        '%Y-%m-%dT%H:%M:%SZ')


def stamp():
    """Compact UTC timestamp for ids, e.g. 20261008T120000Z."""
    return datetime.datetime.now(datetime.timezone.utc).strftime(
        '%Y%m%dT%H%M%SZ')


def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    with open(tmp, 'w') as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write('\n')
    tmp.replace(path)


def tail(path, n):
    """Last n lines of a text file, '' if it does not exist."""
    try:
        lines = Path(path).read_text(errors='replace').splitlines()
    except FileNotFoundError:
        return ''
    return '\n'.join(lines[-n:])


def pid_alive(pid):
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def harness_version(root):
    """The harness version: `version` in pixi.toml's [workspace] table, or ''
    when the file or the key is missing."""
    try:
        text = (Path(root) / 'pixi.toml').read_text()
    except OSError:
        return ''
    section = re.search(r'^\[workspace\]\s*$(.*?)(?=^\[|\Z)', text, re.M | re.S)
    found = section and re.search(r'^version\s*=\s*"([^"]*)"', section.group(1),
                                  re.M)
    return found.group(1) if found else ''
