---
name: kokkos
description: Kokkos for a performance-portable C++ port of ICON's ocean - Views and layouts that match Fortran (LayoutLeft), memory and execution spaces, RangePolicy/MDRangePolicy/TeamPolicy for nproma-blocked loops, parallel_reduce and reproducibility, deep_copy and fences instead of OpenACC data and wait, subviews, building Kokkos with nvc++/nvcc for GB10, and when not to use Kokkos. Use before writing or reviewing any Kokkos:: code, and when choosing the parallel model of the port.
---

# kokkos

Kokkos is not installed on this machine. Using it needs the human (a
`pixi`/conda-forge `kokkos` package, or a CMake `FetchContent` build of a
pinned release inside the port repo). Decide the parallel model once, write
the decision in `log.md` as `[decision]`, and do not mix models per kernel.

## Choosing the model

| Model | For | Against |
|---|---|---|
| OpenACC in C++ (nvc++) | closest to the reference, directive by directive; same compiler family | NVIDIA-only in practice |
| OpenMP target (nvc++ `-mp=gpu`) | standard, portable compilers | offload maturity varies; reductions and async differ |
| Kokkos | portability (CUDA, HIP, SYCL, OpenMP), clean C++ abstractions, testable on CPU | extra dependency; layout and launch decisions move into C++ |
| `std::execution::par` (stdpar) | no annotations | no control over data placement or async |

For a port verified kernel by kernel against OpenACC Fortran, OpenACC or
OpenMP target keeps the diff smallest. Pick Kokkos when portability beyond
NVIDIA is a goal stated in `solve.json`.

## Data

- `Kokkos::View<wp***, Kokkos::LayoutLeft, MemSpace>` for `(nproma, nlev,
  nblks)` keeps Fortran order, so savepoints map one-to-one and coalescing
  matches the Fortran's `jc` fastest. Do not rely on the default layout
  (LayoutRight on host, LayoutLeft on CUDA): state it.
- Allocate Views once at setup (the state and workspace structs); kernels
  take Views by value (cheap, reference-counted handles), never allocate.
  Label every View (`View<...>("ocean::vn", n...)`) for profiling and
  errors.
- Host and device: `create_mirror_view` + `deep_copy` replace `ENTER DATA
  COPYIN` / `UPDATE HOST`. On GB10, `SharedSpace` (unified memory) exists;
  use explicit spaces anyway so the code runs correctly on discrete GPUs.
- `subview(v, ALL, k, ALL)` for a level; keep subviews out of inner loops.
- Unmanaged Views wrap existing memory (Fortran arrays in a mixed build):
  `View<wp***, LayoutLeft, HostSpace, MemoryTraits<Unmanaged>>(ptr, ...)`.

## Kernels

- One `parallel_for` per Fortran `PARALLEL LOOP`, named after the Fortran
  routine (`"mo_ocean_ab::calc_normal_velocity"`), over the same index
  ranges: `MDRangePolicy<Rank<2>>({start_idx, 1}, {end_idx + 1, nlev + 1})`
  for a collapsed `(jc, jk)` loop, with the 1-based Fortran bounds converted
  once and tested.
- Lambdas `KOKKOS_LAMBDA(const int jc, const int jk)` capture by value;
  capturing `this` or a host reference is a device crash. Pull struct
  members into local Views before the launch.
- `parallel_reduce` order is unspecified: not reproducible. For
  reproducible sums, write partial sums per block into a View and reduce on
  the host in block order, as ICON does with `global_sum_array`.
- `TeamPolicy` with `TeamThreadRange`/`ThreadVectorRange` for
  hierarchical loops (block -> level -> cell); measure before choosing it
  over `MDRangePolicy`.
- Kernels launch asynchronously on the execution space instance;
  `Kokkos::fence()` (or `exec.fence()`) before host access and before
  stopping a timer. One instance corresponds to OpenACC queue 1.
- `Kokkos::atomic_add` on doubles: not bit-reproducible; avoid in the
  verified path.

## Build on GB10

`Kokkos_ENABLE_CUDA=ON`, `Kokkos_ARCH_...` for the GB10 GPU (check the
Kokkos release notes for the Blackwell `cc 12.1` arch flag) and the Arm CPU;
`Kokkos_ENABLE_OPENMP=ON` for the host space. With nvcc use
`Kokkos_ENABLE_CUDA_LAMBDA=ON` (the default in recent releases) and the
`nvcc_wrapper` or `nvc++` as documented. Build a `Serial`/`OpenMP`-only
variant too: the unit tests run there under sanitizers.

## Tools

Kokkos Tools (`kp_kernel_timer`, `space-time-stack`) through
`KOKKOS_TOOLS_LIBS`; `nsys` shows Kokkos kernel labels via NVTX with the
`nvtx-connector` (`node-performance`).

## Sources

Kokkos documentation (kokkos.org, kokkos-core-wiki), kokkos-tutorials
(Apache-2.0 WITH LLVM-exception); Trott et al., "Kokkos 3: Programming
Model Extensions for the Exascale Era", IEEE TPDS 2022.
