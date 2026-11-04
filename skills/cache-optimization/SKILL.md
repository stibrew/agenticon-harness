---
name: cache-optimization
description: L1/L2/L3 cache and memory-hierarchy optimisation for ICON and its C++ port on GB10 - cache lines and sectors, the nproma block size, loop order and fusion, blocking/tiling, AoS vs SoA, indirect addressing and grid reordering, prefetching, false sharing, first-touch placement, TLBs and huge pages, GPU shared memory and L2; how to measure each effect and keep results identical. Use before changing data layout, loop order, nproma, blocking or any memory-access pattern, and when a kernel is memory bound.
---

# cache-optimization

Most ICON stencil kernels are memory bound (`node-performance`): runtime is bytes moved
between levels of the memory hierarchy. Every technique below cuts bytes
or makes them cheaper. Each one is a change to verify like any other:
reordering a loop can reorder a sum.

## The hierarchy on GB10

| Level | Size | Notes |
|---|---|---|
| L1d | 64 KiB per core | 64 B lines |
| L2 | private per core, 25 MiB in total (X925 cores have the larger L2) | |
| L3 | 24 MiB in two clusters | shared by the cores of a cluster |
| LPDDR5x | shared with the GPU, about 273 GB/s | one NUMA node |
| GPU L1/shared | per SM, configurable | 128 B lines, 32 B sectors |
| GPU L2 | shared by all SMs | |

Check sizes with `lscpu` and `/sys/devices/system/cpu/cpu*/cache/` rather
than from memory; the table is what `lscpu` reported on 2026-11-04.

## `nproma` is ICON's cache knob

- CPU: a small `nproma` (8-64) makes one block of a field fit in L1/L2, so
  several fields of a block stay cached across the statements of a loop
  body and across consecutive loops over the same block. Too small and loop
  overhead and remainder handling dominate.
- GPU: a large `nproma` (whole domain, `nblks` 1) gives enough threads and
  long coalesced runs. The GPU reference and the GPU port use the same
  `nproma`; CPU tuning of `nproma` is a namelist change (`parallel_nml`) and
  therefore a run-level change, recorded with `--change`.
- In the port, `nproma` stays a runtime parameter, not a compile-time
  constant, so the savepoint layout matches any reference.

## Techniques, in order of usual payoff

1. **Loop order matches layout.** Column-major `(nproma, nlev, nblks)`:
   innermost loop over `jc`, then `jk`, then `jb`. A port that loops `jk`
   innermost strides by `nproma * 8` bytes per access.
2. **Loop fusion.** Two loops that read the same arrays, back to back, read
   them twice. Fuse when no dependency forbids it (the second loop must not
   read neighbours the first one writes, unless a halo sync sits between).
3. **Fewer temporaries.** A work array written in one loop and read once in
   the next costs a write and a read of memory; computing it inside the
   consumer costs nothing in memory traffic.
4. **Indirect access locality.** Neighbour lookups (`edge_idx`, `edge_blk`)
   hit cache only if neighbours are close in memory. ICON's grid files are
   ordered for locality; keep that order in the port (no re-sorting by hash
   maps). Grid reordering (space-filling curves) is a separate, verified,
   human-approved change.
5. **Blocking/tiling.** For loops that reuse data across an outer dimension
   (vertical implicit solvers, multi-level stencils), process a tile that
   fits in L2 for all its arrays. Size tiles from the cache size divided by
   the number of streams, with margin (half the cache).
6. **SoA over AoS** for fields used separately (`vn` alone in one loop,
   `w` alone in another). ICON's Cartesian vectors (`t_cartesian_coordinates
   %x(3)`) are AoS; for the port's first version keep them as in the
   reference, measure, then change with verification.
7. **Avoid write-allocate.** A store to a line not in cache reads it first
   (on most CPUs). Streaming stores or `memset`-style zeroing help only for
   large pure-write arrays; measure.
8. **Prefetch** is mostly automatic for unit strides. Software prefetch for
   indirect accesses rarely pays; try only with a model and a measurement.

## Threads and placement

- **First touch**: memory pages land near the thread that writes them
  first. With one NUMA node here this matters little on the CPU, but the
  same rule decides GPU versus CPU residency of unified-memory pages:
  initialise device-used arrays on the device.
- **False sharing**: two threads writing different variables in one 64 B
  line serialise. Per-thread accumulators go in separate lines
  (`alignas(64)` structs, or arrays padded to 8 doubles), or better, in
  per-block arrays as ICON does.
- **Alignment**: allocate fields aligned to 64 B (CPU) or 256 B (GPU), and
  make `nproma * sizeof(wp)` a multiple of the line size where the reference
  allows it.
- **TLB**: large arrays walk many 4 KiB pages; transparent huge pages help
  streaming kernels. Check `/sys/kernel/mm/transparent_hugepage/enabled`;
  changing it is the human's call.

## GPU specifics

- Coalescing (consecutive threads, consecutive addresses) matters more than
  caching. Reuse across threads goes through L2 or explicit shared memory
  (`cache` directive in OpenACC, `TeamPolicy` scratch in Kokkos).
- Read-only data (grid geometry, connectivity) can use the read-only path
  (`const __restrict__` in CUDA C++; the compilers infer it for OpenACC
  `present` arrays that are only read).

## Measuring

Without `likwid`/`perf` (needs human), use: the roofline estimate versus
measured time (`node-performance`); `ncu` memory workload analysis (L1/L2
hit rates, DRAM bytes) for GPU kernels; on the CPU, a microbenchmark of the
kernel over a range of `nproma` values with the C++ port's unit test inputs
(savepoints), which shows the cache-size steps directly. `valgrind
--tool=cachegrind` simulates caches (slowly) when installed.

## Sources

Hager and Wellein, *Introduction to High Performance Computing for
Scientists and Engineers*, chapters on data access optimisation and ccNUMA;
Drepper, "What Every Programmer Should Know About Memory" (2007); Arm
Cortex-X925 software optimisation guide; NVIDIA CUDA C++ Best Practices
Guide (memory optimisations).
