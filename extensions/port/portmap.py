"""The port map: every Fortran procedure in scope, and where its port lives.

Output comparison proves that the experiments that were run agree. It says
nothing about code paths those experiments never exercise, and a port can
agree on them while leaving whole routines as stubs, or by calling the
Fortran original through bind(C). The port map closes that: it inventories
every SUBROUTINE and FUNCTION in the Fortran directories in scope and
requires an entry for each:

  {"fortran-dirs": ["src/ocean"],            relative to icon.source-dir
   "cxx-dirs": ["/path/to/port/src"],
   "entries": {
     "mo_ocean_ab_timestepping::solve_free_surface_eq_ab":
        {"status": "ported", "cxx": "solve_free_surface_eq_ab",
         "test": "test_free_surface"},
     "mo_ocean_testbed::...": {"status": "excluded",
                               "reason": "testbed only"}}}

A ported entry fails when its C++ function is not defined in cxx-dirs, when
its body is a stub (empty, a not-implemented throw, an abort, a TODO), or
when the candidate executable still defines the Fortran procedure (the port
links the original). An excluded entry fails unless solve.json
`port.excluded-approved` (human-owned) lists it: what is out of the port is
the human's call, not the agent's.
"""
import re
import subprocess
from pathlib import Path

FORTRAN_SUFFIXES = ('.f90', '.F90', '.f', '.F', '.incf')
CXX_SUFFIXES = ('.cpp', '.cc', '.cxx', '.hpp', '.h', '.hh', '.cu')
_MODULE = re.compile(r'^\s*module\s+(?!procedure\b)(\w+)\s*$', re.I)
_PROC = re.compile(
    r'^\s*(?:(?:pure|elemental|recursive|impure|module|non_recursive)\s+|'
    r'(?:real|integer|logical|complex|character|double\s+precision|type|'
    r'class)\s*(?:\([^)]*\))?\s*(?:,\s*\w+(?:\([^)]*\))?\s*)*)*'
    r'(subroutine|function)\s+(\w+)', re.I)
_END = re.compile(r'^\s*end\b', re.I)
_IFACE_START = re.compile(r'^\s*(?:abstract\s+)?interface\b', re.I)
_IFACE_END = re.compile(r'^\s*end\s*interface\b', re.I)
STUB_MARKERS = re.compile(
    r'not\s+(?:yet\s+)?implemented|\bTODO\b|\bFIXME\b|\bXXX\b|'
    r'\babort\s*\(\s*\)|assert\s*\(\s*(?:false|0)\s*\)|'
    r'__builtin_unreachable|std::terminate', re.I)


_BIND = re.compile(r'\bbind\s*\(\s*c\s*(?:,\s*name\s*=\s*([\'"])(.*?)\1)?'
                   r'\s*\)', re.I)


def _statement(lines, start):
    """The Fortran statement starting at lines[start], continuation lines
    (trailing &) joined, comments dropped."""
    parts = []
    for line in lines[start:start + 40]:
        code = line.split('!', 1)[0].rstrip()
        cont = code.endswith('&')
        parts.append(code.rstrip('&').lstrip().lstrip('&'))
        if not cont:
            break
    return ' '.join(parts)


def _scan(dirs):
    """(key, 'file:line', binding label or None) of every procedure.

    Procedures declared inside INTERFACE blocks are declarations, not code,
    and are skipped. Keys are lower case (Fortran is case-insensitive). The
    binding label is what the linker sees for a BIND(C) procedure: the
    name= string as written, or the lower-cased procedure name.
    """
    for directory in dirs:
        for path in sorted(Path(directory).rglob('*')):
            if path.suffix not in FORTRAN_SUFFIXES or not path.is_file():
                continue
            module = path.stem.lower()
            depth = 0
            lines = path.read_text(errors='replace').splitlines()
            for index, line in enumerate(lines):
                code = line.split('!', 1)[0]
                if _IFACE_END.match(code):
                    depth = max(depth - 1, 0)
                    continue
                if _IFACE_START.match(code):
                    depth += 1
                    continue
                if depth or _END.match(code):
                    continue
                match = _MODULE.match(code)
                if match:
                    module = match.group(1).lower()
                    continue
                match = _PROC.match(code)
                if match:
                    name = match.group(2).lower()
                    bind = _BIND.search(_statement(lines, index))
                    label = None
                    if bind:
                        label = (bind.group(2).strip() if bind.group(1)
                                 else name) or None
                    yield (f'{module}::{name}', f'{path}:{index + 1}',
                           label)


def inventory(dirs):
    """{'module::procedure': 'file:line'} of every procedure in dirs."""
    found = {}
    for key, where, _ in _scan(dirs):
        found.setdefault(key, where)
    return found


def bindings(dirs):
    """{'module::procedure': binding label} of every BIND(C) procedure."""
    found = {}
    for key, _, label in _scan(dirs):
        if label:
            found.setdefault(key, label)
    return found


def _strip_cxx_comments(text):
    text = re.sub(r'/\*.*?\*/', ' ', text, flags=re.S)
    return re.sub(r'//[^\n]*', ' ', text)


def _body_after(text, start):
    """The text between the '{' at or after start and its matching '}'."""
    open_at = text.find('{', start)
    if open_at < 0:
        return None
    depth = 0
    for i in range(open_at, len(text)):
        if text[i] == '{':
            depth += 1
        elif text[i] == '}':
            depth -= 1
            if depth == 0:
                return text[open_at + 1:i]
    return None


_SCOPE_KEYWORDS = re.compile(r'\b(?:namespace|class|struct|union|enum)\b|'
                             r'extern\s*"C"')


def _function_depth_map(text):
    """For each index of text: True when it lies inside a function body.

    Braces opened after namespace/class/struct/extern "C" are scopes; every
    other brace is code. A definition only counts at scope level: a call
    `if (f(x)) {` inside another function is not a definition of f.
    """
    inside = [False] * (len(text) + 1)
    stack = []
    last_stmt = 0
    for i, ch in enumerate(text):
        inside[i] = 'body' in stack
        if ch == '{':
            head = text[last_stmt:i]
            stack.append('scope' if _SCOPE_KEYWORDS.search(head) and
                         'body' not in stack else 'body')
            last_stmt = i + 1
        elif ch == '}':
            if stack:
                stack.pop()
            last_stmt = i + 1
        elif ch == ';':
            last_stmt = i + 1
    return inside


def find_definition(dirs, symbol):
    """(file, body, raw body, parameter names) of a C++ function definition
    named symbol, or None.

    symbol may be qualified (ns::name); the last component is searched. A
    definition is the name preceded by a return type (or a qualifier) and
    followed by a parameter list and a body, outside any function body.
    """
    name = symbol.split('::')[-1]
    pattern = re.compile(r'(?:[\w>&*]\s+|::|[&*])' + re.escape(name) +
                         r'\s*\(([^;{}]*)\)\s*(?:const\s*)?(?:noexcept\s*)?'
                         r'(?:->\s*[\w:<>,\s*&]+)?\s*\{')
    keywords = re.compile(r'\b(?:if|while|for|switch|return|else|do)\s*$')
    for directory in dirs:
        for path in sorted(Path(directory).rglob('*')):
            if path.suffix not in CXX_SUFFIXES or not path.is_file():
                continue
            raw = path.read_text(errors='replace')
            text = _strip_cxx_comments(raw)
            depth = _function_depth_map(text)
            for match in pattern.finditer(text):
                if depth[match.start()]:
                    continue
                if keywords.search(text[:match.start() + 1]):
                    continue
                body = _body_after(text, match.end() - 1) or ''
                raw_match = re.search(r'\b' + re.escape(name) + r'\s*\(',
                                      raw)
                raw_body = _body_after(raw, raw_match.end()) if raw_match \
                    else body
                params = [re.findall(r'\w+', p)[-1] for p in
                          match.group(1).split(',')
                          if re.findall(r'\w+', p) and p.strip() != 'void']
                return str(path), body, raw_body or '', params
    return None


def stub_reason(body, raw_body, params=()):
    """Why a function body is a stub, or ''."""
    code = re.sub(r'\s+', ' ', body).strip()
    if not code:
        return 'empty body'
    if STUB_MARKERS.search(raw_body or body):
        return 'stub marker: ' + STUB_MARKERS.search(raw_body or body).group(0)
    used = [p for p in params if re.search(
        r'\b' + re.escape(p) + r'\b(?!\s*;\s*$)', re.sub(
            r'\(void\)\s*\w+\s*;', ' ', code))]
    if params and not used:
        return 'ignores all of its parameters'
    if re.fullmatch(r'(?:\(void\)\s*\w+\s*;\s*)*return\s*[^;]*;', code):
        return 'body only returns'
    return ''


def fortran_symbols(executable):
    """Every symbol an executable defines or references, lower-cased.

    Undefined (U) symbols count too: a port that calls the Fortran original
    from a shared library only references it. Both the static and the
    dynamic symbol tables are read.
    """
    names = set()
    for args in (['nm'], ['nm', '-D']):
        try:
            out = subprocess.run(args + [str(executable)],
                                 capture_output=True, text=True)
        except OSError as e:
            raise RuntimeError(f'nm {executable}: {e}')
        if out.returncode != 0 and args == ['nm'] and \
                'no symbols' not in out.stderr:
            raise RuntimeError(f'nm {executable}: {out.stderr.strip()}')
        for line in out.stdout.splitlines():
            parts = line.split()
            if parts:
                names.add(parts[-1].lower().split('@')[0])
    return names


def _linked(key, symbols, label=None, cxx=''):
    """The symbol by which the executable still holds the Fortran
    procedure, or None. label is its BIND(C) binding label; it does not
    count when it is the port's own C++ symbol (an extern "C" port that
    provides that name on purpose)."""
    module, proc = key.split('::')
    # symbols are lower-cased by fortran_symbols, so are these.
    names = [f'__{module}_mod_{proc}', f'{module}_{proc}_',
             f'{module}_{proc}', f'{module}.{proc}_', f'{module}.{proc}']
    if label and label.lower() != cxx.split('::')[-1].lower():
        names.append(label.lower())
    return next((s for s in names if s in symbols), None)


def check(portmap, source_root, approved=(), executable=None):
    """{'passed', 'problems', 'warnings', 'counts'} for a port map dict."""
    source_root = Path(source_root)
    fortran_dirs = [source_root / d for d in portmap.get('fortran-dirs', [])]
    cxx_dirs = [Path(d) for d in portmap.get('cxx-dirs', [])]
    entries = {k.lower(): v for k, v in (portmap.get('entries') or {}).items()}
    problems, warnings = [], []
    if not fortran_dirs:
        problems.append('port map names no fortran-dirs: nothing in scope')
    if not cxx_dirs:
        problems.append('port map names no cxx-dirs')
    procs = inventory(fortran_dirs)
    labels = bindings(fortran_dirs)
    if fortran_dirs and not procs:
        problems.append('no Fortran procedure found under ' + ', '.join(
            str(d) for d in fortran_dirs))
    symbols = None
    if executable:
        try:
            symbols = fortran_symbols(executable)
        except RuntimeError as e:
            problems.append(str(e))
    else:
        warnings.append('no candidate executable: the link check (Fortran '
                        'originals in the port) did not run')
    counts = {'procedures': len(procs), 'ported': 0, 'excluded': 0,
              'unmapped': 0}
    approved = {a.lower() for a in approved}
    used_symbols = {}
    for key in sorted(procs):
        entry = entries.get(key)
        if not entry:
            counts['unmapped'] += 1
            problems.append(f'{key}: not in the port map ({procs[key]})')
            continue
        status = entry.get('status')
        if status == 'excluded':
            counts['excluded'] += 1
            if not entry.get('reason'):
                problems.append(f'{key}: excluded without a reason')
            if key not in approved:
                problems.append(f'{key}: excluded but not in solve.json '
                                'port.excluded-approved (the human decides '
                                'what is out of the port)')
            continue
        if status != 'ported':
            problems.append(f'{key}: status {status!r} (ported|excluded)')
            continue
        counts['ported'] += 1
        symbol = entry.get('cxx')
        if not symbol:
            problems.append(f'{key}: ported without a cxx symbol')
            continue
        if symbol in used_symbols:
            problems.append(f'{key}: {symbol} is already the port of '
                            f'{used_symbols[symbol]}; one C++ function per '
                            'Fortran procedure')
            continue
        used_symbols[symbol] = key
        found = find_definition(cxx_dirs, symbol)
        if not found:
            problems.append(f'{key}: {symbol} is not defined under cxx-dirs')
            continue
        why = stub_reason(found[1], found[2], found[3])
        if why == 'body only returns':
            warnings.append(f'{key}: {symbol} in {found[0]} only returns')
        elif why:
            problems.append(f'{key}: {symbol} in {found[0]} is a stub '
                            f'({why})')
        if not entry.get('test'):
            warnings.append(f'{key}: no test named')
        linked = symbols is not None and _linked(
            key, symbols, labels.get(key), symbol)
        if linked:
            problems.append(f'{key}: the executable still defines or '
                            f'references the Fortran procedure (symbol '
                            f'{linked}); the port must not link the original')
    for key in sorted(set(entries) - set(procs)):
        warnings.append(f'{key}: in the port map but not in the Fortran '
                        'sources (stale entry)')
    return {'passed': not problems, 'problems': problems,
            'warnings': warnings, 'counts': counts}


def skeleton(source_root, fortran_dirs):
    """A port map with every procedure unmapped (status 'todo'), to fill."""
    procs = inventory([Path(source_root) / d for d in fortran_dirs])
    return {'fortran-dirs': list(fortran_dirs), 'cxx-dirs': [],
            'entries': {k: {'status': 'todo', 'cxx': '', 'test': '',
                            'fortran': v} for k, v in sorted(procs.items())}}
