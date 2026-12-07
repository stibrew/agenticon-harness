---
name: modern-cpp
description: Effective modern C++ (C++20) for ICON - a port of any Fortran component or new C++ code called from Fortran - goals in order (readability, correctness, performance portability), Google style with clang-format/clang-tidy, component layout and CMake, Doxygen docs, GoogleTest, types and ownership, views on Fortran-layout arrays, the Fortran/C++ bridge, no hidden allocation in kernels, floating-point rules that keep results identical to Fortran, undefined behaviour to avoid, the quality gate; with a C++23 standard reference. Use before writing, reviewing or building any C++ (.cpp, .hpp, .ipp, .cu) or CMake.
---

# modern-cpp

C++ in ICON is judged on, in this order:

1. **Readability.** Simple, clear code over clever code. The C++ Core
   Guidelines are the design reference.
2. **Correctness.** Unit tests are mandatory; for a port, the same numbers
   as the Fortran.
3. **Performance portability.** Fast on every target (CPU and GPU), and
   for code that replaces Fortran, comparable to the Fortran on each.

`programming-style-guide` covers the harness's own Python and shell; `kokkos` covers
Kokkos-specific rules.

## Style and formatting

- Google C++ Style Guide, with the project's adaptations. `clang-format`
  (a `.clang-format` based on Google in the C++ project root) and
  `clang-tidy` (`.clang-tidy`) run as `pre-commit` hooks and again in CI;
  a change that fails either is not done.
- Names: `snake_case` functions and variables, `CamelCase` types,
  `kConstant` or the project's convention for constants; the project's
  existing names win.
- Do not reformat code you did not change.

## Language level and toolchain

- C++20 (`std::span`, concepts, `constexpr` where it fits, designated
  initialisers). `std::mdspan` is C++23: use the toolchain's if available,
  else the Kokkos reference implementation, behind one alias header. In a
  Kokkos code base, `Kokkos::View` takes its place (`kokkos`).
- Compilers: every compiler stack the project supports (typically GCC,
  `nvc++`, and the vendor compiler of each target machine) must build the
  code. `-Wall -Wextra -Wpedantic -Werror` (or the equivalent) is the
  gate; the build recipes treat warnings as errors.

## Project layout and CMake

- One directory per component, holding its `CMakeLists.txt`, headers
  (`.hpp`), template implementations (`.ipp`, included at the end of their
  header), sources (`.cpp`), tests (`<name>_test.cpp`) and design notes
  (`docs/*.md`). The root `CMakeLists.txt` adds it with
  `add_subdirectory(<component>)`.
- Shared conventions live in shared headers (array and View types, kinds,
  index ranges, constants). Check them before defining a new type.
- Include paths are explicit, relative to the project root
  (`#include "common/types.hpp"`), so a reader knows where a name comes
  from.
- CMake >= 3.24, targets not variables: `target_compile_features(cxx_std_20)`,
  `target_compile_options`, `target_link_libraries`. A library target per
  component, a test executable per component registered with `ctest`.
- The C++ project builds on its own as well as inside ICON, so unit tests
  run without a full model build. A CMake cache file per machine and
  compiler (`cmake -C cmake/caches/<machine>_<compiler>.cmake -B build -S
  .`) or presets (`release`, `debug`, `asan`) pin the configuration; CI
  uses the same files.
- Dependencies (Kokkos, GoogleTest) come from the system when present,
  else from a pinned submodule or `FetchContent` with a hash.

## Design rules

1. **For a port, one function per Fortran procedure** that is a unit of
   physics, the same name in snake_case, the Fortran `module::procedure`
   in a comment above it (the port map checks this), the same arguments in
   the same roles.
2. **Types say what things are.** `using wp = double;` (and `vp`) in one
   header, mirroring `mo_kind`. Strong types (small structs) for indices
   that must not be mixed: cell, edge, vertex, block, level. No raw `int`
   that could be any of them in public interfaces.
3. **Data and views.** Fields own memory in one place (a state struct, a
   RAII device allocation, or a View); kernels take non-owning views
   (`std::mdspan`/`std::span`, or `Kokkos::View`). No `new`/`delete`, no
   owning raw pointers. `const` views for inputs.
4. **Slicing.** A slice on the slowest index is contiguous; a slice on a
   faster one is strided and slow for loops over the strided index. Make
   slices outside kernels.
5. **No allocation, I/O, exceptions, recursion or virtual calls inside
   kernels.** Temporaries are preallocated work arrays (or a scratch pool
   the project provides), allocated once, not per call. A kernel that may
   run on a GPU follows the body rules in `kokkos` (no `std::` functions
   or containers, portable math, no captured host pointers).
6. **Errors**: configuration and setup errors throw (with the routine
   name, like ICON's `finish`); kernels do not fail. Check MPI and CUDA
   return codes in the wrapper layer.
7. **Immutability and purity**: `const` by default, `constexpr` constants
   copied with the Fortran's exact literal and derived the same way
   (`grav = 9.80665_wp`; `rgrav = 1._wp/grav` becomes `1.0 / grav`, not
   `0.10197`), `[[nodiscard]]` on functions whose result must be used,
   `noexcept` on moves and kernels.
8. **Rule of zero.** Classes hold RAII members and declare no special
   members; a class that must manage a resource gets all five, with moves
   `noexcept`.
9. **Headers**: include what you use; no `using namespace` in headers;
   everything in the project namespace (`icon::<component>`); internal
   linkage (anonymous namespace) for file-local helpers.
10. **Templates only when two real instantiations exist** (`float` and
    `double`, host and device spaces). No metaprogramming for its own
    sake.
11. **No backend switches in physics code.** An `if (on_cpu)` in a kernel
    means the abstraction is wrong; the parallel dimension and the launch
    belong to the loop layer, not the physics.

## Calling C++ from Fortran

- One bridge layer holds the `extern "C"` entry points and their Fortran
  `ISO_C_BINDING` interfaces; physics code never sees Fortran types.
- Contiguous arrays cross as raw pointers plus their shape (unless the
  domain context already knows it) and are wrapped in non-owning views:
  no copy, and C++ never frees them. The pointer is in the memory the
  default execution space uses: on GPU the Fortran passes the device
  address (`!$ACC HOST_DATA USE_DEVICE`).
- Derived types (`t_patch`, namelist state) do not cross the interface.
  The C++ side rebuilds only the fields it needs, once, through a
  documented accessor; a missing field is added there, not passed ad hoc.
- On GPU, C++ kernels run on the same stream as the Fortran's OpenACC
  queue, so neither side waits for the other (`kokkos`, `openacc`).

## Floating point: same numbers as the Fortran

- Same operation order where it changes results: `a*b + c*d` is not
  `c*d + a*b` under FMA contraction. Port the expression as written.
- Same contraction policy on both builds (`-ffp-contract=fast|off` for
  g++, `-Mfma`/`-Mnofma` for nvc++/nvfortran). No `-ffast-math`, `-Ofast`,
  `-fassociative-math`, `-Mfprelaxed` unless the reference uses the same.
- Fortran `SIGN`, `MODULO`, `NINT`, `**` have exact C++ equivalents only
  with care (`fortran` skill); put them in one `fortran_intrinsics.hpp`
  with unit tests.
- Integer overflow is UB in C++; index arithmetic on large grids uses
  `std::int64_t` where `nproma * nblks * nlev` may exceed 2^31.

## Undefined behaviour to watch

Signed overflow; out-of-bounds access (the debug preset enables
`_GLIBCXX_ASSERTIONS` and View/mdspan bounds checks); data races (two
threads, one non-atomic write); strict aliasing (no `reinterpret_cast`
between `float*` and `int*`; use `std::bit_cast`); use of moved-from or
dangling views (a `span` outliving its vector); uninitialised reads
(sanitizers plus `-ftrivial-auto-var-init=pattern` in debug).

## Documentation

- Public functions and interfaces get Doxygen comments (`///`): what it
  computes, units, array shapes and index order, preconditions. Private
  helpers only when the code cannot say it.
- Put the comment where the reader looks: with the implementation (`.cpp`
  or `.ipp`) when the header is only a declaration list; design and usage
  that span files go into `docs/*.md` in the component directory.
- The comment policy in `programming-style-guide` applies: no narration, no change
  history.

## Tests

- Unit tests with GoogleTest (system package, or fetched by CMake), one
  test file per component, every public function covered; for a port,
  from kernel savepoints (`programming-style-guide`).
- Code called from ICON also gets an integration test inside the model
  that compares the C++ result with the Fortran reference implementation
  (ICON's testbed or a full experiment), run in CI.
- Timers: defined at namespace scope, never constructed in a parallel
  region; started and stopped outside kernel bodies; a timer around a GPU
  kernel synchronises first, or it measures the launch only.

## Quality gate

g++ `-Werror` build; `clang-tidy` with `bugprone-*`, `cppcoreguidelines-*`,
`modernize-*`, `performance-*`, `readability-*` (documented exceptions in
`.clang-tidy`, not inline `NOLINT`s without a reason); `clang-format
--dry-run --Werror`; the unit tests; the tests again under
`-fsanitize=address,undefined`; line coverage from `gcovr` above the floor.
Missing tools fail the gate; they are a needs-human item, not a reason to
drop a check.

## Review checklist

- Is it the simplest code that does the job? Would a reader without
  context follow it?
- For a port: does each function match its Fortran procedure line by
  line, with bounds, order and constants unchanged? Is the Fortran name in
  a comment?
- Does it reuse the shared types and loop helpers instead of new ones?
- Any owning raw pointer, `new`, C-style cast, macro where a `constexpr`
  would do, unchecked return code, or narrowing conversion?
- Any allocation, exception, `std::` call or backend switch in a kernel?
- Memory safety: a size or index from a file, namelist or message used
  unchecked at the boundary, `int` index arithmetic that can pass 2^31,
  `strcpy`/`sprintf`/a non-constant format string, a view or span that
  outlives its Fortran allocation, an MPI receive buffer of assumed size?
  (`programming-style-guide` `references/security-review.md`)
- Are public interfaces documented with `///`, and is every new function
  covered by a unit test (and an integration test when ICON calls it)?
- Does it run with acceptable performance on every target, measured?

## Reference (load on demand)

`reference/iso-cpp-2023/` is a chaptered digest of the C++23 working draft
(CC BY 4.0, see `skills/LICENSE-claude-skills-hpc.txt`). Start at
`INDEX.md`; `chapters/ch01-general-principles-and-memory-model.md`
(UB taxonomy, data races), `ch05-classes-and-special-members.md`,
`ch07-templates-and-concepts.md`, `ch15-concurrency-and-coroutines.md`,
`ch16-numerics-time-io-strings.md` (floating point, `<cmath>`).

## Sources

Meyers, *Effective Modern C++* (items on type deduction, smart pointers,
move semantics, lambdas, `noexcept`); Stroustrup and Sutter, *C++ Core
Guidelines* (P, I, F, C, R, ES, Per, CP sections); Google C++ Style Guide;
ISO C++23 (N4950); cppreference.com; GoogleTest documentation; the ICON
C++/Kokkos contribution guide (goals, component layout, documentation,
tests, Fortran bridge, kernel rules, timers).
