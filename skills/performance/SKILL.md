---
name: performance
description: Performance work on ICON (any component) and its C++ ports - measure before changing, model the limit (roofline, bytes moved), profile (nsys, ncu, compiler reports), memory-hierarchy and cache techniques (nproma, loop order, fusion, blocking, layout, false sharing), GPU coalescing and launch overhead, honest scaling and cost arithmetic, and what a speed claim must contain. Use before any optimisation, profiling run, data-layout or loop-order change, parallelisation, nproma change, or performance claim.
---

# performance

How to make ICON faster without making it wrong. The parallel models have
their own skills: `mpi`, `openacc`, `openmp`, `kokkos`; the languages
`fortran` and `modern-cpp`.

## The machines

The harness runs on the machine named by `solve.json` `icon.machine`
(`tools/build_and_run_icon/machines/<name>/`). Check the real hardware with
`lscpu`, `/sys/devices/system/cpu/cpu*/cache/` and `nvidia-smi` instead of
trusting this table; record what you measured in `log.md`.

| | gb10 | gcc-cpu |
|---|---|---|
| CPU | 20 Arm cores (10 Cortex-X925 + 10 A725, big.LITTLE, NEON + SVE) | whatever the host gives the container |
| Caches | L1d 64 KiB/core, L2 private (25 MiB total), L3 24 MiB in two clusters, 64 B lines | check `lscpu` |
| Memory | LPDDR5x, about 273 GB/s, shared with the GPU (unified, coherent) | host memory |
| GPU | Blackwell, compute capability 12.1 | none |
| Compilers | NVHPC 25.9 (nvfortran, nvc++, HPC-X MPI), GCC 13.3 | GCC (gfortran, g++), Ubuntu OpenMPI |
| Profilers | nsys, ncu | compiler reports, timers |

Consequences that recur on gb10:

- CPU and GPU compete for the same memory bandwidth: a busy CPU slows the
  GPU. Timing runs need a quiet machine (`icon verify` warns on load).
- Big and little cores differ in speed: pin threads and ranks
  (`OMP_PLACES=cores`, `OMP_PROC_BIND=close`, `--bind-to core`) and never
  compare a run on cores 0-9 with one on 10-19.
- Unified memory hides missing data clauses: a kernel still runs, slowly,
  through page migration. A missing `copyin` is a performance bug here and
  a correctness bug on a discrete GPU.

In a container: `OMPI_MCA_rmaps_base_oversubscribe=1` lets a run start with
more ranks than cores. Its timing is then meaningless; `icon verify` warns.

## How to work

1. **Measure first.** The baseline is a verified run id with timers
   (`icon verify` prints them). Work only on timers above 5% of the time
   step. Never optimise from reading code alone.
2. **Model the limit.** Count bytes and FLOPs per grid point, compute the
   arithmetic intensity `I = FLOPs / bytes` and the bound
   `min(P_peak, I x b_mem)`. Write the expected gain down before the change.
   A result far from the model means the model or the measurement is wrong.
3. **One change per run.** `icon run --change "<what>"`, then `icon verify`
   against the previous run. Same build flags, same machine state, at least
   three repetitions; report the median and the spread. A gain smaller than
   the spread is not a gain.
4. **Correctness gates speed.** A faster run that fails
   `icon verify --baseline` is wrong, not faster. Decide up front whether a
   change must be bit-identical (savepoint level) or within the ensemble
   tolerance (run level). Keep reductions deterministic: fixed order,
   `parallel_nml: l_fast_sum = .false.` for ICON's `global_sum_array`, no
   float atomics in the reference path.
5. **Record** in `log.md`: run ids, the model's prediction, the measurement.
   A speed-up without a model explanation is unexplained.

## The roofline on ICON

Measure the ceilings once (STREAM triad on the CPU, a device triad on the
GPU) and keep them in `log.md`. Stencils on ICON's unstructured grid read
5-10 values through indirect indices and do 10-30 FLOPs per point:
`I` is about 0.1-0.5 FLOP/byte, firmly memory bound. Therefore:

- count bytes, not FLOPs; an indirect neighbour not in cache costs a full
  64 B line (CPU) or 32 B sector (GPU);
- fusing two loops that stream the same arrays halves their traffic;
- recomputing a cheap value beats storing and reloading it;
- FP32 or mixed precision halves traffic but changes results: a physics
  decision for the human.

Column physics heavy in transcendentals can be compute bound: measure which
one a kernel is. Within 1.5x of the memory bound, a kernel is done unless
its traffic can be cut.

## Memory hierarchy techniques, in order of usual payoff

1. **Loop order matches layout.** Column-major `(nproma, nlev, nblks)`:
   innermost `jc`, then `jk`, then `jb`. Looping `jk` innermost strides by
   `nproma * 8` bytes per access.
2. **Loop fusion.** Two loops reading the same arrays back to back read them
   twice. Fuse when no dependency forbids it (the second must not read
   neighbours the first writes, unless a halo sync sits between).
3. **Fewer temporaries.** A work array written in one loop and read once in
   the next costs a write and a read of memory.
4. **Indirect access locality.** ICON's grid files are ordered for locality;
   keep that order in a port. Grid reordering is a separate, verified,
   human-approved change.
5. **Blocking/tiling** for loops that reuse data across an outer dimension
   (vertical implicit solvers): a tile that fits half the L2 for all its
   arrays.
6. **SoA over AoS** for fields used separately. A port keeps the
   reference's layout first, measures, then changes with verification.
7. **Write-allocate**: a store to a line not in cache reads it first.
   Streaming stores help only for large pure-write arrays; measure.
8. **Prefetch** is automatic for unit strides; software prefetch for
   indirect access rarely pays.

`nproma` is ICON's cache knob. CPU: small (8-64) so a block of several
fields stays in L1/L2 across a loop body. GPU: large (whole domain,
`nblks_c = 1`) for enough threads and long coalesced runs. Changing it is a
namelist change (`parallel_nml`), so a run-level change recorded with
`--change`. In a port `nproma` stays a runtime parameter.

Threads and placement: first touch decides where pages land, and on
unified memory whether they live on the GPU (initialise device arrays on
the device). False sharing: per-thread accumulators in separate 64 B lines,
or per-block arrays as ICON does. Align fields to 64 B (CPU) or 256 B
(GPU). Huge pages help streaming kernels; changing the system setting is the
human's call.

## Profiling

- **Timers first**: ICON's timer report (`run_nml profiling_output`),
  parsed per component by `icon run`. Profile only the top timers.
- **CPU**: compiler reports (`nvfortran -Minfo`, `nvc++ -Minfo=vect,loop`,
  `g++ -fopt-info-vec-missed`, `gfortran -fopt-info-vec-missed`). A hot loop
  that does not vectorise: check aliasing (`__restrict`), non-unit strides,
  calls and branches. Keep reference and port on the same target flags
  (`-mcpu=native`, `-tp=native`). `perf` and `likwid` are not installed;
  installing them is the human's call, never `sudo`.
- **GPU**: `nsys profile --trace=cuda,openacc,nvtx,osrt -o <out> <cmd>` on a
  standalone binary (a kernel test or benchmark); ICON runs go only through
  `icon run`. Look at the kernel time share, gaps between kernels (launch
  latency: fuse, or a bigger `nproma`), transfers inside the time loop
  (should be none), page faults (unified memory). `ncu --set full -k
  <kernel> -c 1`: DRAM bandwidth against peak, sectors per request,
  occupancy, registers, stall reasons.
- **Coalescing**: consecutive threads must touch consecutive addresses. With
  `(nproma, nlev, nblks)` and threads over `jc`, they do; threading over
  `jk` does not.
- **Async**: kernels on one queue back to back without host syncs. A wait
  per kernel serialises launch latency.
- Profile a short run (a few steps after spin-up); never use profiled
  timings as performance numbers.

## Scaling and cost arithmetic

- Strong scaling: speedup and efficiency against the best single-unit run.
  Weak scaling: constant work per unit. Amdahl: a serial fraction `s` caps
  speedup at `1/s`; measure `s` before promising a number.
- cores = nodes x cores per node; core-h = cores x wall hours.
- SDPD = simulated days / wall days; wall h per simulated day = 24 / SDPD.
- node-h per simulated day = nodes x 24 / SDPD; per year x 365.
- ICON RnBk has 20 n^2 4^k cells; one level finer is 4x the cells and, at
  fixed CFL, half the time step: about 8x the cost.

## Port rules that are performance rules

- A C++ port keeps ICON's data layout first (blocked `nproma` arrays, index
  lists, connectivity) so savepoints compare one to one. Layout changes come
  after the port is verified, one at a time.
- Parallel constructs mirror the reference first; fusions and reorderings
  come later and are verified like any change.
- No `-ffast-math`, `-Ofast`, `-Mfprelaxed` or FMA contraction differences
  between reference and port unless the tolerance was derived with them.
  The build record keeps the flags; `icon verify` compares them.

## A speed claim names

The two run ids; the same build flags and machine (`icon verify` checks
both); the median of at least three runs with the spread; the verified
correctness of the faster run; and the model that explains the gain.
`icon verify --ref` fails a run slower than the reference beyond
`verify.max-slowdown-pct`.

## Sources

Hager and Wellein, *Introduction to High Performance Computing for
Scientists and Engineers* (2nd ed.); Williams, Waterman, Patterson,
"Roofline" (CACM 2009); Treibig, Hager, Wellein on the ECM model; Drepper,
"What Every Programmer Should Know About Memory"; NVIDIA Nsight Systems,
Nsight Compute and CUDA C++ Best Practices documentation; NVIDIA Grace
tuning guide.
