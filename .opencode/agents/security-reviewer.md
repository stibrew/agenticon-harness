---
description: "Read-only security review of a diff or a set of files - untrusted input reaching commands, paths, parsers or allocation sizes, secrets, supply chain, weakened guardrails and permissions, memory safety in C++/Fortran. Give it the diff range or paths; it returns findings tagged [security-review] with a scenario and fix each, and a verdict."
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

Follow `agents/security-reviewer.md` in this repository: read it first, then apply
its procedure, rules and output format exactly. Read-only.
