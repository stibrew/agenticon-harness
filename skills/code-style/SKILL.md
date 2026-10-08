---
name: code-style
description: Google style for harness code (Python and shell), ICON's own conventions inside the ICON tree, and a comment policy written for later agents that have no context. Use before writing or editing any code.
---

# code-style

## Python (Google Python Style Guide)

- 4-space indent, 80 columns, `snake_case` functions and variables,
  `CapWords` classes, `UPPER_CASE` module constants.
- A one-line module docstring. Public functions get a one-line docstring;
  add Args/Returns sections only when the signature does not say it.
- Imports grouped stdlib, third party, local; each group sorted; no wildcard
  imports; import modules, not names, unless the name is the point.
- No bare `except`, no mutable default arguments, `pathlib.Path` for paths,
  `subprocess.run` with explicit arguments and no `shell=True`.
- Short functions, obvious names, no clever one-liners.
- Standard library first. `numpy`, `xarray`, `netCDF4`, `zarr`, `pandas` are
  in the container venv; anything else needs the human.

## Shell (Google Shell Style Guide)

- `#!/usr/bin/env bash`, `set -euo pipefail`, 2-space indent, `[[ ]]`, every
  expansion quoted, `local` inside functions, `main "$@"` at the bottom for
  anything longer than a screen.
- Shell is glue. Logic that needs a data structure or a test goes to Python.

## Inside the ICON tree

ICON's conventions win: free-form Fortran, 2-space indent, no tabs, `!$ACC`
directives laid out like the surrounding code, module and file headers kept,
namelist and mkexp config formatting preserved. Do not reformat code you did
not change.

## Comments

Write for an agent that opens the file in a later session with no memory of
why it looks this way.

- Comment only what the code cannot say: a constraint, a non-obvious
  consequence, a trap, a reference (run id, issue, `file:line`).
- No narration ("loop over the files"), no restating the signature, no change
  history (git has it), no `TODO` without a matching item in
  `lab_record/backlog/`.
- Before writing a comment ask whether the next agent could reconstruct the
  fact from the code and the lab record. If yes, leave it out.
- A change that makes a comment wrong deletes or fixes the comment. Stale is
  worse than absent.

## Tests

- Harness code is tested with `unittest` in `tests/`, on synthetic inputs
  (tiny NetCDF or zarr stores, short log excerpts). Run with
  `python3 -m unittest discover -s tests -t .`.
- A bug fix comes with the test that would have caught it.
