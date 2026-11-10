"""Which skills a piece of work needs, and whether the session loaded them.

A skill that exists but is never read does nothing. Descriptions in the
frontmatter let the runtime offer a skill; this module makes the harness
insist on it. Each route names a skill and what marks work as needing it: a
file suffix, a pattern in the code being written (or in the file being
edited), a shell command, or words in the prompt.

The PreToolUse hook denies an Edit/Write of matching code, or a matching
command, until the session transcript shows the skill was activated (the
Skill tool, a /<name> command, or a Read of its whole SKILL.md). The prompt hook
names the skills a prompt touches. solve.json `skills.gate` sets the mode:
"deny" (default), "remind" (never block) or "off".
"""
import json
import re
from pathlib import Path

from harness import util
from harness.config import state_dir

FORTRAN = ('.f90', '.F90', '.f', '.F', '.f03', '.F03', '.f08', '.F08',
           '.incf', '.inc')
CXX = ('.cpp', '.cc', '.cxx', '.c++', '.hpp', '.hh', '.hxx', '.h', '.ipp',
       '.tpp', '.cu', '.cuh')
GATE_MODES = ('deny', 'remind', 'off')


class Route:
    """A skill and the marks of work that needs it."""

    def __init__(self, skill, suffixes=(), code=None, command=None,
                 prompt=None, path=None):
        self.skill = skill
        self.suffixes = suffixes
        self.path = re.compile(path) if path else None
        self.code = re.compile(code, re.I | re.M) if code else None
        self.command = re.compile(command, re.I) if command else None
        self.prompt = re.compile(prompt, re.I) if prompt else None


ROUTES = (
    Route('fortran', suffixes=FORTRAN,
          prompt=r'\bfortran\b|\.f90\b|nvfortran|gfortran'),
    Route('modern-cpp', suffixes=CXX,
          prompt=r'\bc\+\+|\bcpp\b|\bcxx\b|nvc\+\+|\bg\+\+|cmake'),
    Route('openacc',
          code=r'^\s*!\$acc\b|#\s*pragma\s+acc\b|\bacc_\w+\s*\(',
          prompt=r'\bopenacc\b|\$acc\b|pragma acc'),
    Route('openmp',
          code=r'^\s*!\$omp\b|^\s*!ICON_OMP_|#\s*pragma\s+omp\b|'
               r'\bomp_\w+\s*\(',
          prompt=r'\bopenmp\b|\$omp\b|pragma omp|\bomp\b'),
    Route('kokkos', code=r'\bKokkos::|#\s*include\s*[<"]Kokkos',
          prompt=r'\bkokkos\b'),
    Route('mpi',
          code=r'\bMPI_[A-Z][A-Za-z_]*\s*\(|^\s*use\s+mpi(_f08)?\b|'
               r'#\s*include\s*[<"]mpi\.h|^\s*include\s+[\'"]mpif\.h',
          prompt=r'\bmpi\b|halo exchange|domain decomposition|'
                 r'communicator|\bnccl\b'),
    Route('node-performance',
          command=r'(^|[\s;&|/])(likwid-\w+|perf\s+(stat|record|report)|'
                  r'nsys|ncu|nvprof|valgrind\s+--tool=(cachegrind|callgrind)'
                  r'|vtune|advixe-cl|maqao)\b',
          prompt=r'performance|speed-?up|\bsdpd\b|roofline|bandwidth|'
                 r'profil|vectori[sz]|\bsimd\b|\bflops?\b|throughput|'
                 r'latency|optimi[sz]'),
    Route('cache-optimization',
          command=r'likwid-perfctr\b.*\s-g\s*(L2|L3|L2CACHE|L3CACHE|MEM|'
                  r'CACHES|TLB)|valgrind\s+--tool=cachegrind',
          prompt=r'\bcache\b|\bl[123]\b|tiling|loop blocking|cache blocking|'
                 r'data layout|\baos\b|\bsoa\b|\bnuma\b|prefetch|'
                 r'false sharing|first.touch|memory layout'),
    Route('ask-sid',
          prompt=r'ask.sid|which skill|what (next|now)|where (do|should) '
                 r'(i|we) start|which flow'),
    Route('tdd', path=r'(^|/)tests?/[^/]*\.\w+$|(^|/)test_[^/]*$|'
                      r'_test\.\w+$',
          prompt=r'\btdd\b|test-first|red.green|unit tests?\b|savepoint'),
    Route('code-maintainability', suffixes=CXX,
          prompt=r'maintainab|technical debt|refactor|code review|'
                 r'clean code|code quality|readab'),
    Route('spec-standards-review',
          prompt=r'\breview\b|\bdiff\b|since (commit|main|the last)|'
                 r'\bpr\b|pull request'),
    Route('codebase-design',
          prompt=r'\binterface\b|\bseams?\b|deep module|module design|'
                 r'architecture|\brefactor'),
    Route('improve-codebase-architecture',
          prompt=r'architecture review|improve .*architecture|deepening'),
    Route('implement',
          prompt=r'\bimplement|\bport (the|a|this)\b|\bticket'),
    Route('wayfinder',
          prompt=r'wayfind|roadmap|too big|multi-session|chart the|'
                 r'\bmilestones?\b'),
    Route('grilling', prompt=r'\bgrill'),
    Route('domain-modeling',
          prompt=r'glossary|\badrs?\b|terminology|domain model'),
    Route('hpc',
          prompt=r'\bhpc\b|scaling|strong scal|weak scal|parallel|'
                 r'\bnodes?\b|\bgpus?\b|core-?h|node-?h|supercomput|'
                 r'load balanc'),
)


def routes(root):
    """The routes whose skill exists under root/skills."""
    skills = Path(root) / 'skills'
    return [r for r in ROUTES if (skills / r.skill / 'SKILL.md').is_file()]


def available(root):
    """Names of every skill under root/skills, sorted."""
    return sorted(p.parent.name for p in
                  (Path(root) / 'skills').glob('*/SKILL.md'))


def for_prompt(root, text):
    """Skills whose prompt pattern matches text, in route order."""
    return [r.skill for r in routes(root) if r.prompt and r.prompt.search(
        text or '')]


def _existing(path):
    try:
        return Path(path).read_text(errors='replace')
    except (OSError, TypeError, ValueError):
        return ''


def for_write(root, path, new_text):
    """Skills an Edit/Write of path with new_text needs.

    Suffix and path routes look at the path (a test file of any language
    needs `tdd`); code routes at the new text and at the
    file's current content, so an edit inside an OpenACC kernel needs the
    OpenACC skill even when the edited lines carry no directive.
    """
    if not path:
        return []
    suffix = Path(path).suffix
    code_file = suffix in FORTRAN or suffix in CXX
    source_file = code_file or suffix in ('.py', '.sh')
    text = (new_text or '') + '\n' + (_existing(path) if code_file else '')
    needed = []
    for route in routes(root):
        if route.suffixes and suffix in route.suffixes:
            needed.append(route.skill)
        elif route.path and source_file and route.path.search(str(path)):
            needed.append(route.skill)
        elif route.code and code_file and route.code.search(text):
            needed.append(route.skill)
    return needed


def for_command(root, command):
    """Skills a shell command needs (profilers and counters)."""
    return [r.skill for r in routes(root)
            if r.command and r.command.search(command or '')]


_COMMAND = re.compile(r'<command-name>/(?:[\w.-]+:)?([\w.-]+)</command-name>')
_SKILL_FILE = re.compile(r'skills/([\w.-]+)/SKILL\.md$')


def _activations(entry):
    """Skill names one transcript entry activates.

    Counted: an assistant Skill tool call, a Read of a whole SKILL.md (no
    offset or limit), and a /<name> command typed by the user. Anything
    else (writing or grepping a skill file, a skill name quoted in code or
    in a tool result) is not an activation.
    """
    message = entry.get('message') if isinstance(entry, dict) else None
    if not isinstance(message, dict):
        return set()
    content = message.get('content')
    found = set()
    if entry.get('type') == 'assistant' and isinstance(content, list):
        for item in content:
            if not isinstance(item, dict) or item.get('type') != 'tool_use':
                continue
            data = item.get('input') or {}
            if item.get('name') == 'Skill' and isinstance(
                    data.get('skill'), str):
                found.add(data['skill'].split(':')[-1])
            elif item.get('name') == 'Read' and set(data) == {'file_path'}:
                match = _SKILL_FILE.search(str(data['file_path']))
                if match:
                    found.add(match.group(1))
    elif entry.get('type') == 'user':
        texts = [content] if isinstance(content, str) else [
            c.get('text', '') for c in content or []
            if isinstance(c, dict) and c.get('type') == 'text']
        for text in texts:
            found.update(_COMMAND.findall(text or ''))
    return found


def transcripts(transcript_path, agent_id=''):
    """The session transcript and its subagents' transcripts.

    Claude Code writes a subagent's transcript next to the session's, under
    <session>/subagents/agent-<id>.jsonl, and hands a subagent's hooks the
    parent session's transcript_path. A skill a worker activates is in its
    own file. With agent_id (when the hook payload carries one) only that
    agent's file is added; without it, every subagent of the session counts.
    """
    main = Path(transcript_path)
    found = [main]
    sub_dir = main.parent / main.stem / 'subagents'
    if sub_dir.is_dir():
        pattern = f'agent-{agent_id}.jsonl' if agent_id else 'agent-*.jsonl'
        found += sorted(sub_dir.glob(pattern))
    return found


def loaded(root, session_id, transcript_path, agent_id=''):
    """Skills the transcripts show as activated, or None if unknown.

    The session transcript and its subagents' (transcripts()) are read
    incrementally: per-file offsets and the names found so far are kept in
    .harness/skills-<session>.json.
    """
    if not transcript_path or not Path(transcript_path).is_file():
        return None
    cache_path = state_dir(root) / f'skills-{session_id or "none"}.json'
    cache = util.read_json(cache_path, {}) or {}
    if cache.get('transcript') != str(transcript_path) or \
            'offsets' not in cache:
        cache = {'transcript': str(transcript_path), 'offsets': {},
                 'skills': {}}
    names = set()
    for path in transcripts(transcript_path, agent_id):
        key = str(path)
        found = set(cache['skills'].get(key, []))
        try:
            with open(path, 'rb') as f:
                f.seek(cache['offsets'].get(key, 0))
                chunk = f.read()
        except OSError:
            # A subagent transcript can vanish between the glob and the
            # open (agent stopped or cleaned up): its activations go too.
            cache['offsets'].pop(key, None)
            cache['skills'].pop(key, None)
            continue
        # Only whole lines: a partly written last line is read next time.
        end = chunk.rfind(b'\n') + 1
        for line in chunk[:end].splitlines():
            try:
                found |= _activations(json.loads(line))
            except ValueError:
                continue
        cache['offsets'][key] = cache['offsets'].get(key, 0) + end
        cache['skills'][key] = sorted(found)
        names |= found
    util.write_json(cache_path, cache)
    return names


def gate_mode(solve):
    mode = (solve.get('skills', 'gate', default='deny') if solve else
            'deny') or 'deny'
    return mode if mode in GATE_MODES else 'deny'


def missing_message(missing, what):
    names = ', '.join(missing)
    return (f'[agenticon] {what} needs the skill(s): {names}. Activate each '
            'with the Skill tool (one call per skill), read it, then retry. '
            'The harness checks the session transcript; solve.json '
            'skills.gate = "remind" turns this block into a reminder.')


def prompt_reminder(root, text):
    """The UserPromptSubmit reminder: every skill, and those the prompt
    touches."""
    names = available(root)
    lines = ['[agenticon] Before acting: check skills/ for a relevant skill ('
             + ', '.join(names) + ') and activate every relevant one with '
             'the Skill tool, then proceed.']
    matched = [s for s in for_prompt(root, text) if s in names]
    if matched:
        lines.append('[agenticon] This prompt touches: ' + ', '.join(matched)
                     + '. Activate these before working on it.')
    lines.append('sudo and git push are human-only (hard rule 1); builds '
                 'and runs go through tools/bin (hard rule 2).')
    return '\n'.join(lines)
