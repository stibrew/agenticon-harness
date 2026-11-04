---
name: modern-cpp
description: Effective modern C++ (C++20) for the ICON ocean port - project layout and CMake, types and ownership, mdspan views on Fortran-layout arrays, const and noexcept, RAII, no hidden allocation in kernels, floating-point rules that keep results identical to Fortran, undefined behaviour to avoid, warnings/sanitizers/clang-tidy, and unit tests; with a C++23 standard reference. Use before writing, reviewing or building any C++ (.cpp, .hpp, .cu) or CMake for the port.
---

# modern-cpp

The port is judged on two axes: the same numbers as the Fortran
(`port-verification`) and code a reviewer can trust. This skill is the
second; `code-style` covers the harness's own Python.

## Language level and toolchain

- C++20 (`std::span`, concepts, `constexpr` everywhere it fits, designated
  initialisers). `std::mdspan` is C++23: use it from the toolchain if
  available, else the Kokkos reference implementation (header-only), behind
  one alias header so it can be swapped.
- Build with CMake (>= 3.24), targets not variables:
  `target_compile_features(cxx_std_20)`, `target_compile_options`,
  `target_link_libraries`. One library target for the ocean core, one per
  test executable, `ctest` registration. Presets for `release`, `debug`,
  `asan`, `werror`.
- Compilers: `nvc++` (GPU, OpenACC/OpenMP/stdpar) and `g++` 13 (CPU,
  sanitizers, warnings). Code must build with both; `-Wall -Wextra
  -Wpedantic -Werror` on g++ is the gate (`icon quality`).

## Design rules

1. **One function per Fortran procedure** that is a unit of physics, same
   name in snake_case, the Fortran `module::procedure` in a comment above
   it (the port map checks this). Same arguments in the same roles.
2. **Types say what things are.** `using wp = double;` (and `vp`) in one
   header, mirroring `mo_kind`. Strong types (small structs) for indices
   that must not be mixed: cell, edge, vertex, block, level. No raw
   `int` that could be any of them in public interfaces.
3. **Data and views.** Fields own memory in one place (a state struct with
   `std::vector` or a device allocation behind RAII); kernels take
   non-owning views (`std::mdspan<wp, std::dextents<int,3>,
   std::layout_left>` for `(nproma, nlev, nblks)`, or `std::span`). No
   `new`/`delete`, no owning raw pointers. `const` views for inputs.
4. **No allocation, I/O, exceptions or virtual calls inside kernels.**
   Temporaries are preallocated work arrays, as in the Fortran (`z_*`
   automatic arrays become members of a workspace struct, allocated once).
5. **Errors**: configuration and setup errors throw (with the routine name,
   like ICON's `finish`); kernels do not fail. Check MPI and CUDA return
   codes in the wrapper layer.
6. **Immutability and purity**: `const` by default, `constexpr` constants
   copied with the Fortran's exact literal and derived the same way
   (`grav = 9.80665_wp` in `mo_granules_phys`; `rgrav = 1._wp/grav` in
   `mo_physical_constants` becomes `1.0 / grav`, not `0.10197`), `[[nodiscard]]` on
   functions whose result must be used, `noexcept` on moves and kernels.
7. **Rule of zero.** Classes hold RAII members and declare no special
   members; a class that must manage a resource gets all five, with moves
   `noexcept`.
8. **Headers**: include what you use; no `using namespace` in headers;
   everything in `namespace icon::ocean`; internal linkage
   (anonymous namespace) for file-local helpers.
9. **Templates only when two real instantiations exist** (e.g. `float` and
   `double`, host and device spaces). No metaprogramming for its own sake.

## Floating point: same numbers as the Fortran

- Same operation order where it changes results: `a*b + c*d` is not
  `c*d + a*b` under FMA contraction. Port the expression as written.
- Same contraction policy on both builds (`-ffp-contract=fast|off` for
  g++, `-Mfma`/`-Mnofma` for nvc++/nvfortran). No `-ffast-math`,
  `-Ofast`, `-fassociative-math`, `-Mfprelaxed` unless the reference uses
  the same.
- Fortran `SIGN`, `MODULO`, `NINT`, `**` have exact C++ equivalents only
  with care (`fortran` skill); put them in one `fortran_intrinsics.hpp`
  with unit tests.
- Integer overflow is UB in C++; index arithmetic on large grids uses
  `std::int64_t` where `nproma * nblks * nlev` may exceed 2^31.

## Undefined behaviour to watch

Signed overflow; out-of-bounds access (the debug preset enables
`_GLIBCXX_ASSERTIONS` and mdspan bounds checks); data races (two threads,
one non-atomic write); strict aliasing (no `reinterpret_cast` between
`float*` and `int*`; use `std::bit_cast`); use of moved-from or dangling
views (a `span` outliving its vector); uninitialised reads (sanitizers
plus `-ftrivial-auto-var-init=pattern` in debug).

## Quality gate (`icon quality`)

g++ `-Werror` build; `clang-tidy` with `bugprone-*`, `cppcoreguidelines-*`,
`modernize-*`, `performance-*`, `readability-*` (documented exceptions in
`.clang-tidy`, not inline `NOLINT`s without a reason); `clang-format
--dry-run --Werror` (a `.clang-format` in the port repo); unit tests per
routine from savepoints (GoogleTest or Catch2 via CMake `FetchContent` or
the system package); the tests again under `-fsanitize=address,undefined`;
line coverage from `gcovr` above the floor. Missing tools fail the gate;
they are a needs-human item, not a reason to drop a check.

## Review checklist

- Does each function match its Fortran procedure line by line, with
  bounds, order and constants unchanged? Is the Fortran name in a comment?
- Any owning raw pointer, `new`, C-style cast, macro where a `constexpr`
  would do, unchecked return code, or narrowing conversion?
- Any allocation or exception path in a kernel?
- Is every new function covered by a savepoint test?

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
Guidelines* (P, I, F, C, R, ES, Per, CP sections); ISO C++23 (N4950);
cppreference.com.
