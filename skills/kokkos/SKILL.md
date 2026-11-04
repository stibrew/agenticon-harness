---
name: kokkos
description: Kokkos for performance-portable C++ in ICON (a port of any component, or new C++ code called from Fortran) - choosing it over OpenACC/OpenMP/stdpar, Views and layouts over Fortran memory, unmanaged Views and mirrors, execution spaces and instances (sharing the OpenACC stream), RangePolicy/MDRangePolicy/TeamPolicy, reducers and reproducibility, what a kernel body may contain, initialization, building and consuming Kokkos with CMake (GB10 arch flags), debugging and Kokkos Tools. Use before writing or reviewing any Kokkos:: code, and when choosing the parallel model of C++ code.
---

# kokkos

Rules follow the Kokkos Programming Guide and API reference
(kokkos.org/kokkos-core-wiki) and the kokkos-tutorials. Where ICON needs
something the guide leaves open (Fortran memory, OpenACC interop,
bit-reproducibility), this skill says so.

Kokkos is not installed on this machine. Using it needs the human: an
installed release found with `find_package`, or a pinned release inside
the C++ project (git submodule or `FetchContent` with `URL_HASH`). Decide
the parallel model once, write it in `log.md` as `[decision]`, and do not
mix models per kernel.

## Choosing the model

| Model | For | Against |
|---|---|---|
| OpenACC in C++ (nvc++) | closest to OpenACC Fortran, directive by directive | NVIDIA-only in practice |
| OpenMP target (nvc++ `-mp=gpu`) | standard, several compilers | offload maturity varies; reductions and async differ |
| Kokkos | one source for CUDA, HIP, SYCL, OpenMP, Serial; testable on CPU | extra dependency; layout and launch decisions move into C++ |
| `std::execution::par` (stdpar) | no annotations | no control over data placement or async |

For a port verified kernel by kernel against OpenACC Fortran, OpenACC or
OpenMP target keeps the diff smallest. Pick Kokkos when portability beyond
NVIDIA is a stated goal (`solve.json`), or when the C++ code base the work
joins already uses it.

## Project conventions first

- One types header defines the View aliases (`View2D<T>`, `View3D<T>`,
  their strided and unmanaged variants), the memory and execution spaces,
  `wp`. Check it before defining a new View type; never spell
  `Kokkos::View<double***, ...>` in kernels.
- If the code base wraps launches (loop helpers that pick the parallel
  dimension per backend, a fence/fetch helper, a scratch pool, timers),
  use the wrappers, not raw `parallel_for`/`fence`. They encode decisions
  (which dimension is parallel, which stream) the kernel must not
  re-decide.

## Initialization

- `Kokkos::ScopeGuard guard(argc, argv);` (or `initialize`/`finalize`) in
  `main`, after `MPI_Init`, so device selection can follow the rank
  (`--kokkos-map-device-id-by=mpi_rank`). Inside an ICON executable the
  bridge initializes Kokkos once; components never call `initialize`.
- Every View is destroyed before `finalize`. A View at namespace scope or
  in a `static` outlives it: hold Views in objects owned by the driver.
- Settings through `--kokkos-*` arguments, `KOKKOS_*` environment
  variables or `Kokkos::InitializationSettings`;
  `--kokkos-print-configuration` (or `Kokkos::print_configuration`) goes
  into the run log.
- Only one host thread drives Kokkos.

## Views and memory

- A View is a reference-counted handle: copy it by value into kernels;
  allocation and reference counting are switched off inside parallel
  regions. Allocate at setup, never in a kernel or a time-step loop.
- Label every View (`View3D<wp>("vn", ...)`); the labels appear in
  errors, bounds-check messages and Kokkos Tools.
- **Layout.** Kokkos' default layout depends on the execution space
  (LayoutLeft on CUDA/HIP, LayoutRight on host), chosen so that the
  leftmost index is the parallel one. Use the default for Views Kokkos
  allocates and that nothing outside Kokkos reads. A View over Fortran
  memory states its layout, because the bytes are column-major whatever
  the backend. Either `LayoutLeft` with Fortran index order `(jc, jk, jb)`
  or `LayoutRight` with reversed order `(jb, jk, jc)` describes the same
  bytes; the code base picks one in its types header and every kernel
  follows it.
- **Fortran memory.** Wrap contiguous Fortran arrays passed through
  `ISO_C_BINDING` in unmanaged Views (`MemoryTraits<Unmanaged>`, or the
  pointer constructor): no copy, no deallocation. The pointer lives in the
  memory space of the default execution space, so on GPU the Fortran side
  passes the device address (`!$ACC HOST_DATA USE_DEVICE(...)` around the
  call). Pass the shape explicitly unless the domain context already holds
  it. Non-contiguous Fortran sections (`x(:,1,:)`) are copied on the
  Fortran side or not passed.
- **Mirrors.** `create_mirror_view` allocates only if the View is not
  host-accessible; `create_mirror_view_and_copy(space, v)` combines
  allocate and copy. `create_mirror` always allocates. Kokkos never copies
  behind your back: every transfer is an explicit `deep_copy`.
- **deep_copy.** The two-argument form fences around the copy. The form
  with an execution space instance (`deep_copy(exec, dst, src)`) is
  asynchronous in that instance's order; fence the instance before the
  host touches the data. Both sides need the same shape and layout.
- `SharedSpace` (unified memory, real on GB10) exists. Use explicit spaces
  and mirrors anyway so the code is correct on a discrete GPU; check
  access with `Kokkos::SpaceAccessibility`.
- `view_alloc(WithoutInitializing, "label")` for buffers that are fully
  overwritten before being read; it skips the zero-fill kernel.
- **Subviews.** `subview(v, jb, ALL, ALL)` on the slowest index stays
  contiguous; slicing a faster index yields a strided View
  (`LayoutStride`), fine for loops over the remaining contiguous indices,
  slow otherwise. Make subviews outside kernels, never in inner loops.
- **Memory traits at the call site.** Apply `RandomAccess`, `Restrict`,
  `Atomic` where a kernel takes the View (`View<const wp*,
  MemoryTraits<RandomAccess>> x_ra = x;`), not in the stored type.
- **Temporaries.** Workspace Views allocated once and reused (or the code
  base's scratch pool); per-team temporaries in team scratch.

## Kernels

- Name every kernel: the first argument of `parallel_for`/`_reduce`/
  `_scan`, after the routine it implements (`"module::routine"` for a
  port). Names show in profilers and Kokkos Tools.
- Pass the execution space and index type through the policy
  (`RangePolicy<ExecSpace, IndexType<int>>(exec, begin, end)`); a bare
  integer count means the default space from 0. Convert 1-based Fortran
  bounds to 0-based half-open ranges once, in one tested function.
- **Lambda or functor.** `KOKKOS_LAMBDA` for short bodies; a functor (a
  struct with a `const` `KOKKOS_INLINE_FUNCTION operator()`) for bodies
  worth a unit test, or several kernels in one class distinguished by tag
  types. Capture by value only. Inside a member function, `KOKKOS_LAMBDA`
  captures `this` as a host pointer: copy the members into local Views
  first or use `KOKKOS_CLASS_LAMBDA` (captures `*this` by value).
- **Policies.** `RangePolicy` for 1D; `MDRangePolicy<Rank<N>>` for tightly
  nested loops (set the tile only after measuring); `TeamPolicy` for
  hierarchical loops (block -> level -> cell, column solvers): team size
  `Kokkos::AUTO`, `TeamThreadRange` over the outer, `ThreadVectorRange`
  (or `TeamVectorRange`) over the inner loop. Only the outer team loop has
  an implicit barrier; call `team.team_barrier()` between dependent inner
  loops. Use `single(PerTeam(team), ...)` for work done once per team.
  Team scratch: `set_scratch_size(level, PerTeam(bytes))`, level 0 a few
  tens of KB, Views of `ScratchMemorySpace` with `Unmanaged`.
- Which index is parallel decides speed: on GPU the contiguous index
  (`jc`) across threads for coalescing; on CPU the slow index (blocks)
  across threads and the contiguous one vectorised. One loop structure
  rarely fits both; that is why code bases wrap loops.
- **Reductions.** Use the built-in reducers (`Sum`, `Prod`, `Min`, `Max`,
  `MinLoc`, `MaxLoc`, `MinMax`) or a custom reducer with `init`/`join`.
  Reducing into a scalar blocks until done; reducing into a View is
  asynchronous. Order is unspecified and changes with backend and team
  size: not bit-reproducible. For a verified result, write per-block
  partial sums into a View and sum them in block order on the host, as
  ICON's `global_sum_array` does.
- `parallel_scan`: write the output only when `final` is true; for an
  exclusive scan update the accumulator after writing.
- `Kokkos::atomic_add` on floating point: not reproducible; keep atomics
  out of verified paths or reduce in a fixed order instead.

### What a kernel body may contain

The body may run on a GPU. It must not:

- call `std::` functions or use `std::` containers (`std::vector`,
  `std::cout`, `std::sort`); use `Kokkos::` math (`Kokkos::fmax`,
  `Kokkos::pow`, `Kokkos::sqrt`), `Kokkos::Array`, `Kokkos::printf` for
  debugging, `Kokkos::numbers` for constants;
- recurse (the device stack is small);
- capture raw pointers, references or host objects; only Views, scalars
  and trivially copyable structs of those;
- create, resize or copy-assign Views beyond copying the handle;
- allocate, throw, do I/O, call virtual functions, or take locks;
- fence or wait (`fence` inside a parallel region is an error);
- branch on "am I on the CPU". If the same function runs on host and
  device, mark it `KOKKOS_FUNCTION` and keep it backend-agnostic; a
  backend switch inside a kernel means the design is wrong.

## Asynchrony and execution space instances

- Every dispatch is asynchronous and may return before the work is done.
  Fence before the host reads results, before a timer stops, before a
  View is freed, and before MPI uses a device buffer.
- Prefer `exec.fence()` on the instance you launched on over the global
  `Kokkos::fence()`; the global fence waits for everything.
- Instances order work like streams or OpenACC async queues: work on one
  instance runs in order, different instances are unordered.
  `partition_space` splits one instance into several.
- **OpenACC interop.** Build the default instance on the stream of the
  OpenACC queue the Fortran uses
  (`Kokkos::Cuda(static_cast<cudaStream_t>(acc_get_cuda_stream(1)))` for
  `ASYNC(1)`). Fortran and C++ kernels then stay in one ordered queue and
  no `!$ACC WAIT` or fence is needed between them; a kernel on any other
  instance needs both.
- Write generic code against `ExecutionSpace`/`MemorySpace` template
  parameters or `DefaultExecutionSpace`/`DefaultHostExecutionSpace`; never
  name `Kokkos::Cuda` outside the bridge.

## Build and consume

- Requirements: Kokkos 5.x needs C++20 (GCC >= 10.4, Clang >= 14, NVCC
  >= 12.2, NVC++ >= 22.3); 4.x needs C++17. Pin the release and record it.
- Consume through CMake: `find_package(Kokkos 5.1 REQUIRED CONFIG)` with
  `Kokkos_ROOT`, or `add_subdirectory`/`FetchContent` of the pinned
  release; then `target_link_libraries(lib PRIVATE Kokkos::kokkos)`. The
  target carries the flags; do not copy Kokkos' flags by hand. A cache
  file per machine (`cmake -C caches/<machine>.cmake`) keeps the
  configuration reproducible and is what CI uses.
- One device backend and one host backend per build: `Kokkos_ENABLE_CUDA`
  (or `HIP`, `SYCL`) plus `Kokkos_ENABLE_OPENMP` or `Serial`.
- GB10 (DGX Spark): `Kokkos_ARCH_BLACKWELL121` (cc 12.1, Kokkos >= 5.1).
  The CPU cores are Cortex-X925/A725, not Neoverse V2, so
  `Kokkos_ARCH_ARMV9_GRACE` does not describe them; use
  `Kokkos_ARCH_NATIVE` when building on the machine.
- CUDA with nvcc: `nvcc_wrapper` as `CMAKE_CXX_COMPILER`, or
  `Kokkos_ENABLE_COMPILE_AS_CMAKE_LANGUAGE=ON`. `Kokkos_ENABLE_CUDA_LAMBDA`
  is always on since 4.0; do not set it. Relocatable device code
  (`Kokkos_ENABLE_CUDA_RELOCATABLE_DEVICE_CODE`) only for static libraries
  that need it.
- Leave `Kokkos_ENABLE_DEPRECATED_CODE_*` off for new code and keep
  `Kokkos_ENABLE_DEPRECATION_WARNINGS` on; with warnings as errors a
  deprecated call fails the build, as it should.
- Keep a host-only build (`Serial` or `OpenMP`): unit tests and sanitizers
  run there. The debug build adds `Kokkos_ENABLE_DEBUG=ON` and
  `Kokkos_ENABLE_DEBUG_BOUNDS_CHECK=ON` (slow; fences after every kernel
  on GPU).

## Profiling and debugging

- Kokkos Tools load at run time: `--kokkos-tools-libs=<lib>` or
  `KOKKOS_TOOLS_LIBS`. `kp_kernel_timer` and `space-time-stack` for a
  first look, `nvtx-connector` to see kernel names and regions in `nsys`
  (`node-performance`), `kp_kernel_logger` to trace launches.
- Mark phases with `Kokkos::Profiling::ScopedRegion region("name");`.
- Timers around kernels fence first (a GPU kernel returns at once);
  construct timers outside parallel regions, start and stop them outside
  kernel bodies.

## Sources

Kokkos Programming Guide and API reference (kokkos.org/kokkos-core-wiki:
Machine Model, View, Parallel Dispatch, Hierarchical Parallelism,
Initialization, Execution Spaces, Configuration Guide, Requirements,
Integrating Kokkos into your CMake project), kokkos-tutorials, Kokkos
Tools (all Apache-2.0 WITH LLVM-exception); Trott et al., "Kokkos 3:
Programming Model Extensions for the Exascale Era", IEEE TPDS 2022; the
ICON C++/Kokkos contribution guide (layout over Fortran memory, OpenACC
stream sharing, kernel body rules).
