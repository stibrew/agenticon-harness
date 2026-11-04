---
name: hpc
description: Method for high-performance computing work on ICON and its C++ port - measure before changing, model what the hardware can do, keep the physics bit-reproducible while parallelising, scale honestly, and which specialised skill (node-performance, cache-optimization, mpi, openacc, openmp, kokkos, modern-cpp, fortran) to load next. Use when planning or reviewing any parallel, GPU or performance-relevant change.
---

# hpc

The index skill for performance and parallel work. It says how to work; the
specialised skills say how to do each part. Load the ones the work touches:

| Work | Skill |
|---|---|
| Single-node speed, profiling, roofline, vectorisation | `node-performance` |
| Memory hierarchy, layout, blocking, `nproma` | `cache-optimization` |
| Ranks, halos, reductions, decomposition | `mpi` |
| GPU directives in the Fortran reference or in C++ | `openacc` |
| CPU threads, `target` offload | `openmp` |
| Performance-portable C++ kernels | `kokkos` |
| The C++ itself | `modern-cpp` |
| The Fortran reference | `fortran` |

## The machine

DGX Spark, NVIDIA GB10: one socket, 20 Arm cores (10 Cortex-X925, 10
Cortex-A725, big.LITTLE, NEON + SVE), 64 B cache lines, L1d 64 KiB/core,
L2 private per core (25 MiB in total), 24 MiB L3 in two clusters, one NUMA
node. The
Blackwell GPU (compute capability 12.1) shares LPDDR5x memory with the CPU
(unified, coherent over NVLink-C2C, about 273 GB/s for both together). No
scheduler; `tools/bin/icon` holds the one-job lock. Compilers: NVIDIA HPC
SDK 25.9 (`nvfortran`, `nvc++`, `nvcc`, HPC-X MPI), GCC 13.3. Profilers:
`nsys`, `ncu`. Not installed: `likwid`, `perf`, Kokkos (needs the human).

Consequences that recur:
- Memory bandwidth, not FLOPs, bounds most ICON kernels (stencils on an
  unstructured grid with indirect addressing, in dynamics, transport and
  the ocean). Bytes moved is the metric. Column physics heavy in
  transcendentals can be compute bound: measure which one a kernel is.
- CPU and GPU compete for the same memory bandwidth; a busy CPU slows the
  GPU. Timing runs need an idle machine (the harness warns on load).
- Big and little cores differ markedly in speed: pin threads and ranks
  (`OMP_PLACES=cores`, `OMP_PROC_BIND=close`, `--bind-to core`), and do not
  compare a run on cores 0-9 with one on 10-19.
- Unified memory hides missing data clauses: a kernel still runs, slowly,
  through page migration. A missing `copyin` is a performance bug here and a
  correctness bug on a discrete-GPU machine.

## How to work

1. **Measure first.** The baseline is a run id with timers
   (`icon verify` prints them). Find the top timers; work only on what is
   above 5% of the time step. Never optimise from reading code alone.
2. **Model the limit.** For the kernel in question, count bytes and FLOPs
   per grid point, compute arithmetic intensity, and the roofline bound
   (`node-performance`). Write the expected gain down before the change. A
   result far from the model means the model or the measurement is wrong;
   find out which.
3. **One change per run.** `icon run --change "<what>"`, then `icon verify`
   against the previous run. Speed claims need the same build flags, the
   same machine state, and at least three repetitions; report the median and
   the spread. A gain smaller than the spread is not a gain.
4. **Correctness gates speed.** A faster run that fails `icon verify
   --baseline` is not faster, it is wrong. Parallelisation changes the order
   of floating-point sums: decide up front whether the result must be
   bit-identical (savepoint level) or within the ensemble tolerance (run
   level), and keep reductions deterministic (fixed order; ICON's `global_sum_array` with
   `parallel_nml: l_fast_sum = .false.` is order-insensitive; no `atomicAdd` on floats in the
   reference path).
5. **Scale honestly.** Strong scaling: speedup and efficiency against the
   best single-unit run, not against a slow one. Weak scaling: constant work
   per unit. Report SDPD and core-h (node-h) per simulated day/year with the
   arithmetic shown. Amdahl: the serial fraction `s` caps speedup at `1/s`;
   measure it before promising a number.

## Cost arithmetic (check every number)

- cores = nodes x cores per node; core-h = cores x wall hours.
- SDPD = simulated days / wall days; wall h per simulated day = 24 / SDPD.
- node-h per simulated day = nodes x 24 / SDPD; core-h = node-h x cores per
  node; per year x 365.
- ICON RnBk has 20 n^2 4^k cells; one level finer is 4x cells and, at fixed
  CFL, half the time step: about 8x the cost for the same simulated time.

## Port rules that are HPC rules

- The C++ port keeps ICON's data layout first (blocked `nproma` arrays,
  index lists, connectivity tables) so savepoints compare one-to-one; layout
  changes come after the port is verified, one at a time, each verified.
- Parallel constructs in the port mirror the reference first (an OpenACC
  `parallel loop` becomes a Kokkos/OpenMP/OpenACC parallel loop over the
  same index range). Fusions, reorderings and algorithmic changes come later
  and are verified against the baseline like any other change.
- No `-ffast-math`, `-Ofast`, `-Mfprelaxed` or FMA contraction differences
  between reference and port unless the tolerance was derived with them;
  record the flags with the build.

## Sources

Hager and Wellein, *Introduction to High Performance Computing for
Scientists and Engineers* (2nd ed.); the NERSC and LRZ performance-engineering
material; NVIDIA HPC SDK and Grace performance tuning guides.
