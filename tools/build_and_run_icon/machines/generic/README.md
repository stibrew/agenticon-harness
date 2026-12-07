# generic: Ubuntu 24.04, GCC and OpenMPI, CPU only

`icon.machine: generic`. Every component on the CPU cores, one OpenMPI job
coupled through YAC, with the compilers and libraries from apt. Fits a
container like:

```
FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential gfortran git python3 python3-venv python3-dev \
      libopenmpi-dev openmpi-bin libnetcdf-dev libnetcdff-dev libhdf5-dev \
      libeccodes-dev libfyaml-dev libxml2-dev libblas-dev liblapack-dev \
      pkg-config ca-certificates
ENV OMPI_MCA_rmaps_base_oversubscribe=1
```

with a non-root user (OpenMPI refuses to run as root without
`--allow-run-as-root`). Never call these scripts yourself; `icon build`,
`icon experiment` and `icon run` wrap them (hard rule 2 in `AGENTS.md`).

```
profile.json             mkexp environment generic_cpu; one build, cpu; no GPU
configure                configure wrapper (mpicc/mpicxx/mpif90, nc-config, nf-config)
env.sh                   build directory tag gcc-<version>, jobs = all cores
mkexp/environments/      one node, no scheduler, ranks from the core count
```

## Use

```
tools/bin/icon build                     # source, venv, cpu, yac, hiopy
tools/bin/icon experiment cpl_r2b4       # coupled, CPUS split atmosphere/ocean
tools/bin/icon experiment omip_r2b4 CPUS=8
tools/bin/icon run cpl_r2b4_gcc --change baseline --wait
tools/bin/icon verify <run_id>
```

- Input data: `solve.json` `icon.input-root` (or `$ICON_INPUT_ROOT`) must
  hold the `/pool/data` layout the experiment types read: grids under
  `ICON/grids/public/mpim`, ocean input under `ICON/oes/input`, the coupled
  restart under `ICON/grids/public/mpim/0036/ocean/restart/r0001`. Mount it
  into the container.
- `CPUS` (default: `os.cpu_count()` where `icon experiment` runs) is the
  total rank count. A coupled run gives half to the atmosphere and half to
  the ocean.
- No GPU: runs are not sampled with nvidia-smi, and `icon verify` reports
  the GPU busy check as not applicable.
- The harness's verification needs numpy, netCDF4 and xarray: `pixi
  install` in the repository, or `pip install numpy netCDF4 xarray` in a venv.

## Traps

- **`/dev/shm` is 64 MB in a container** started without `--shm-size`;
  the environment moves OpenMPI's shared-memory backing to `/tmp`.
- **mkexp refuses an experiment id that has already run**; pass a new
  `EXP_ID=...` to `icon experiment`.
- **Results are per machine.** gfortran and nvfortran builds differ in the
  last bits; ids carry `_gcc`, and `icon verify` refuses a baseline or
  reference from another machine.

## State

Not built or run yet: written for harness 0.12.0 from ICON's generic gcc
configuration and the gb10 profile. The first build on this image is the
test; record what it needed here.
