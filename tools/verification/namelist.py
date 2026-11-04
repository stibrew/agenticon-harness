"""Configuration parity: the namelists a run actually used, against a reference.

A port can pass every field comparison while running different physics, if
the experiment it runs is configured differently: a mixing scheme switched
off, a smaller time step, a parameterisation's coefficient changed. The
namelists ICON reads (NAMELIST_oce, NAMELIST_atm, icon_master.namelist, ...)
are the contract both implementations must honour, so `icon run` copies them
into the run record and `icon verify` diffs them against the reference.

Values are compared after normalisation (case of logicals, quoting, spacing,
float spelling) and after replacing each run's own experiment and build
directories by placeholders, so two runs in different directories still
match. Only keys that solve.json `verify.namelist-allow` names (fnmatch
patterns over "<file>:<group>.<key>", e.g. "NAMELIST_oce:parallel_nml.*")
may differ; anything else that differs, appears or disappears fails.
"""
import fnmatch
import re
import shutil
from pathlib import Path

PATTERNS = ('NAMELIST_*', 'icon_master.namelist')
CAPTURE_DIR = 'namelists'
_GROUP_START = re.compile(r'^\s*&(\w+)', re.M)
_ASSIGN = re.compile(r'([A-Za-z_]\w*(?:\([^)]*\))?(?:%\w+)*)\s*=')
_TRUE = {'.true.', 't', '.t.', 'true'}
_FALSE = {'.false.', 'f', '.f.', 'false'}


def _strip_comments(text):
    """Removes '!' comments outside quotes."""
    out = []
    for line in text.splitlines():
        quote = None
        cut = len(line)
        for i, ch in enumerate(line):
            if quote:
                if ch == quote:
                    quote = None
            elif ch in '\'"':
                quote = ch
            elif ch == '!':
                cut = i
                break
        out.append(line[:cut])
    return '\n'.join(out)


def _normalise(value):
    value = value.strip().rstrip(',').strip()
    parts = [p.strip() for p in _split_values(value)]
    norm = []
    for part in parts:
        low = part.lower()
        if low in _TRUE:
            norm.append('.true.')
        elif low in _FALSE:
            norm.append('.false.')
        elif len(part) >= 2 and part[0] == part[-1] and part[0] in '\'"':
            norm.append("'" + part[1:-1].strip() + "'")
        else:
            try:
                number = float(low.replace('d', 'e'))
                norm.append(repr(number))
            except ValueError:
                norm.append(low)
    return ','.join(norm)


def _split_values(value):
    """Splits on commas and whitespace outside quotes."""
    parts, buf, quote = [], '', None
    for ch in value:
        if quote:
            buf += ch
            if ch == quote:
                quote = None
        elif ch in '\'"':
            quote = ch
            buf += ch
        elif ch == ',' or ch.isspace():
            if buf:
                parts.append(buf)
            buf = ''
        else:
            buf += ch
    if buf:
        parts.append(buf)
    return parts


def parse(text):
    """{'group.key': normalised value} for a namelist file.

    Repeated groups (output_nml appears once per output stream) are numbered
    group#1, group#2, ... in file order so that they stay distinct.
    """
    text = _strip_comments(text)
    result = {}
    counts = {}
    starts = list(_GROUP_START.finditer(text))
    for i, match in enumerate(starts):
        name = match.group(1).lower()
        end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
        body = text[match.end():end]
        slash = _end_of_group(body)
        body = body[:slash]
        counts[name] = counts.get(name, 0) + 1
        label = name if counts[name] == 1 else f'{name}#{counts[name]}'
        if counts[name] == 2:  # rename the first occurrence for symmetry
            for key in [k for k in result if k.startswith(name + '.')]:
                result[f'{name}#1.' + key[len(name) + 1:]] = result.pop(key)
        assigns = list(_ASSIGN.finditer(body))
        for j, a in enumerate(assigns):
            vend = assigns[j + 1].start() if j + 1 < len(assigns) else len(body)
            key = re.sub(r'\s+', '', a.group(1)).lower()
            result[f'{label}.{key}'] = _normalise(body[a.end():vend])
    return result


def _end_of_group(body):
    """Index of the '/' that closes a group, outside quotes."""
    quote = None
    for i, ch in enumerate(body):
        if quote:
            if ch == quote:
                quote = None
        elif ch in '\'"':
            quote = ch
        elif ch == '/':
            return i
    return len(body)


def find(exp_root):
    """{file name: newest path} of the namelists under an experiment."""
    found = {}
    root = Path(exp_root)
    if not root.is_dir():
        return found
    for pattern in PATTERNS:
        for path in root.rglob(pattern):
            if not path.is_file() or CAPTURE_DIR in path.parts[-2:-1]:
                continue
            old = found.get(path.name)
            if old is None or path.stat().st_mtime > old.stat().st_mtime:
                found[path.name] = path
    return found


def capture(exp_root, dest):
    """Copies the experiment's namelists into dest; returns the names."""
    found = find(exp_root)
    if not found:
        return []
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    for name, path in found.items():
        shutil.copyfile(path, dest / name)
    return sorted(found)


def load(directory, replace=()):
    """{'<file>:<group>.<key>': value} for every namelist in a directory.

    replace is a sequence of (text, placeholder): run-specific directories
    are substituted before parsing so they do not count as differences.
    """
    out = {}
    directory = Path(directory)
    if not directory.is_dir():
        return out
    for path in sorted(directory.iterdir()):
        if not path.is_file():
            continue
        text = path.read_text(errors='replace')
        for old, new in replace:
            if old:
                text = text.replace(str(old), new)
        for key, value in parse(text).items():
            out[f'{path.name}:{key}'] = value
    return out


def diff(ref, run, allow=()):
    """(differences, allowed) as lists of (key, ref value, run value).

    A key missing on one side counts as a difference with value None.
    """
    differences, allowed = [], []
    for key in sorted(set(ref) | set(run)):
        a, b = ref.get(key), run.get(key)
        if a == b:
            continue
        entry = (key, a, b)
        if any(fnmatch.fnmatchcase(key, pattern) for pattern in allow):
            allowed.append(entry)
        else:
            differences.append(entry)
    return differences, allowed
