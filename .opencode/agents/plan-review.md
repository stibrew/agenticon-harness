---
description: "Read-only review of lab_record/plan.md against solve.json before execution and after major changes - does it solve the stated goal, does every task end in a verification, is it inside the allowed scope and budget, is anything over-engineered. Returns findings tagged [plan-review] and a verdict."
mode: subagent
model: "sglang-curiosity/kimi-k2.7-code"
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
    "tools/bin/icon portmap check": allow
    "tools/bin/icon portmap check *": allow
    "./tools/bin/icon portmap check": allow
    "./tools/bin/icon portmap check *": allow
    "tools/bin/icon compare": allow
    "tools/bin/icon compare *": allow
    "./tools/bin/icon compare": allow
    "./tools/bin/icon compare *": allow
    "tools/bin/harness session status": allow
    "tools/bin/harness session status *": allow
    "./tools/bin/harness session status": allow
    "./tools/bin/harness session status *": allow
    "*;*": deny
    "*&&*": deny
    "*||*": deny
    "*|*": deny
    "*$(*": deny
    "*<(*": deny
  edit: deny
  write: deny
---

Follow `agents/plan-review.md` in this repository: read it first, then apply
its procedure, rules and output format exactly. Read-only.
