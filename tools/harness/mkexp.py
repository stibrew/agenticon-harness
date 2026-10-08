"""Reads mkexp experiment configs and prepares them for a given build tree."""
import datetime
import re
import shutil
from pathlib import Path

_ASSIGN = re.compile(r'^\s*([A-Z][A-Z0-9_]*)\s*=\s*(.*?)\s*$')
_DURATION = re.compile(
    r'^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?$')
_EXEC = r'^(\s*exec\s*=\s*)\S*icon_{kind}_[^/\s]*/bin/icon\s*$'
_MPI_COMMAND = re.compile(r'^(\s*command\s*=\s*)\S*mpmd-launch\.sh\s*$', re.M)


def top_level_values(path):
    """KEY = value pairs before the first [section], comments stripped."""
    values = {}
    for line in Path(path).read_text().splitlines():
        stripped = line.strip()
        if stripped.startswith('['):
            break
        if not stripped or stripped.startswith('#'):
            continue
        m = _ASSIGN.match(line)
        if m:
            value = m.group(2).split(' #', 1)[0].strip()
            values[m.group(1)] = value.strip('"\'')
    return values


def setup_value(setup_config, key):
    """A key from a build's run/SETUP.config."""
    for line in Path(setup_config).read_text().splitlines():
        m = _ASSIGN.match(line)
        if m and m.group(1) == key:
            return m.group(2).strip()
    return ''


def duration_seconds(iso):
    """ISO-8601 duration such as PT40S, PT12M, PT3H, P1D -> seconds."""
    m = _DURATION.match(iso.strip())
    if not m:
        raise ValueError(f'not an ISO duration: {iso!r}')
    d, h, mi, s = m.groups()
    return (int(d or 0) * 86400 + int(h or 0) * 3600 + int(mi or 0) * 60
            + float(s or 0))


def parse_date(text):
    return datetime.datetime.fromisoformat(text.strip())


def simulated_seconds(values):
    try:
        return (parse_date(values['FINAL_DATE'])
                - parse_date(values['INITIAL_DATE'])).total_seconds()
    except (KeyError, ValueError):
        return None


def parse_overrides(args):
    """['KEY=value', ...] -> dict; a malformed item raises ValueError."""
    overrides = {}
    for item in args:
        if '=' not in item:
            raise ValueError(f'expected KEY=VALUE, got {item!r}')
        key, value = item.split('=', 1)
        overrides[key.strip()] = value.strip()
    return overrides


def exp_id(config_path, overrides=None):
    return (overrides or {}).get('EXP_ID') or Path(config_path).stem


def find_build(env_dir, kind):
    """Newest <env_dir>/build_dir/icon_<kind>_* or None."""
    candidates = sorted((Path(env_dir) / 'build_dir').glob(f'icon_{kind}_*'))
    return candidates[-1] if candidates else None


def prepare_config(src_config, env_dir, out_dir):
    """Copies the config with executable, venv and python paths for env_dir.

    The shipped config names $SRC_DIR/experiments/build_dir/icon_*_nvhpc-25.9;
    the build directories are found instead of assumed, so a different SDK
    version or build location still produces a runnable experiment.
    """
    env_dir = Path(env_dir)
    text = Path(src_config).read_text()
    for kind in ('gpu', 'cpu'):
        build = find_build(env_dir, kind)
        if build:
            text = re.sub(_EXEC.format(kind=kind),
                          lambda m, b=build: f'{m.group(1)}{b}/bin/icon',
                          text, flags=re.M)
    text = re.sub(r'^(\s*venv\s*=\s*).*$',
                  lambda m: f'{m.group(1)}{env_dir}/py_env', text, flags=re.M)
    text = re.sub(r'^(\s*python3\s*=\s*).*$',
                  lambda m: f'{m.group(1)}{env_dir}/py_env/bin/python', text,
                  flags=re.M)
    text = text.replace('$SRC_DIR/experiments', str(env_dir))
    out = Path(out_dir) / Path(src_config).name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    return out


def prepare_environment(gb10_dir, out_dir, launcher):
    """Copies the mkexp environment with [MPI] command pointing at launcher.

    The shipped environment names $SRC_DIR/config/docker/gb10/mpmd-launch.sh,
    which only exists on branches that carry the gb10 docker config; the
    harness ships its own copy.
    """
    src = Path(gb10_dir) / 'mkexp' / 'environments'
    dst = Path(out_dir) / 'mkexp' / 'environments'
    dst.mkdir(parents=True, exist_ok=True)
    text = (src / 'gb10_hybrid.config').read_text()
    text = _MPI_COMMAND.sub(lambda m: f'{m.group(1)}{launcher}', text)
    (dst / 'gb10_hybrid.config').write_text(text)
    shutil.copy2(src / 'run_gb10_hybrid.tmpl', dst / 'run_gb10_hybrid.tmpl')
    return dst
