---
name: dialectic
description: Prove and counter-prove a statement using two parallel agents with opposing goals, then verify the synthesis against the actual files. Use to stress-test a claim before it becomes a recorded result - "this change is safe", "the speedup is real", "the output is unchanged".
---

<!-- Vendored from umputun/cc-thingz plugins/thinking-tools/skills/dialectic (MIT, commit 99e1c8d). Tool name updated: the subagent tool is Agent (formerly Task). -->

# Dialectic Analysis

Objective analysis of a statement by running two agents with opposing goals
in parallel, then synthesizing findings.

## Process

### Step 1: Launch Parallel Agents

**CRITICAL: Both Agent tool calls MUST be in a single message for true
parallel execution.** Do NOT use run_in_background. Do NOT launch
sequentially. Foreground agents in the same message run in parallel and
block until both complete.

**Agent 1 (Thesis)** finds all POSITIVE evidence:
- what works well, improvements, correct patterns
- supporting facts, proof the statement is TRUE
- benefits, strengths, successful outcomes

**Agent 2 (Antithesis)** finds all NEGATIVE evidence:
- what is problematic, issues, risks, anti-patterns
- edge cases, proof the statement is FALSE
- weaknesses, failure modes, hidden costs

Both agents must cite specific file paths and line numbers when analyzing
code, and run ids with numbers when analyzing results.

### Step 2: Synthesize

After both agents complete, synthesize findings into an objective
conclusion:
- weigh evidence from both sides
- identify where thesis and antithesis agree (strongest signal)
- note unresolved tensions

### Step 3: Verify

**CRITICAL**: after presenting the synthesis, verify it against the actual
implementation:
- read the specific files and line numbers referenced by both agents
- confirm the evidence cited actually exists
- check the implementation flow matches the claims made
- identify any misinterpretations or missing context from agent reports
- revise the synthesis if verification reveals inaccuracies

## Use Cases

```
dialectic: the nproma change does not alter the ocean solution beyond tolerance
dialectic: run cpl-20261008T120000Z proves the atmosphere ran on the GPU
dialectic: this OpenACC data region is safe for the restart path
```

## Key Principles

- **Eliminate confirmation bias**: examining both sides simultaneously
  prevents anchoring on the first conclusion
- **Evidence-based**: agents must cite specific files, lines, runs and
  numbers, not general claims
- **Verification required**: the synthesis must be checked against the
  actual files before it is presented or recorded
- **Objective conclusion**: the goal is truth, not winning either side
