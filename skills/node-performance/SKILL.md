---
name: node-performance
description: Node-level performance engineering for ICON and its C++ port on the GB10 - the measurement protocol, roofline and ECM-style models, arithmetic intensity of ICON's unstructured-grid stencils, CPU (vectorisation, SVE/NEON, compiler reports) and GPU (occupancy, coalescing, launch overhead, nsys/ncu) analysis, and how to turn a profile into a verified speed-up. Use before any optimisation, profiling run (nsys, ncu, likwid, perf) or performance claim.
---

# node-performance

## Protocol

1. **Baseline**: a verified run id with timers. Note SDPD, the top timers
   (ICON's timer report: `icon verify` prints them) and the build flags.
2. **Profile** the top timers only (`nsys` for the timeline, `ncu` for one
   kernel). Profile a short run (a few time steps after spin-up), never the
   whole experiment, and do not use profiled timings as performance numbers.
3. **Model** the hotspot: bytes moved and FLOPs per grid point, arithmetic
   intensity `I = FLOPs / bytes`, bound = `min(P_peak, I x b_mem)`. Compare
   the measured time with the bound: within 1.5x of the memory bound means
   the kernel is done unless traffic itself can be cut (`cache-optimization`).
4. **Change one thing**, rebuild through `icon build`, run through
   `icon run --change`, verify against the baseline (results first, speed
   second), repeat three times; report median and spread.
5. **Record**: `log.md` with run ids, the model's prediction and the
   measurement. A speed-up without a model explanation is unexplained.

## Roofline for this machine

Measure the ceilings once and keep them in `log.md`; do not trust datasheet
numbers. GB10: about 273 GB/s LPDDR5x shared by CPU and GPU (STREAM triad on
the CPU, a device triad kernel on the GPU), GPU FP64 is a small fraction of
FP32 on this part (check `ncu`'s roofline section). Stencil kernels on
ICON's grid: an edge or cell update that reads 5-10 doubles via indirect indices and does 10-30
FLOPs has `I` around 0.1-0.5 FLOP/byte: firmly memory bound. Therefore:

- count bytes, not FLOPs; indirect neighbours that are not in cache cost a
  full 64 B line (CPU) or 32 B sector (GPU) each;
- fusing two loops that stream the same arrays halves their traffic;
- recomputing a cheap value beats storing and reloading it;
- FP32 or mixed precision (`vp`) halves traffic but changes results:
  a physics decision, out of scope unless the human approves.

ECM-style reasoning on the CPU: time per cache line = in-core time plus
transfer times through L1, L2, L3, memory; the slowest single path plus the
non-overlapping parts predicts per-core performance and the core count where
bandwidth saturates. Such stencil kernels saturate memory with a few cores: more
threads past that point only add noise.

## CPU (Grace, Arm)

- Compiler reports: `nvc++ -Minfo=vect,loop,inline`, `g++
  -fopt-info-vec-missed`, nvfortran `-Minfo`. A hot loop that does not
  vectorise: check aliasing (`__restrict`, or views that the compiler can
  prove distinct), non-unit strides, function calls, and conditionals
  (masks via `std::fma`/`select` patterns).
- Targets: `-mcpu=native` (g++), `-tp=native` (nvc++); NEON/SVE are
  128-bit on these cores. Keep the reference and port on the same target
  flags when comparing.
- `perf` and `likwid` are not installed (needs human; `perf` may also need
  `perf_event_paranoid` changes, which are the human's call, never `sudo`).
  Without them: timers, compiler reports, and `nsys --sample=cpu`.

## GPU (Blackwell in GB10)

- `nsys profile --trace=cuda,openacc,nvtx,osrt -o <out> <cmd>` on a
  standalone binary: a C++ kernel test or benchmark of the port. ICON runs
  go only through `icon run` (hard rule 2), which has no profiler option
  yet; profiling a full ICON run is a harness feature to request with
  `harness feedback add`, never a hand-launched job. Look at: kernel time
  share, gaps between kernels (launch latency: many tiny kernels, so fuse
  them or use a bigger `nproma`),
  memory transfers (should be none in the time loop), page faults (unified
  memory migration).
- `ncu --set full -k <kernel> -c 1`: achieved DRAM bandwidth versus peak,
  sectors per request (a warp reading 32 consecutive doubles needs 8
  sectors of 32 B; many more means uncoalesced access), occupancy and registers
  per thread, warp stall reasons.
- Coalescing: consecutive threads must touch consecutive addresses. With
  `(nproma, nlev, nblks)` layout and threads over `jc`, they do; collapsing
  in the wrong order or threading over `jk` does not.
- Async: kernels on one queue/stream back-to-back without host syncs.
  A `WAIT`/`fence` per kernel serialises launch latency into the runtime.

## Claims

A performance claim names: the two run ids, the same build flags and
machine state (`icon verify` checks timing warnings), the median of at least
three runs with spread, the verified correctness of the faster run, and the
model that explains the gain. `icon verify --ref` fails a run slower than
the reference beyond `verify.max-slowdown-pct`.

## Sources

Hager and Wellein, *Introduction to High Performance Computing for
Scientists and Engineers*; Williams, Waterman, Patterson, "Roofline" (CACM
2009); Treibig, Hager, Wellein on the ECM model; NVIDIA Nsight Systems and
Nsight Compute documentation; NVIDIA Grace performance tuning guide.
