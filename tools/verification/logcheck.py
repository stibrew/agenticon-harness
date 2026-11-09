"""What a run log says about how the run ended."""
import re

FINISHED = [re.compile(p) for p in (
    r'Script run successfully', r'\bicon finished\b', r'\bICON finished\b',
    r'run_start.*:\s*OK\b',
    # The run template rewritten in ICON cfff867f1d (icon-2026.10).
    r'Experiment finished successfully', r'\bfinish\.status:\s*OK\b')]
ABORT = [re.compile(p) for p in (
    r'MPI_ABORT', r'\bABORT\b', r'Segmentation fault', r'signal 11',
    r'\bFATAL\b', r'finish_mpi', r'Error termination',
    r'Program received signal', r'Traceback \(most recent',
    r'\bERROR\b.*(?:abort|stop|fail)', r'^\s*\S*\s*FAIL(?:ED)?\s*$')]
NAN = re.compile(r'\bNaN\b')
# Lines that print NaN as a value of configuration, not of a model field: the
# ocean initial-condition reader echoes its missing value ("Tread miss= T NaN",
# "init_cell_3D_variable_fromFile: miss value= NaN T").
NAN_BENIGN = re.compile(r'\bmiss(?:ing)?[ _]?val(?:ue)?\s*=|\b[A-Za-z]+read miss=')
SAMPLE_LINES = 5


def check_text(text):
    finished = aborted = has_timers = False
    abort_lines, nan_lines = [], []
    for line in text.splitlines():
        if not finished and any(p.search(line) for p in FINISHED):
            finished = True
        if 'Timer report' in line:
            has_timers = True
        if any(p.search(line) for p in ABORT):
            aborted = True
            if len(abort_lines) < SAMPLE_LINES:
                abort_lines.append(line.strip()[:200])
        if (NAN.search(line) and not NAN_BENIGN.search(line)
                and len(nan_lines) < SAMPLE_LINES):
            nan_lines.append(line.strip()[:200])
    return {'finished_marker': finished, 'aborted': aborted,
            'abort_lines': abort_lines, 'nan_lines': nan_lines,
            'has_timer_report': has_timers}
