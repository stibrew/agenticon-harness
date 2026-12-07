#!/usr/bin/env bash
# Builds ICON for one machine profile (tools/build_and_run_icon/machines/<name>):
#
#   build-icon.sh -m MACHINE_DIR -d ENV_DIR [all|source|venv|gpu|cpu|yac|hiopy]
#
#   source  populate the submodules of the checkout at $ICON_SRC
#   venv    <env>/py_env with cython and numpy
#   gpu     out-of-source build  -> <env>/build_dir/icon_gpu_<tag>/bin/icon
#   cpu     out-of-source build  -> <env>/build_dir/icon_cpu_<tag>/bin/icon,
#           with --enable-bundled-python=yac,mtime and a --prefix: the only
#           way to be sure YAC and its dependencies were built -fPIC
#   yac     `make install` in the CPU build's externals/yac
#   hiopy   pip install hiopy against that YAC
#   all     source, venv, every kind in the profile, yac, hiopy
#
# Every build is a full coupled build: the executables talk through YAC.
# The machine directory provides `configure KIND [args]` (the configure
# wrapper), env.sh (MPICC, MPICXX, COMPILER_TAG, DEFAULT_JOBS) and
# profile.json (kinds). Everything the build writes lives under ENV_DIR.
#
# Env: ICON_SRC (required, the checkout), BUILD_JOBS, SKIP_HIOPY=1,
# SKIP_SOURCE=1 (submodules already populated), ICON_CONFIGURE_EXTRA,
# ICON_{FC,C,CXX}FLAGS_EXTRA and whatever the machine's wrapper reads.
set -euo pipefail

usage() { echo "usage: $0 -m MACHINE_DIR -d ENV_DIR [all|source|venv|gpu|cpu|yac|hiopy]" >&2; exit 2; }
machine_dir='' env_dir=''
while getopts ':m:d:' opt; do
    case "${opt}" in
        m) machine_dir="${OPTARG}" ;;
        d) env_dir="${OPTARG}" ;;
        *) usage ;;
    esac
done
shift $(( OPTIND - 1 ))
what="${1:-all}"
[ -n "${machine_dir}" ] && [ -n "${env_dir}" ] || usage
[ -f "${ICON_SRC:-}/configure" ] || { echo "ICON_SRC must name an ICON source tree" >&2; exit 1; }
for f in configure env.sh profile.json; do
    [ -e "${machine_dir}/${f}" ] || { echo "missing ${machine_dir}/${f}" >&2; exit 1; }
done

for tool in git make python3; do
    command -v "${tool}" >/dev/null || { echo "missing: ${tool}" >&2; exit 1; }
done
ICON_SRC_DIR="$(cd "${ICON_SRC}" && pwd)"
# shellcheck source=/dev/null
. "${machine_dir}/env.sh"
read -r -a KINDS <<< "$(python3 -c 'import json, sys; print(" ".join(json.load(open(sys.argv[1]))["kinds"]))' "${machine_dir}/profile.json")"
jobs="${BUILD_JOBS:-${DEFAULT_JOBS:-$(nproc)}}"
(( jobs > 0 )) || jobs=1

BASE_DIR="$(mkdir -p "${env_dir}" && cd "${env_dir}" && pwd)"
BUILD_DIR="${BASE_DIR}/build_dir"
PY_ENV_DIR="${BASE_DIR}/py_env"
INSTALL_DIR="${BASE_DIR}/install"
mkdir -p "${BUILD_DIR}" "${INSTALL_DIR}"
build_dir() { printf '%s/icon_%s_%s\n' "${BUILD_DIR}" "$1" "${COMPILER_TAG}"; }

# The submodules the configurations built here need: jsbach because
# --enable-jsbach defaults to yes; art, emvorado, dace, msgwam, hd and comin
# are off by default. The list spans ICON versions (icon-2026.10 dropped
# externals/ppm); a pathspec git does not know aborts the whole update, so
# undeclared ones are skipped.
SUBMODULES=(
    externals/mtime externals/yac externals/tixi externals/cdi
    externals/fortran-support externals/iconmath externals/memman
    externals/kokkos externals/ppm externals/rte-rrtmgp externals/jsbach
    externals/yaxt
)

step_source() {
    # Two concurrent `git submodule update` race on the index: populate once,
    # then build with SKIP_SOURCE=1.
    if [ "${SKIP_SOURCE:-0}" = 1 ]; then
        echo "== source: submodules assumed populated (SKIP_SOURCE=1)"
        return
    fi
    local declared wanted=() m
    declared="$(git -C "${ICON_SRC_DIR}" config -f .gitmodules \
        --get-regexp '^submodule\..*\.path$' | awk '{print $2}')"
    for m in "${SUBMODULES[@]}"; do
        if grep -qxF "${m}" <<< "${declared}"; then wanted+=("${m}")
        else echo "== source: ${m} is not a submodule of this ICON version; skipped"; fi
    done
    # gitlab.dkrz.de serves these anonymously over https; the ssh URLs the
    # relative paths resolve to need a key the container does not have.
    echo "== populating submodules (about 2 GB the first time)"
    GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND='ssh -o BatchMode=yes' \
    git -C "${ICON_SRC_DIR}" \
        -c url."https://gitlab.dkrz.de/".insteadOf='git@gitlab.dkrz.de:' \
        submodule update --init --recursive "${wanted[@]}"
}

step_venv() {
    [ -x "${PY_ENV_DIR}/bin/python" ] || python3 -m venv "${PY_ENV_DIR}"
    # YAC's Python binding needs these; building the binding is how the build
    # makes sure YAC and everything under it is -fPIC.
    "${PY_ENV_DIR}/bin/python" -m pip install --quiet --upgrade \
        pip wheel setuptools cython numpy
}

# Out-of-source builds need the run-script inputs next to them, as ICON's
# own configure wrappers copy them: run/ without the *.in templates, with
# standard_* and mkexp linked, and the data directories of the externals.
copy_run_inputs() {
    local f dir
    mkdir -p run
    for f in "${ICON_SRC_DIR}"/run/*; do
        case "${f##*/}" in
            *.in) ;;
            standard_*|mkexp) ln -sfn "${f}" "run/${f##*/}" ;;
            *) cp -Rpu "${f}" run/ ;;
        esac
    done
    for dir in externals/art/runctrl_examples externals/ecrad/data externals/jsbach/data; do
        if [ -d "${ICON_SRC_DIR}/${dir}" ]; then
            mkdir -p "${dir}" && cp -Rpu "${ICON_SRC_DIR}/${dir}/." "${dir}/"
        fi
    done
    cp -Rpu "${ICON_SRC_DIR}/make_runscripts" "${ICON_SRC_DIR}/scripts" .
    ln -sfn "${ICON_SRC_DIR}/data" data
    ln -sfn "${ICON_SRC_DIR}/vertical_coord_tables" vertical_coord_tables
}

extra_configure=()
if [ -n "${ICON_CONFIGURE_EXTRA:-}" ]; then
    # eval undoes the shlex.join of `icon build --configure-arg` (icon.py),
    # so an argument with spaces stays one word. The value runs as shell:
    # it comes from the CLI's argument list, never from pasted text.
    eval "extra_configure=(${ICON_CONFIGURE_EXTRA})"
    echo "== extra configure arguments: ${extra_configure[*]}"
fi

require_kind() {
    case " ${KINDS[*]} " in *" $1 "*) ;; *)
        echo "this machine builds ${KINDS[*]}, not $1" >&2; exit 2 ;;
    esac
}

step_build() {
    local kind="$1" dir args=()
    require_kind "${kind}"
    dir="$(build_dir "${kind}")"
    # The CPU build carries YAC's Python binding and the install prefix.
    if [ "${kind}" = cpu ]; then
        args=(--enable-bundled-python=yac,mtime --prefix="${INSTALL_DIR}"
              PYTHON="${PY_ENV_DIR}/bin/python")
    fi
    echo "== ${kind}: configuring in ${dir}"
    mkdir -p "${dir}"
    ( cd "${dir}" \
      && ICON_DIR="${ICON_SRC_DIR}" "${machine_dir}/configure" "${kind}" \
            ${args[@]+"${args[@]}"} ${extra_configure[@]+"${extra_configure[@]}"} \
      && copy_run_inputs \
      && echo "== ${kind}: building with ${jobs} jobs" \
      && make -j"${jobs}" )
    echo "== ${kind}: ${dir}/bin/icon"
}

step_yac() {
    make -C "$(build_dir cpu)/externals/yac" install
}

step_hiopy() {
    PKG_CONFIG_PATH="${INSTALL_DIR}/lib/pkgconfig:${PKG_CONFIG_PATH:-}" \
    CC="${MPICC}" CXX="${MPICXX}" \
    "${PY_ENV_DIR}/bin/python" -m pip install --quiet \
        'git+https://gitlab.dkrz.de/dkrz-sw/hiopy'
    # For the `pre` job of a hiopy experiment, not hiopy itself:
    # init_model_grid.py reads the grid with xarray, create_datarequest_config.py
    # parses durations with isodate.
    "${PY_ENV_DIR}/bin/python" -m pip install --quiet xarray netcdf4 isodate
}

case "${what}" in
    source)  step_source ;;
    venv)    step_venv ;;
    gpu|cpu) require_kind "${what}"; step_source
             if [ "${what}" = cpu ]; then step_venv; fi
             step_build "${what}" ;;
    yac)     require_kind cpu; step_yac ;;
    hiopy)   require_kind cpu; step_hiopy ;;
    all)
        step_source
        step_venv
        for kind in "${KINDS[@]}"; do step_build "${kind}"; done
        step_yac
        [ "${SKIP_HIOPY:-0}" = 1 ] || step_hiopy
        ;;
    *) usage ;;
esac

echo "done."
for kind in "${KINDS[@]}"; do
    [ -x "$(build_dir "${kind}")/bin/icon" ] && echo "  ${kind}: $(build_dir "${kind}")/bin/icon"
done
exit 0
