# Building and running ICON

What `tools/bin/icon build|experiment|run` drive. Never call these yourself
(hard rule 2 in `AGENTS.md`).

```
build-icon.sh        source, venv, gpu/cpu builds, yac, hiopy; one machine profile
experiments/         mkexp experiment configs, machine-neutral
  cpl_r2b4.config    coupled AES R2B4 atmosphere / ocean / land (icon-2026.10 type)
  omip_r2b4.config   ocean-only OMIP R2B4 L40
  mkexp/options/     output options the configs layer in
  legacy/            configs for ICON before cfff867f1d (icon-2026.04 up to icon-2026.10)
machines/<name>/     one directory per machine: profile.json, configure,
                     env.sh, mkexp/environments/, optional legacy/, README.md
```

`solve.json` `icon.machine` picks the profile (default `generic`). An
experiment is generated as `<config>_<machine>` with the profile's mkexp
`ENVIRONMENT`, so the same config runs on every machine and results and
baselines stay apart per machine.

## A machine profile

- `profile.json`: `environment` (the mkexp environment name), `kinds` (the
  builds, `gpu` and/or `cpu`; the first is the default for `icon
  experiment`), `gpu` (whether the machine has one), `legacy` (whether
  `legacy/` supports the run layout before icon-2026.10).
- `configure KIND [args]`: ICON's configure with the machine's compilers and
  libraries. Called from the build directory with `ICON_DIR` set; appends
  `ICON_FCFLAGS_EXTRA`, `ICON_CFLAGS_EXTRA`, `ICON_CXXFLAGS_EXTRA`.
- `env.sh`: sourced by `build-icon.sh`; sets `MPICC`, `MPICXX` (hiopy),
  `COMPILER_TAG` (build directory names `icon_<kind>_<tag>`) and
  `DEFAULT_JOBS`.
- `mkexp/environments/<environment>.config`: the process layout
  (`[jobs][run][[processes]]`), `INPUT_ROOT`, the MPI command. Executable
  paths of the form `.../build_dir/icon_<kind>_*/bin/icon` are rewritten to
  the builds found.

Every build is a full coupled build with YAC; the CPU build also carries
YAC's Python binding and the install prefix hiopy builds against.
