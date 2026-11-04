---
name: mpi
description: MPI for ICON and its C++ port - how ICON wraps MPI (mo_mpi, mo_sync sync_patch_array, exchange_data, global_sum_array, l_fast_sum), halo exchange and decomposition, deadlock-free point-to-point, reproducible reductions, GPU-aware MPI with HPC-X on GB10, and the MPI 5.0 standard reference. Use before writing or reviewing any MPI call or halo/reduction code, and when a run hangs or differs with the number of ranks.
---

# mpi

On this machine ICON usually runs one or a few ranks (one GPU, 20 cores),
but the port must keep the multi-rank code paths: the reference is
multi-node code, and a decomposition change is the cheapest held-out test
(`port-verification`).

## How ICON does it

- **Never raw MPI in model code.** `mo_mpi` wraps the library (`p_send`,
  `p_recv`, `p_bcast`, `p_sum`, `p_max`, `p_barrier`, communicators
  `p_comm_work`, `p_comm_glob`, `my_process_is_stdio()`). Model code calls
  `mo_sync`: `sync_patch_array(SYNC_C|SYNC_E|SYNC_V, patch, field,
  lacc=...)`, `sync_patch_array_mult` (several fields in one message),
  `global_sum_array`, `global_max`. The port keeps this layering: one
  communication module, kernels free of MPI.
- **Halo**: each rank owns its domain plus `n_ghost_rows` halo rows
  (`parallel_nml`). After a kernel writes a field that a neighbour reads in
  the halo, a `sync_patch_array` must follow before the next read. A missing
  sync shows as a difference along partition boundaries that grows with rank
  count; a redundant one costs time. Index ranges (`in_domain`, `all`,
  `owned`) decide whether a loop also writes halo points.
- **Exchange patterns** (`mo_communication`, `t_comm_pattern`) are built once
  at setup from the decomposition; `exchange_data` packs, sends with
  non-blocking point-to-point, unpacks. With `lacc=.true.` buffers live on the
  GPU (GPU-aware MPI) or are staged through the host.
- **Reductions**: `global_sum_array` with `l_fast_sum = .false.` uses an
  order-insensitive sum (`order_insensit_sum_dp`), so the result does not
  depend on the number of ranks. `l_fast_sum = .true.` uses `MPI_Allreduce`,
  whose summation order depends on the decomposition and the library. The
  port must use the same mode as the reference namelist.

## Rules (from the standard and from experience)

- Deadlock: two ranks that both `MPI_Send` large messages to each other
  deadlock once the message exceeds the eager limit. Use `MPI_Sendrecv`, or
  `MPI_Irecv` first, then `MPI_Isend`, then `MPI_Waitall`.
- Every non-blocking request is completed (`Wait`/`Test`) before its buffer
  is reused or freed. In C++ do not let a `std::vector` buffer reallocate
  while a request is pending.
- Collectives are called by every rank of the communicator in the same
  order; a collective inside a rank-dependent branch hangs.
- A library (the port's communication layer) uses its own communicator
  (`MPI_Comm_dup`) so its tags never collide with the caller's.
- `MPI_Allreduce` results are not reproducible across rank counts. For
  bit-reproducible sums: gather in a fixed order, use an order-insensitive
  algorithm (integer or double-double accumulation, as ICON does), or sum
  per fixed block then reduce in a fixed order.
- Initialise with `MPI_Init_thread` and check the provided level when
  threads call MPI.
- C++: use the C API directly (the C++ bindings were removed in MPI 3.0),
  wrapped in small RAII types (communicator, request set, datatype) in one
  module. Check every return code or set `MPI_ERRORS_ARE_FATAL` explicitly.

## On this machine

- MPI is HPC-X/Open MPI from the NVIDIA HPC SDK (`mpicxx`, `mpif90` under
  `/opt/nvidia/hpc_sdk/.../comm_libs/mpi`). GPU-aware (CUDA) support lets
  device pointers go into MPI calls; on GB10, with unified memory, host
  pointers to device-touched memory also work but may migrate pages.
- Runs launch only through `tools/bin/icon run` (hard rule 2), which sets
  ranks and binding. Do not call `mpirun` yourself.
- Ranks share one GPU here: more than one rank per GPU needs MPS or
  time-slicing and is a performance experiment, not the default.

## Debugging

- Hang: which collective or wait? Rerun with fewer steps and a timer per
  exchange; check that every rank reaches the same collective.
- Result depends on the rank count: a missing halo sync, a non-reproducible
  reduction, or a loop over `all` instead of `in_domain`. Compare a 1-rank
  and a 2-rank run field by field (`icon compare`) and look where the
  difference is: on partition boundaries means halo.

## Reference (load on demand)

`reference/mpi-5.0/` is a chaptered digest of the MPI 5.0 standard (CC BY
4.0, see `skills/LICENSE-claude-skills-hpc.txt`). Start at `INDEX.md`;
`chapters/ch03-point-to-point.md` (modes, ordering, progress),
`ch06-collective.md`, `ch05-datatypes.md` (subarrays for halos),
`ch08-topologies.md` (neighbourhood collectives), `ch12-one-sided.md`.

## Sources

MPI Forum, MPI 5.0 standard; Gropp, Lusk, Skjellum, *Using MPI* and *Using
Advanced MPI*; ICON `src/parallel_infrastructure`.
