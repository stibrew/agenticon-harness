# port: verified ports of ICON Fortran to C++

Turn it on in `solve.json`:

```json
"extensions": ["port"]
```

It adds:

| What | Where |
|---|---|
| The `port-verification` skill: the ladder of evidence a port claim needs (port map, kernel savepoints, component and coupled runs, a held-out experiment), the checks the `verifier` agent adds for a port claim, and the moves that are forbidden. | `skills/port-verification/` |
| `icon portmap init\|check MAP`: every Fortran procedure in scope mapped to a C++ function and a test, or excluded; fails on stubs and on a candidate executable that still defines the Fortran original. | `portmap.py` |
| `icon quality`: the software-engineering gate for the C++ code (warnings as errors, static analysis, format, tests, sanitizers, coverage floor, the port map), recorded in the verify ledger. | `quality.py` |

`solve.json` keys it reads:

| Field | Meaning |
|---|---|
| `quality` | The `icon quality` gate: `commands` (name, cmd), `coverage` (cmd, `min-line-pct`, `regex`), `portmap` (path), `executable` (for the link check), `cwd`, `timeout-s`, `required` (default all three parts). See `quality.py`. |
| `port.excluded-approved` | Fortran procedures (`module::procedure`) the human has approved leaving out of the port. Any other `excluded` port-map entry fails. |

`port.replaces-fortran` (build flags a C++ sub-build may differ in) is read
by `icon verify` in the core harness, with or without this extension.
