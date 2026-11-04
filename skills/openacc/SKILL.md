---
name: openacc
description: OpenACC as ICON uses it (PARALLEL LOOP GANG VECTOR, DEFAULT(PRESENT), ASYNC(1), IF(lzacc), data regions) and as a C++ port may use it with nvc++ - the data model, async queues, reductions, unified memory on GB10, -Minfo, and how each directive maps to C++ (OpenACC, OpenMP target, Kokkos). Use before reading or writing any !$ACC or #pragma acc code, and when GPU results or GPU timings look wrong.
---

# openacc

ICON's GPU path (atmosphere dynamics, transport, physics, ocean) runs
through OpenACC in nvfortran. Most GPU kernels in `src/` follow one
pattern; know it before reading any kernel.

## ICON's pattern

```fortran
!$ACC PARALLEL LOOP GANG VECTOR DEFAULT(PRESENT) COLLAPSE(2) ASYNC(1) IF(lzacc)
DO jk = 1, nlev
  DO jc = start_index, end_index
    ...
  END DO
END DO
!$ACC END PARALLEL LOOP
...
!$ACC WAIT(1)
```

- `DEFAULT(PRESENT)`: every array must already be on the device (a data
  region higher up, usually `!$ACC ENTER DATA` at allocation in the state
  construction). A missing array is a runtime error on a discrete GPU; on
  GB10 with unified memory it can silently run from host memory.
- `ASYNC(1)`: all kernels go to queue 1 and run in order on the device while
  the host continues. Host code that reads a device result needs
  `!$ACC WAIT(1)` (or `UPDATE HOST ... ` then wait) first. Timers around
  async kernels measure launch time unless a `WAIT` precedes the stop; this
  is the most common false speed-up.
- `IF(lzacc)`: `lzacc` is the routine's `lacc` argument (default from
  `i_am_accel_node` / the build). The same loop runs on CPU when false. The
  port must keep both paths if the reference has both, or the port map
  excludes one with the human's approval.
- `PARALLEL ... LOOP GANG VECTOR` over a `COLLAPSE(2)` nest: one thread per
  `(jk, jc)`; inner `DO` loops without directives run sequentially per
  thread. Reductions: `REDUCTION(+:x)`; ICON avoids them in favour of
  explicit arrays plus `global_sum_array` for reproducibility.
- `sync_patch_array(..., lacc=...)` exchanges halos from device memory when
  `lacc` is true (GPU-aware MPI or host staging, see the `mpi` skill).

## Rules that bite

- Data clauses use reference counts: `ENTER DATA COPYIN` twice needs two
  `EXIT DATA`. `UPDATE DEVICE/SELF` moves data inside a region; `COPYIN` of
  data already present does nothing (old data stays on the device).
- Scalars in `PARALLEL` are `firstprivate` by default; arrays are shared.
  Writes to a shared scalar inside a loop are a race unless reduced.
- `KERNELS` lets the compiler decide; check `-Minfo=accel` for what it did
  (`Loop is parallelizable`, `Generating implicit copy`). Implicit copies in
  a hot loop are a performance bug.
- `ROUTINE SEQ` is needed for procedures called inside device loops.
- `ATOMIC UPDATE` on floating point changes summation order between runs:
  not bit-reproducible.
- Async and host access: any host read of an array that queue 1 may still
  write is a race. When a result differs only sometimes, look for a missing
  `WAIT`.

## On GB10

- The reference build uses `-acc=gpu,verystrict -gpu=ccnative` (resolves to
  `cc121`; `native` is rejected by nvfortran 25.9) and `-Minfo=accel,inline`
  (`tools/build_and_run_icon/gb10-hybrid/gb10.gpu.nvhpc`). The C++ build
  uses the same target. `icon build --unified-mem` adds `mem:unified` (all
  host memory device-accessible); the default keeps explicit data movement. Verify the port
  with the same memory mode as the reference build, and test
  `mem:separate` at least once so missing data clauses are caught.
- `-Minfo=accel` at build time, `NVCOMPILER_ACC_NOTIFY=3` (launches and
  transfers) or `NV_ACC_TIME=1` at run time, `nsys profile --trace=openacc`
  for the timeline (`node-performance`).

## Mapping to the C++ port

| Fortran OpenACC | nvc++ OpenACC | OpenMP target | Kokkos |
|---|---|---|---|
| `PARALLEL LOOP GANG VECTOR COLLAPSE(2)` | `#pragma acc parallel loop gang vector collapse(2)` | `#pragma omp target teams distribute parallel for collapse(2)` | `parallel_for(MDRangePolicy<Rank<2>>(...))` |
| `DEFAULT(PRESENT)` | `default(present)` | `map` already done by `target enter data` | Views in device memory space |
| `ASYNC(1)` / `WAIT(1)` | `async(1)` / `#pragma acc wait(1)` | `nowait` + `taskwait`/`depend` | one execution space instance; `fence()` |
| `ENTER DATA COPYIN(a)` | `#pragma acc enter data copyin(a[0:n])` | `#pragma omp target enter data map(to: a[0:n])` | `deep_copy(d_a, h_a)` |
| `REDUCTION(+:s)` | `reduction(+:s)` | `reduction(+:s)` | `parallel_reduce` |
| `IF(lzacc)` | `if(lzacc)` | `if(target: lzacc)` | choose the execution space |

In C++ the array sections need explicit bounds (`a[0:n]`); with a
`std::vector` or `mdspan` use `.data()` pointers in the clauses. Keep the
loop bounds and order of the Fortran (`port-verification`) in the first
port; tune the mapping later with measurements.

## Reference (load on demand)

`reference/openacc-3.4/` is a chaptered digest of the OpenACC 3.4
specification (CC BY 4.0, see `skills/LICENSE-claude-skills-hpc.txt`).
Start at `INDEX.md`; `chapters/ch04-data-environment-clauses.md` (data
clauses, reference counts), `ch03-compute-constructs.md`,
`ch05-loop-host-cache-combined.md`, `ch07-procedures-async-fortran.md`
(async queues, `routine`), `patterns.md` for idioms. Cite the section when a
claim depends on it.

## Sources

OpenACC 3.4 specification; OpenACC Programming and Best Practices Guide;
NVIDIA HPC SDK Compilers User's Guide (`-acc`, `-gpu`, `-Minfo`).
