---
name: openmp
description: OpenMP for ICON and its C++ port - CPU threading of nproma blocks as ICON does it (!$OMP PARALLEL DO over jb), data-sharing (default(none)), thread binding on the big.LITTLE Grace cores, reductions and reproducibility, and target offload with nvc++ -mp=gpu as an alternative to OpenACC; with the OpenMP 6.0 spec reference. Use before reading or writing !$OMP or #pragma omp code, and when choosing a CPU threading or GPU offload model for the port.
---

# openmp

## ICON's use

ICON threads over blocks on the CPU:

```fortran
!ICON_OMP_PARALLEL_DO PRIVATE(start_index, end_index) ICON_OMP_DEFAULT_SCHEDULE
DO jb = all_cells%start_block, all_cells%end_block
  CALL get_index_range(all_cells, jb, start_index, end_index)
  ...
```

One block (`nproma` cells) per iteration: each thread works on contiguous
memory, no two threads write the same block. The `ICON_OMP_*` names are cpp
macros from `src/include/omp_definitions.inc`: with `_OPENMP` defined,
`!ICON_OMP_PARALLEL_DO` becomes `!$omp parallel do`, otherwise it stays a
comment; `ICON_OMP_DEFAULT_SCHEDULE` is `SCHEDULE(guided)` under nvfortran.
Plain `!$OMP` lines appear too. In the GPU build OpenACC does the work; a
CPU build of the reference relies on these regions.

## Rules

- `default(none)` in new code: every variable is listed as `shared`,
  `private`, `firstprivate` or in a `reduction`. It turns a forgotten
  private (a race) into a compile error.
- Loop indices of the parallel loop are private; inner loop indices are
  private in Fortran but not automatically in C/C++ unless declared in the
  loop (`for (int jc = ...)`).
- `reduction(+:x)` sums in an unspecified order: not bit-reproducible
  across thread counts. For reproducible sums, write per-block partial sums
  into an array and add them serially in block order.
- `schedule(static)` gives a fixed iteration-to-thread mapping, which with
  first-touch initialisation keeps data in the thread's caches between
  loops (`cache-optimization`). `dynamic` balances load at the cost of that
  locality.
- No `omp critical` or `atomic` in a hot loop; restructure instead.
- Nested parallelism is off unless asked for; do not rely on it.
- Thread-safety: `SAVE` variables and module state written inside a
  parallel region are races (`fortran`).

## Binding on GB10

20 cores, 10 fast (Cortex-X925) and 10 efficient (Cortex-A725). Use
`OMP_PLACES=cores OMP_PROC_BIND=close` and pin the run so that timings
compare like with like; static schedules across mixed cores leave the fast
cores waiting for the slow ones (consider `OMP_NUM_THREADS=10` on the X925
cores, or `dynamic`/`guided` schedules, and measure). `OMP_DISPLAY_ENV=true`
and `OMP_DISPLAY_AFFINITY=true` record what was actually used; put the
output in the run's log.

## Target offload (nvc++ `-mp=gpu`)

- An alternative to OpenACC for the C++ port: `#pragma omp target teams
  distribute parallel for collapse(2)`; data with `target enter data
  map(to: ...)` once, `target update` when needed, `target exit data` at the
  end, mirroring ICON's `ENTER DATA` structure (mapping table in `openacc`).
- `nowait` plus `depend` or `taskwait` corresponds to `async`/`wait`; a host
  read after a `nowait` kernel needs synchronisation first.
- `-mp=gpu -gpu=ccnative -Minfo=mp` shows what nvc++ offloaded. With
  `-gpu=mem:unified` missing maps still run (through migration), like with
  OpenACC.
- Do not mix OpenACC and OpenMP offload on the same data without a reason
  written down; pick one model per component.

## Reference (load on demand)

`reference/openmp-6.0/` is a chaptered digest of the OpenMP 6.0
specification with errata (CC BY 4.0, see
`skills/LICENSE-claude-skills-hpc.txt`). Start at `INDEX.md`;
`chapters/ch07-data-environment.md` (data-sharing, maps),
`ch13-work-distribution.md` (loops, schedules), `ch15-device-interop.md`
(target), `ch04-environment-variables.md` (binding), `ch16-synchronization.md`.

## Sources

OpenMP 6.0 specification and examples; van der Pas, Stotzer, Terboven,
*Using OpenMP - The Next Step*; NVIDIA HPC SDK OpenMP offload documentation.
