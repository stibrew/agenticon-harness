# Sourced by build-icon.sh: the MPI compilers for the Python extensions, the
# tag in the build directory names, and the default number of make jobs.
MPI_ROOT="${MPI_ROOT:-/opt/nvidia/hpc_sdk/current/comm_libs/mpi}"
MPICC="${MPI_ROOT}/bin/mpicc"
MPICXX="${MPI_ROOT}/bin/mpicxx"
# setuptools links with the flags of the gcc that built CPython (-fwrapv),
# which nvc rejects; YAC's binding and hiopy are linked from here.
export LDSHARED="${MPICC} -shared"
version="$(nvfortran --version 2>/dev/null | sed -n 's/^nvfortran \([0-9.]*\).*/\1/p' | head -1)"
COMPILER_TAG="nvhpc-${version:-unknown}"
# nvfortran's OpenACC compilation is memory-hungry; all 20 cores can push a
# 128 GB Spark into swap.
DEFAULT_JOBS=$(( $(nproc) / 2 ))
