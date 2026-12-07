---
name: fortran
description: Reading and changing modern Fortran (2003-2018) as ICON writes it - modules, kinds, intents, array semantics, the nproma block layout, pointers and derived types, preprocessing, nvfortran/gfortran differences, and how to read a routine precisely enough to port it to C++. Use before reading Fortran for a port, editing any .f90/.F90/.incf file, or comparing Fortran and C++ semantics.
---

# fortran

The Fortran in `icon.source-dir` is the reference. For the port, every
semantic detail below decides whether the C++ is the same computation.

## Reading ICON Fortran

- **Kinds**: `wp` (`mo_kind`) is `REAL(8)` unless built with single
  precision (`__SINGLE_PRECISION`); `sp`, `dp`, `vp` (variable precision,
  can be 4 bytes with `__MIXED_PRECISION`), `i4`, `i8`. Port `wp` to a
  `using wp = double;` alias kept in one header; never hard-code `double`
  where the Fortran says `vp`. Check the build flags in
  `lab_record/builds/` for which kinds are active.
- **Layout**: fields are `(nproma, nlev, nblks)` or `(nproma, nblks)`:
  `jc` (cell in block, fastest), `jk` (level), `jb` (block, slowest).
  Loops run `DO jb = start_blk, end_blk; CALL get_index_range(subset, jb,
  start_index, end_index); DO jk...; DO jc = start_index, end_index`. The
  first and last block are partial: the index range, not `nproma`, is the
  bound. On GPU, ICON often uses `nproma` large and `nblks` 1.
- **Connectivity**: `patch%cells%edge_idx(jc, jb, n)` and `edge_blk` are
  separate index and block arrays; a neighbour is `(idx, blk)`.
- **Component-specific bounds**: components narrow the loop bounds with
  their own masks and level indices (the ocean's wet levels `dolic_c` and
  land-sea mask `lsm_c`; the atmosphere's `nflatlev`, `kstart_moist`,
  refinement-control ranges). The loop runs to those bounds, not to
  `nlev` or the full index range; read them from the routine, never
  assume.
- **Column-major, 1-based**: `a(i, j)` is contiguous in `i`. A C++ port with
  `std::mdspan` uses `layout_left` and keeps 1-based indices in the index
  lists, or converts once at the boundary, explicitly, with a test.
- **Array semantics**: `a(:) = b(:) + c(:)` evaluates the whole right side
  before assigning (no aliasing surprises); a hand-written C++ loop over
  overlapping arrays does not. `WHERE`, `MERGE` (evaluates both arguments),
  `SUM`, `MAXVAL`, `DOT_PRODUCT` have defined results but unspecified
  summation order; the compiler may vectorise them.
- **Intent and save**: `INTENT(out)` derived-type components with default
  initialisation are reset on entry; `INTENT(out)` arrays are undefined on
  entry. A local with an initialiser (`INTEGER :: n = 0`) is implicitly
  `SAVE`: it keeps its value across calls. Port it as a static/state member,
  not as a local.
- **Optional arguments**: `PRESENT(x)` branches are separate code paths; the
  port map and the tests must cover both.
- **Pointers**: `POINTER` components and `=>` alias; ICON uses them for
  time levels (`p_nh_state(jg)%prog(nnow(jg))%vn` in the atmosphere,
  `p_os%p_prog(nold(1))%h` in the ocean). The time-level indices
  (`nnow`/`nnew`, `nold`/`nnew`) swap each step: the port must swap the
  same way, not copy.
- **Integer arithmetic**: Fortran integer division truncates toward zero, as
  C++ does; `MOD` takes the sign of the first argument (C++ `%` too),
  `MODULO` the sign of the second (C++ needs a helper). `INT` truncates,
  `NINT` rounds half away from zero (`std::lround`), `FLOOR`/`CEILING` as in
  C++.
- **Intrinsics**: `SIGN(a, b)` is `std::copysign(a, b)`, including `-0.0`
  under nvfortran/gfortran defaults. `**` with integer exponent becomes
  repeated multiplication; with a real exponent `pow`. `EPSILON`, `TINY`,
  `HUGE` are `std::numeric_limits` members.
- **Preprocessing**: `.F90` goes through cpp: `#ifdef _OPENACC`,
  `__LVECTOR__`, `__SWAPDIM`, `HAVE_*`. Read the active branch for the
  build's flags (`icon build` records them), not the first branch.
  `#include "*.inc"`/`.incf` pull code into the routine.
- **Floating point**: nvfortran contracts `a*b+c` into an FMA on Arm by
  default (`-Mfma`); gfortran does with `-O2` on aarch64 too
  (`-ffp-contract=fast`). The C++ build must make the same choice
  (`-ffp-contract=fast` or `=off` on both), or bit-identical savepoints are
  impossible.

## Changing Fortran in ICON

- ICON's own style wins over generic style: `USE ..., ONLY:`; `IMPLICIT
  NONE`; `CHARACTER(*), PARAMETER :: routine = modname//':name'`; `finish()`
  from `mo_exception` for errors; `message()` for output; uppercase
  keywords; `&` continuation at line start as in the surrounding file.
- In the reference build, change Fortran only to add instrumentation for
  savepoints (behind a preprocessor flag that is off in the reference run),
  and record it. A change that alters results is a change to the reference.
- Commit in the ICON checkout before a run (`git` skill).

## Porting a routine

1. Read the routine and every routine it calls; list inputs, outputs, side
   effects (module variables, `SAVE`, I/O, `p_sum`/`sync_patch_array`).
2. Write down the loop nest with exact bounds (index ranges, component level bounds),
   the order of reductions, and every `IF` that depends on namelist values.
3. Port with the same names (Fortran name in a comment above the C++
   function) and the same loop order; then test it against savepoints
   captured from the Fortran.

## Compiler flags worth knowing

`nvfortran -Minfo=accel,vect,loop` (what the compiler did),
`-Mbounds` and `-g -traceback` (debug), `-Kieee`; gfortran
`-fcheck=all -ffpe-trap=invalid,zero,overflow -finit-real=snan` for a debug
reference that traps on NaN.

## Reference (load on demand)

`reference/fortran-2023-standard/` is a chaptered digest of the Fortran 2023
standard (CC BY 4.0, see `skills/LICENSE-claude-skills-hpc.txt`). Start at
its `INDEX.md`; read a chapter when a semantic question decides the port:
`ch10-expressions-assignment.md` (evaluation, aliasing), `ch15-procedures.md`
(argument association, `INTENT`, `OPTIONAL`, `PURE`/`ELEMENTAL`),
`ch16-intrinsic-procedures.md`, `ch17-exceptions-ieee.md`,
`ch18-c-interoperability.md` (`BIND(C)`, the boundary to C++),
`ch20-annex-a-processor-dependencies.md` (what the compiler may choose).

## Sources

Metcalf, Reid, Cohen, *Modern Fortran Explained* (2018); fortran-lang.org
best practices; ICON's `doc/` and coding conventions in the source tree.
