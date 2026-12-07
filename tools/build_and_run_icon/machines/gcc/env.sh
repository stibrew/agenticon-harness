# Sourced by build-icon.sh: the MPI compilers for the Python extensions, the
# tag in the build directory names, and the default number of make jobs.
MPICC="$(command -v mpicc)"
MPICXX="$(command -v mpicxx)"
COMPILER_TAG="gcc-$(gfortran -dumpfullversion 2>/dev/null || echo unknown)"
DEFAULT_JOBS="$(nproc)"
