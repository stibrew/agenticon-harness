<!-- Vendored from umputun/cc-thingz (MIT, commit 99e1c8d); an ICON/GB10 section is added at the end. -->

# Common Root Cause Patterns

## Configuration Issues
- **Symptoms**: Works locally, fails in production
- **Investigation**: Compare environment configs
- **Root causes**: Missing env vars, wrong paths, permission issues

## Race Conditions
- **Symptoms**: Intermittent failures, timing-dependent bugs
- **Investigation**: Run with race detector, check concurrent access
- **Root causes**: Shared state without synchronization

## Resource Exhaustion
- **Symptoms**: Gradual degradation, OOM errors
- **Investigation**: Monitor memory/CPU usage, check for leaks
- **Root causes**: Unclosed resources, unbounded growth

## Integration Failures
- **Symptoms**: API errors, connection timeouts
- **Investigation**: Check network connectivity, API changes
- **Root causes**: Breaking API changes, network issues, auth problems

## Build/Deployment Issues
- **Symptoms**: Build failures, missing dependencies
- **Investigation**: Check build logs, dependency versions
- **Root causes**: Version mismatches, missing build steps

## Multiple Perspective Analysis

### Technical Implementation
- Code bugs or logic errors
- Missing error handling
- Incorrect assumptions

### Configuration/Environment
- Environment differences
- Missing configuration
- Permission issues

### System Architecture
- Design limitations
- Scalability issues
- Component coupling

### External Dependencies
- Third-party service issues
- API breaking changes
- Network problems

### Process/Workflow
- Missing validation
- Incorrect deployment order
- Documentation gaps

## ICON on the GB10 container (from tools/build_and_run_icon/machines/gb10/README.md)
- **Segfault inside MPI_Init at 17 ranks**: `/dev/shm` is 64 MB; UCX POSIX shared memory runs out. Generated runs use `UCX_TLS=self,sysv,...`; hand-run jobs need `--shm-size`.
- **Abort in `atm_crosscheck` before the first step**: `INTERVAL` below 2.5 h with `divdamp_order = 24`.
- **Abort in output setup, one variable per attempt**: an output list names a variable the configuration does not register (`no source variable`, YAC `collection sizes do not match`). Dump the registry with `msg_level = 13`.
- **"GPU" run slower than CPU, or `gpu_busy_frac` near zero**: loops not offloaded (`-Minfo=accel` in the build log) or the binary has no device code (`cuobjdump --list-elf`).
- **CMake external fails with `CUDA::cudart includes non-existent path`**: `CUDA_HOME` points at the aggregate `cuda/` directory, not the versioned one.
- **`nvc-Error-Unknown switch: -fwrapv`**: a Python extension linked with the interpreter's gcc flags; `LDSHARED` override missing.
- **`Permission denied (publickey)` during submodule update**: ssh submodule URLs; needs the `insteadOf` https rewrite.
- **Build pushed the box into swap**: `BUILD_JOBS` too high for nvfortran's OpenACC compilation.
