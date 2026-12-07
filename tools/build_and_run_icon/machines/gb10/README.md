# GB10 (DGX Spark): NVHPC, GPU atmosphere and CPU ocean

`icon.machine: gb10`. The atmosphere on the GPU, the ocean on the CPU cores,
one OpenMPI job coupled through YAC, inside the NVHPC 25.9 container. Never
call these scripts yourself; `icon build`, `icon experiment` and `icon run`
wrap them (hard rule 2 in `AGENTS.md`).

```
profile.json             mkexp environment gb10_hybrid; builds gpu, cpu; legacy layout
configure                configure wrapper: `configure gpu` (OpenACC), `configure cpu`
env.sh                   MPI compilers, build directory tag nvhpc-<version>, jobs
mkexp/environments/      one node, one GPU, no scheduler: 1 atmosphere rank on
                         the GPU, 16 ocean ranks on the cores
legacy/                  the same for ICON older than cfff867f1d: environment,
                         run_gb10_hybrid.tmpl, mpmd-launch.sh
```

## Two run layouts

ICON cfff867f1d (2026-08-10, first in icon-2026.10) rewrote mkexp's
`DEFAULT.run.tmpl`. The new template reads `[jobs][run][[processes]]` (one
section per process, each with its `command` and `env`) and has no
hostfile-free MPMD path; the old one read `[[hybrid]]` and
`run_gb10_hybrid.tmpl`. `icon experiment` reads the checkout's template and
uses `legacy/` here and `experiments/legacy/` for the old one.

- New: `use_mpmd = false`, `use_wrappers = true`. The job line is OpenMPI's
  colon form, `<[MPI] command> -n 1 ./atmo.sh : -n 16 ./ocean.sh`, one
  wrapper script per process. The atmosphere gets 1 rank when `WITH_ATMO`,
  the ocean 16 when `WITH_OCEAN`.
- Legacy: `use_mpmd = true` through `legacy/mpmd-launch.sh`;
  `experiments/legacy/cpl_r2b4.config` writes through hiopy.

An ocean-only experiment runs on the CPU build. Generate it with
`icon experiment omip_r2b4 --build cpu`; otherwise `icon verify` applies the
GPU busy check to it and fails.

The Dockerfile for the container and the by-hand launcher live in ICON's
`config/docker/gb10/` on the branches that carry it, not here.

## Traps already walked into

Each one costs an hour to rediscover.

- **`-gpu=native` does not exist.** nvfortran 25.9 spells it `ccnative`; pin
  with `GPU_TARGET=cc121` when building without `--gpus all`.
- **`CUDA_HOME` must be the versioned directory** (`.../cuda/13.0`). The
  aggregate `cuda/` has no `targets/`, and the CMake-built externals fail
  with "Imported target CUDA::cudart includes non-existent path".
- **NetCDF-Fortran cannot come from apt.** `.mod` files are compiler-specific;
  the image builds it with nvfortran into `/opt/netcdf-fortran`.
- **A 64 MB `/dev/shm` fails as a segfault in `MPI_Init`**
  (`uct_mm_iface_t_init`), not as a full filesystem. The container needs
  `--shm-size=8g`; the mkexp environment sidesteps it with `UCX_TLS=self,sysv,...`.
  Check `df -h /dev/shm` first.
- **`INTERVAL` is also the checkpoint interval and has a floor of 2.5 hours**
  with `divdamp_order = 24`. A one-hour chunk aborts in `atm_crosscheck`
  before the first step; use three hours for a short test.
- **`DEFAULT.config` output lists ask for variables that are not allocated**
  (`no source variable: tauu_sso`). `EXP_OPTIONS = output/coupled_test` is the
  tested combination.
- **`DEFAULT.config` nests the experiment directory when `$USER` is a path
  component of the source path** (`USER=icon`, source under `/home/icon`):
  `MODEL_SUBDIR` splits `SRC_DIR` at `/$USER/`. The environment sets
  `EXP_SUBDIR = $EXP_ID`.
- **mkexp refuses an experiment id that has already run** ("you have tried to
  begin an experiment that had already been started"): its `scripts/*.date`
  stays behind. Pass a new `EXP_ID=...` to `icon experiment`.
- **Submodule URLs are ssh by default.** The container has no key; the script
  rewrites `git@gitlab.dkrz.de:` to https.
- **setuptools links with gcc's flags** (`-fwrapv`), which nvc refuses. The
  wrapper and `env.sh` export `LDSHARED="<mpicc> -shared"`.
- **Building with all cores can swap a 128 GB Spark.** `env.sh` defaults
  the jobs to half the cores; OpenACC compilation with `--enable-pgi-inlib` compiles each file
  twice.
- **Unified memory** (`UNIFIED_MEM=1`, `icon build --unified-mem`) can make
  an OpenACC port run and can cost performance. Get it working with it, then
  measure without.
- **A job can run correctly and entirely on the CPU.** `cuobjdump --list-elf
  <gpu build>/bin/icon` must list device code, and `icon verify` checks the
  GPU busy fraction.

## Last known-good state

These runs predate harness 0.12.0: they used the inlined coupled config
and two separate wrappers. The config on `EXP_TYPE = AES/coupled-R02B04L90`
and the merged `configure` have not run on the machine yet.

Source `icon-2026.10-9-g4462f85df1`, NVHPC 25.9, new layout:
`cpl_r2b4_gb10` ran three simulated hours (run
`cpl_r2b4_gb10-20261105T062014Z`, GPU busy 0.82, atmosphere timer total
88.0 s) and `omip_r2b4_gb10` ten days on 16 CPU ranks (run
`omip_r2b4_gb10_h061c-20261105T062755Z`, ocean timer total 20.0 s). Both
pass `icon verify` without a reference. The build skips `externals/ppm`,
which this version no longer has.

Legacy layout:

Source `icon-2026.04-150-g06536eb7`, NVHPC 25.9, CUDA 13.0: `cpl_r2b4_gb10`
ran three simulated hours from 2014-01-20 with 91 to 95% GPU utilisation,
with ICON netCDF output (1 atm + 16 oce ranks) and with hiopy (1 atm + 14 oce
+ 2 workers). Not exercised: dedicated I/O ranks, healpix output, s3 storage,
runs longer than one chunk.
