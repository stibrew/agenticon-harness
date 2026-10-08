<!-- Vendored from umputun/cc-thingz (MIT, commit 99e1c8d); commands adjusted to what this container has (grep, no rg) and to the harness layout. -->

# Investigation Techniques

## Error Analysis

```bash
# the run's own log and the harness summary
tail -n 200 lab_record/runs/<run_id>/run.log
cat lab_record/runs/<run_id>/summary.json

# error patterns in a log
grep -nE "ERROR|FATAL|ABORT|Segmentation|signal 11|NaN|Traceback" lab_record/runs/<run_id>/run.log | head -50

# build errors
grep -nE "error|Error|ERROR" lab_record/builds/<build_id>/build.log | head -50
```

## Code Investigation

```bash
# recent changes in the ICON tree and here
git -C <icon source> log --oneline -20
git -C <icon source> diff HEAD~5 --stat
git log --oneline -20

# where a message comes from
grep -rn "message text" <icon source>/src | head

# history of a line
git -C <icon source> blame path/to/file.f90 -L 100,120
git -C <icon source> log -p -S "problematic_code" -- path/to/file.f90
```

## Dependency and Build Analysis

```bash
# what the GPU binary links and whether it carries device code
ldd <build>/bin/icon | grep -E 'libcud(art|a)'
cuobjdump --list-elf <build>/bin/icon | head

# which loops were offloaded (needs -Minfo=accel in the build log)
grep -n "Generating" lab_record/builds/<build_id>/build.log | head

# configure results
grep -nE "^(FC|FCFLAGS|LIBS) " <build>/config.log | head
cat <build>/run/SETUP.config
```

## Environment Investigation

```bash
# environment the run saw
grep -nE "^(export )?(UCX_|NVCOMPILER_|OMP_|CUDA_)" lab_record/runs/<run_id>/run.log | head
env | grep -E "^(UCX_|NVCOMPILER_|OMPI_|CUDA_|NVHPC)" | sort

# resources
df -h /dev/shm
free -g
nproc
nvidia-smi
tools/bin/icon status
```

## Quick Reference

```bash
# compare two runs' summaries
diff <(python3 -m json.tool lab_record/runs/<a>/summary.json) <(python3 -m json.tool lab_record/runs/<b>/summary.json)

# the experiment as mkexp resolved it
cat <build-dir>/<exp_id>/scripts/<exp_id>.dump | head -100

# processes still around
ps -eo pid,etime,cmd | grep -E "icon|mpirun" | grep -v grep
```
