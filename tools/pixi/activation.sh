#!/usr/bin/env bash
# Make the harness importable in `pixi shell` (and its child processes) without
# a system python: tools/bin/* already put tools/ on sys.path, but an
# interactive shell does not. PIXI_PROJECT_ROOT is the repo root.
export PYTHONPATH="${PIXI_PROJECT_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"
