"""Parses ICON timer reports (run_nml profiling_output) out of a log."""
import re

_DHMS = re.compile(
    r'^(?:(?P<d>\d+)d)?(?:(?P<h>\d+)h)?(?:(?P<m>\d+)m)?'
    r'(?:(?P<s>\d+(?:\.\d+)?)s)?$')
_MS = re.compile(r'^(\d+(?:\.\d+)?)ms$')
_CLOCK = re.compile(r'^(\d+):(\d{2}):(\d{2}(?:\.\d+)?)$')
_NUM = re.compile(r'^\d+(?:\.\d+)?$')
_STAMP = re.compile(r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?: ?')


def parse_time(token):
    """'1m10s', '13.62s', '1h02m', '250ms', '00:01:14' or a number -> s."""
    token = token.strip()
    if _NUM.match(token):
        return float(token)
    m = _MS.match(token)
    if m:
        return float(m.group(1)) / 1000
    m = _CLOCK.match(token)
    if m:
        h, mi, s = m.groups()
        return int(h) * 3600 + int(mi) * 60 + float(s)
    m = _DHMS.match(token)
    if not m or not any(m.groupdict().values()):
        raise ValueError(f'not a time: {token!r}')
    parts = m.groupdict()
    return (float(parts['d'] or 0) * 86400 + float(parts['h'] or 0) * 3600
            + float(parts['m'] or 0) * 60 + float(parts['s'] or 0))


def parse_reports(text):
    """One {timer name: total seconds} per 'Timer report' block in text.

    Since ICON cfff867f1d (2026-08) the mkexp run template prefixes every
    log line with a timestamp, and a report over several ranks ends in a
    '# PEs' column after the total.
    """
    reports, current, pes_column = [], None, False
    for line in text.splitlines():
        line = _STAMP.sub('', line)
        if 'Timer report' in line:
            current, pes_column = {}, False
            reports.append(current)
            continue
        if current is None:
            continue
        tokens = line.split()
        if tokens[:1] == ['name']:
            pes_column = '# PEs' in line
            continue
        while tokens and tokens[0] == 'L':
            tokens.pop(0)
        if pes_column:
            tokens = tokens[:-1]
        # Names may contain blanks ('triv-t init'); the call count ends them.
        calls = next((i for i, t in enumerate(tokens) if t.isdigit()), None)
        if not calls or len(tokens) < calls + 2:
            continue
        try:
            total = parse_time(tokens[-1])
        except ValueError:
            continue
        current.setdefault(' '.join(tokens[:calls]), total)
    return [r for r in reports if r]


def atmosphere_metrics(text):
    """total and integrate_nh from the report that has integrate_nh.

    A hybrid run prints one report per component; the ocean has no
    integrate_nh timer, so that key identifies the atmosphere's.
    """
    reports = parse_reports(text)
    for report in reports:
        if 'integrate_nh' in report:
            return {'timer_total_s': report.get('total'),
                    'timer_integrate_nh_s': report['integrate_nh']}
    for report in reports:
        if 'total' in report:
            return {'timer_total_s': report['total'],
                    'timer_integrate_nh_s': None}
    return {'timer_total_s': None, 'timer_integrate_nh_s': None}
