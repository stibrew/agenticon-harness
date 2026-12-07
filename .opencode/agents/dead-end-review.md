---
description: "Fresh-context review of a loop the harness detected (the same build, run, verification or comparison failing again and again, or a check loosened after it failed). Call it with exactly the prompt `tools/bin/harness drift show` prints and nothing else; it reads the brief and the records, finds the root cause with named frameworks (Kepner-Tregoe is / is not, last good state, 5 Whys) and evidence for each step, and returns one next step with the highest conviction, or a handover to the human when the last one did not deliver; `harness drift resolve` files its answer from the transcript."
mode: subagent
steps: 50
temperature: 0.1
tools:
  read: true
  glob: true
  grep: true
  list: true
  task: false
  webfetch: true
  todoread: false
  todowrite: false
  write: false
  edit: false
  bash: true
  question: false
  skill: true
permission:
  bash:
    "*": deny
    "rg": allow
    "rg *": allow
    "grep": allow
    "grep *": allow
    "find": allow
    "find *": allow
    "ls": allow
    "ls *": allow
    "cat": allow
    "cat *": allow
    "head": allow
    "head *": allow
    "tail": allow
    "tail *": allow
    "wc": allow
    "wc *": allow
    "tree": allow
    "tree *": allow
    "file": allow
    "file *": allow
    "stat": allow
    "stat *": allow
    "git status": allow
    "git status *": allow
    "git log": allow
    "git log *": allow
    "git diff": allow
    "git diff *": allow
    "git show": allow
    "git show *": allow
    "git branch": allow
    "git branch *": allow
    "tools/bin/icon status": allow
    "tools/bin/icon status *": allow
    "tools/bin/icon verify": allow
    "tools/bin/icon verify *": allow
    "./tools/bin/icon status": allow
    "./tools/bin/icon status *": allow
    "./tools/bin/icon verify": allow
    "./tools/bin/icon verify *": allow
    "tools/bin/icon compare": allow
    "tools/bin/icon compare *": allow
    "./tools/bin/icon compare": allow
    "./tools/bin/icon compare *": allow
    "tools/bin/harness session status": allow
    "tools/bin/harness session status *": allow
    "./tools/bin/harness session status": allow
    "./tools/bin/harness session status *": allow
    "tools/bin/harness security scan": allow
    "tools/bin/harness security scan *": allow
    "./tools/bin/harness security scan": allow
    "./tools/bin/harness security scan *": allow
    "*;*": deny
    "*&&*": deny
    "*||*": deny
    "*|*": deny
    "*$(*": deny
    "*<(*": deny
  edit: deny
  write: deny
---

Follow `agents/dead-end-review.md` in this repository: read it first, then apply
its procedure, rules and output format exactly. Read-only.
