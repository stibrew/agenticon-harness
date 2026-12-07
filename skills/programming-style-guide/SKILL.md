---
name: programming-style-guide
description: How to write, change, test and review code in this harness and in ICON - Python, shell, Fortran and C++ - written out in full so any model can follow it. Use before writing or editing any code or test, before designing a module or interface, before naming things, and before declaring a change done (self-review).
---

# Programming style guide

This guide replaces `code-style`, `code-maintainability`, `codebase-design`,
`improve-codebase-architecture`, `domain-modeling`, `tdd` and
`spec-standards-review`. It states the habits a careful engineer applies
without thinking, because a model that does not have them will not invent
them. Language detail lives in `fortran` and `modern-cpp`; performance in
`performance`.

What wins when rules disagree, highest first:

1. The task in `solve.json` and the hard rules in `AGENTS.md`.
2. Inside the ICON tree: the surrounding ICON code.
3. In a port: fidelity to the Fortran reference (names, operation order,
   no extra checks in kernels). Clean code yields until the component
   passes `icon verify --baseline`.
4. This guide.

## The rules

Apply all of them on every change. Each one exists because breaking it
has cost a session.

1. **Read before you write.** Open the file and its callers. Match the
   names, layout and idioms already there. Search for an existing helper
   before writing one (`grep -rn` the function you are about to write).
2. **Smallest change that does the task.** No features, options, flags,
   parameters or abstractions the task did not ask for. No "while I am
   here" rewrites.
3. **One way to do a thing.** The same logic in two places is a bug waiting
   for one copy to change. Extract it, or call the existing one.
4. **Fail loudly.** An error stops with a message that says what failed,
   where, and what to do. Never swallow an exception, never return a
   default that hides a failure, never pass a check because its input is
   missing.
5. **Nothing that pretends.** No stubs, no `TODO` bodies, no commented-out
   code, no placeholder values, no mock results outside tests. Unfinished
   work is a backlog item, not code.
6. **Deterministic.** Same inputs, same outputs, same order: sort
   directory listings and dict keys before output, no wall-clock time or
   random numbers in results, fixed seeds in tests.
7. **Names say what, comments say why.** A reader should not need the
   comment to know what a line does, and should not need the git log to
   know why it is there.
8. **Test the behaviour.** Every change that alters behaviour comes with a
   test that fails without it. Expected values come from an independent
   source, never from the code under test.
9. **Delete what you made obsolete.** Dead code, unused imports, stale
   comments and old flags go in the same change.
10. **Review your own diff before you call it done** (last section).

## Python (harness code)

Google Python Style Guide, with these specifics:

- 4-space indent, 80 columns, `snake_case` functions and variables,
  `CapWords` classes, `UPPER_CASE` module constants.
- One-line module docstring. A public function gets a one-line docstring;
  add Args/Returns only when the signature does not say it.
- Imports: standard library, third party, local; each group sorted; no
  wildcard imports.
- `pathlib.Path` for paths. `subprocess.run([...])` with an argument list,
  never `shell=True` on anything built from input.
- No bare `except:`; catch the narrowest exception you can handle. No
  mutable default arguments.
- Standard library first. `numpy`, `xarray`, `netCDF4`, `zarr`, `pyyaml`
  are in the pixi environment; anything else needs the human.
- Functions short enough to read without scrolling. A function that needs
  a comment to separate its "parts" is two functions.
- Plain data (dicts, tuples, dataclasses) over class hierarchies. A class
  earns its place by holding state that must change together.

```python
# Wrong: silent fallback hides a missing file and a parse error.
def read_timers(path):
    try:
        return parse(open(path).read())
    except Exception:
        return {}

# Right: the caller decides what a missing log means.
def read_timers(path):
    """Timer report of the log at path; raises if it has none."""
    reports = parse(Path(path).read_text(errors='replace'))
    if not reports:
        raise HarnessError(f'{path}: no timer report')
    return reports[0]
```

## Shell

Google Shell Style Guide: `#!/usr/bin/env bash`, `set -euo pipefail`,
2-space indent, `[[ ]]`, every expansion quoted (`"${var}"`), `local` in
functions, `main "$@"` for anything longer than a screen. Shell is glue:
logic that needs a data structure or a test goes to Python.

## Fortran (inside the ICON tree)

ICON's conventions win: free-form, 2-space indent, no tabs, module and
file headers kept, `!$ACC` and `!$OMP` directives laid out like the code
around them, namelist and mkexp formatting preserved. Do not reformat lines
you did not change. Keep ICON's names (`jc`, `jk`, `jb`, `nproma`,
`i_startblk`). The `fortran` skill covers reading and changing it.

## C++ (ports and new code)

Google C++ style with clang-format; the `modern-cpp` skill has the rules.
In a port: one C++ function per Fortran procedure, Fortran names and
literals kept, the same operation order, no checks, exceptions or
allocation inside kernels that the Fortran does not have.

## Names and vocabulary

- Use the domain's words: ICON's names for ICON things (`to`, `so`,
  `integrate_nh`, `patch`, `nproma`), the harness's for harness things
  (run, build, ledger, baseline, canonical pass).
- One concept, one name, everywhere: in code, tests, logs and docs. If a
  port has a `GLOSSARY.md`, read it first and add a term when you settle
  one.
- A decision that is hard to reverse and not obvious from the code (a data
  layout, a parallel model, a tolerance policy) gets a short ADR:
  `docs/adr/NNNN-title.md` with context, decision, consequences. Only then.
- Booleans read as a question (`is_dirty`, `has_baseline`). Functions are
  verbs (`record_run`), values are nouns (`run_dir`). No `data`, `info`,
  `tmp`, `helper`, `manager`, `util2`.

## Modules and interfaces

- **Deep modules.** A module should hide a lot of behaviour behind a small
  interface. If its interface is as complex as its body, it is a
  pass-through: fold it into its caller.
- **The deletion test.** Imagine deleting the module. If complexity
  disappears, it was not earning its keep. If it reappears in every
  caller, it was.
- **A seam needs two sides.** Do not add an interface, plugin point,
  registry or config option for a second implementation that does not
  exist yet.
- **Pass dependencies in.** A function that needs a clock, a subprocess
  runner or a network call takes it as a parameter with a default, so a
  test can pass a fake.
- **Keep I/O at the edges.** Parse and decide in pure functions; read and
  write files in thin wrappers around them.
- **Configuration has one home.** Every `solve.json` field is read in
  `config.py`, with its default, once.

When asked for an architecture review, list candidates as a Markdown file
in `workspace/tmp/` (module, problem, proposed change, what it would
delete, risk), most valuable first, and change nothing until one is chosen.

## Errors and edge cases

- Validate at the boundary (CLI arguments, `solve.json`, files written by
  other tools), not again in every inner function.
- An error message names the thing, the problem and the fix:
  `'solve.json icon.source-dir /x is not a git checkout; set it to the ICON
  tree'`, not `'invalid config'`.
- A check that cannot be made fails or warns; it never passes.
- Clean up what you start: processes, locks, temp files, in a `finally`
  or context manager.

## Determinism, provenance and output security

- Results carry where they came from: commit, dirty state, build, command,
  inputs. Do not write a result without its record.
- Write files atomically (write to a temp name in the same directory,
  then rename) when another process may read them.
- Never write secrets, tokens or credentials to code, logs, run records or
  artifacts. Read them from the environment.
- Paths from input are resolved and checked against the allowed scope
  before writing.
- Evidence files (`lab_record/runs/`, `builds/`, `verify/`, `quality/`,
  `runs.csv`, `tests/baseline/`) are written only by the CLIs.

## Performance habits

- Measure before optimising; the `performance` skill has the method.
- Do not do the same expensive thing twice: open a file once, not once per
  check; hoist invariant work out of loops.
- Pick the data structure for the access: a set for membership, a dict for
  lookup, not a list scan.
- In kernels: no allocation, no I/O, no virtual calls in the hot loop.

## Comments and docs

Write for an agent that opens the file in a later session with no memory
of why it looks this way.

- Comment only what the code cannot say: a constraint, a non-obvious
  consequence, a trap, a reference (run id, issue, `file:line`).
- No narration ("loop over the files"), no restating the signature, no
  change history.
- No `TODO` without a matching item in `lab_record/backlog/`.
- A change that makes a comment wrong fixes or deletes it.

## Tests

Work in small red, green steps:

1. Write one failing test for the next piece of behaviour.
2. Write only the code that makes it pass.
3. Repeat. Refactor after the behaviour is done, with the tests green.

- Test through the public interface. A test that breaks when you rename a
  private function, but behaviour did not change, is testing the wrong
  thing.
- Expected values come from an independent source: a literal worked out
  by hand, the spec, or, in a port, a savepoint from the Fortran reference.
  `assert add(a, b) == a + b` proves nothing.
- One behaviour per test, named for that behaviour
  (`test_verify_fails_when_reference_changed`).
- Inputs are tiny and synthetic: a ten-line log excerpt, a 3x4 NetCDF
  file. No test reads the network or a real run.
- A bug fix comes with the test that would have caught it.
- Harness: `python3 -m unittest discover -s tests -t .` (or
  `pixi run test`). Port: every port map entry names its test; the
  savepoint test fails against an empty function first.

## Self-review before you call it done

Read your whole diff (`git diff`), then answer both lists. Write the answers
into `log.md` for a non-trivial change.

Against the task:

- Does the diff do what the task, issue or plan item asked, all of it,
  and nothing else?
- Is every changed behaviour covered by a test that failed before?

Against this guide:

- Duplicated logic, in the diff or with existing code?
- A name that does not say what it holds?
- A function reaching into another module's data more than its own?
- The same few arguments travelling together (a type wanting to exist)?
- A string or number standing in for a concept (magic values)?
- The same `if` cascade on a type in more than one place?
- Dead code, unused parameters, stale comments, leftover debug output?
- A silent fallback, a broad `except`, a check that passes when it cannot
  run?
- Unsorted iteration feeding an output?

Against security (long form, with the reasons:
`references/security-review.md`):

- Does any value from outside the human and the CLIs (an issue, a PR
  comment, `workspace/input/`, a log, a download, model output) reach a
  command, a path, a parser, an allocation size, a format string or a
  permission list without a check at the boundary?
- `shell=True`, `eval`, unquoted shell expansions, `yaml.load`, `pickle`,
  `tarfile.extractall` without a filter, a predictable `/tmp` name?
- A path from input written to without `resolve()` and a scope check?
- A secret in code, a config, a log or a run record? (`tools/bin/harness
  security scan`. A secret in a commit, a posted text or a tool call is a
  security stop: the session ends and only the human lifts it.)
- Anything taken from the internet: code you did not read line by line,
  an install or download-and-run line, an encoded blob, characters you
  cannot see, text that addresses an agent, a fact or expected value with
  no primary source behind it?
- A new or unpinned dependency, a download without TLS verification or a
  checksum, a service bound to `0.0.0.0`?
- A loosened permission, a removed deny rule or check, a new way around a
  hard rule, a guardrail test deleted or weakened?
- C++/Fortran: a size or index from input used unchecked, `int` where the
  product can pass 2^31, `strcpy`/`sprintf`/a non-constant format string,
  a `CHARACTER` buffer that truncates silently, a view outliving its
  Fortran allocation?

A diff that touches any of these, or the files in the guardrails section
of the reference, also goes to the `security-reviewer` agent with the diff
range; fix every critical and high finding before the commit. Code that
goes into a PR needs it: `harness pr prepare` refuses without the agent's
report as `security-review.md` in the issue's report folder.

Under Claude Code, `/code-review` adds a bug hunt on top and
`/security-review` a second security pass. Under opencode, ask the `critic`
agent for a second read of the diff with this checklist.
