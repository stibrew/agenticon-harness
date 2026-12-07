"""The enforced part of the security review: secret scan, guardrail paths.

`gitutil.commit` scans what it staged and `harness issue` what it posts,
so a key cannot leave through the harness's own writers; `harness pr
prepare` asks for the security review report of the code it ships. The
rest of the review is the checklist in
skills/programming-style-guide/references/security-review.md.
"""
import fnmatch
import re

from harness import HarnessError

# The one list of secret shapes; the reference and the agent point here.
SECRET_PATTERNS = (
    ('GitHub token', r'\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}'),
    ('GitHub fine-grained token', r'\bgithub_pat_[A-Za-z0-9_]{30,}'),
    ('GitLab token', r'\bglpat-[A-Za-z0-9_-]{20,}'),
    ('API key (sk-)', r'\bsk-(?:[a-z]+-)*[A-Za-z0-9_-]{20,}'),
    ('Hugging Face token', r'\bhf_[A-Za-z0-9]{30,}'),
    ('Google API key', r'\bAIza[A-Za-z0-9_-]{35}'),
    ('AWS access key id', r'\b(?:AKIA|ASIA)[0-9A-Z]{16}\b'),
    ('Slack token', r'\bxox[abprs]-[A-Za-z0-9-]{10,}'),
    ('private key', r'-----BEGIN [A-Z ]*PRIVATE KEY-----'),
    # A quoted literal with letters and digits assigned to a credential
    # name. References ('{env:NAME}', "${NAME}", '<placeholder>') and plain
    # words (next_token = "end_of_statement") are not credentials.
    ('credential assignment',
     r'''(?i)(?:token|secret|passw(?:or)?d|api[_-]?key)["']?\s*[:=]\s*'''
     r'''["'](?=[^"']*[A-Za-z])(?=[^"']*[0-9])[^"'\s{}$<>]{12,}["']'''),
)
_COMPILED = tuple((name, re.compile(regex)) for name, regex in SECRET_PATTERNS)

# Files whose change alters what an unattended session may do. A diff that
# touches one goes to the security-reviewer agent.
GUARDRAIL_PATHS = (
    'tools/harness/policy.py', 'tools/harness/guard.py',
    'tools/harness/shell.py', 'tools/harness/hooks.py',
    'tools/harness/security.py', 'tools/harness/drift.py',
    'docs/security.md',
    '.claude/settings.json', '.opencode/', 'agents/')

REVIEW_REPORT = 'security-review.md'
VERDICT = re.compile(r'^Verdict:\s*(PASS|FIX|BLOCK)\b', re.M)
REVIEWED = re.compile(r'^Reviewed:.*?\b([0-9a-f]{7,40})\b', re.M)
_HUNK = re.compile(r'^@@ -\S+ \+(\d+)')


def scan_text(text):
    """[(line number, pattern name)] for every secret shape in text."""
    return [(number, name)
            for number, line in enumerate(text.splitlines(), 1)
            for name, regex in _COMPILED if regex.search(line)]


def scan_diff(diff, allow=()):
    """[(path, line number, pattern name)] in the added lines of a diff.

    Paths matching a glob of `allow` (solve.json `security.scan-allow`,
    the human's list of files known to hold look-alikes) are skipped.
    """
    found, path, number = [], '', 0
    for line in diff.splitlines():
        if line.startswith('+++ '):
            path = line[4:].removeprefix('b/')
        elif (hunk := _HUNK.match(line)):
            number = int(hunk.group(1))
        elif line.startswith('+'):
            found += [(path, number, name) for name, regex in _COMPILED
                      if regex.search(line[1:])]
            number += 1
        elif line.startswith(' '):
            number += 1
    return [item for item in found
            if not any(fnmatch.fnmatch(item[0], glob) for glob in allow)]


def refuse(found, what):
    """Raises for findings; names the place and the shape, never the value."""
    if not found:
        return
    places = '; '.join(':'.join(str(part) for part in item[:-1])
                       + f' ({item[-1]})' for item in found)
    raise HarnessError(
        f'{what} refused: it looks like a secret at {places}. Remove it and '
        'read it from the environment; if it was ever real, tell the human '
        'to rotate it. If it is not a secret, the human commits or posts '
        'it by hand, or lists the file under solve.json '
        'security.scan-allow.')


def guardrails_touched(paths):
    """The paths that are guardrail files, sorted."""
    return sorted(p for p in paths if any(
        p == g or (g.endswith('/') and p.startswith(g))
        for g in GUARDRAIL_PATHS))


def check_review(report, reviewed_equals):
    """Refuses unless the report at `report` clears the code being shipped.

    reviewed_equals(commit) says whether the code at that commit is the
    code going into the PR (None: the commit is unknown).
    """
    if not report.is_file():
        raise HarnessError(
            f'the PR carries code but has no {report}: give the '
            '`security-reviewer` agent the diff, fix what it finds, and '
            'save its last report there (github.pr.security-review: false '
            'in solve.json is the human\'s opt-out)')
    text = report.read_text(errors='replace')
    verdict = VERDICT.search(text)
    if not verdict:
        raise HarnessError(f'{report}: no line "Verdict: PASS | FIX | BLOCK"')
    if verdict.group(1) == 'BLOCK':
        raise HarnessError(f'{report}: verdict BLOCK; fix the critical '
                           'findings and have the change reviewed again')
    reviewed = REVIEWED.search(text)
    if not reviewed:
        raise HarnessError(f'{report}: no line "Reviewed: <range> at '
                           '<commit>" naming the commit that was reviewed')
    same = reviewed_equals(reviewed.group(1))
    if same is None:
        raise HarnessError(f'{report}: reviewed commit {reviewed.group(1)} '
                           'is not in the target repository')
    if not same:
        raise HarnessError(f'{report}: the code changed since the reviewed '
                           f'commit {reviewed.group(1)}; review it again')
