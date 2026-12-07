"""ICON's model components, in one table every component-aware check reads.

A run's components are the ones whose namelist it wrote (NAMELIST_atm,
NAMELIST_oce, NAMELIST_lnd, or NAMELIST_<exp>_<suffix>), so the answer
comes from what ran, whatever the experiment type or run layout.

Keys:
  suffix      namelist file suffix
  marker      a timer only this component's report has (its report is the
              one that holds it); None when the component prints no report
              of its own (JSBACH runs inside the atmosphere process)
  loop        the time-loop timer; None means the report's total
  physics     verification.physics preset, or None
  source      default Fortran directory of a port (icon portmap init)

The land entries for marker, loop and physics are unset until a land run's
log shows which timers JSBACH prints; a land port names --fortran-dir.
"""
import re

COMPONENTS = {
    'atmo': {'suffix': 'atm', 'marker': 'integrate_nh',
             'loop': 'integrate_nh', 'physics': 'atmosphere',
             'source': 'src/atm_dyn_iconam'},
    'ocean': {'suffix': 'oce', 'marker': 'solve_ab', 'loop': None,
              'physics': 'ocean', 'source': 'src/ocean'},
    'land': {'suffix': 'lnd', 'marker': None, 'loop': None,
             'physics': None, 'source': 'externals/jsbach'},
}


def from_namelists(names):
    """Components whose namelist is among the file names, in table order."""
    found = []
    for name, entry in COMPONENTS.items():
        pattern = re.compile(rf'^NAMELIST_(?:.+_)?{entry["suffix"]}$')
        if any(pattern.match(n) for n in names):
            found.append(name)
    return found


def timer_metrics(reports, wanted=''):
    """Run-level timers from the parsed reports (harness.timers).

    Returns {'timers': {component: {'total', 'loop'}}, 'timer_total_s',
    'timer_loop_s', 'loop_component'}. The run's total is the longest
    report total (the coupled wall time). The loop is that of `wanted`
    when it has a report, else the atmosphere's, else the first component
    found; a report no marker claims counts only towards the total.
    """
    per = {}
    for report in reports:
        owner = next((name for name, entry in COMPONENTS.items()
                      if entry['marker'] and entry['marker'] in report
                      and name not in per), None)
        if owner is None and len(reports) == 1:
            owner = 'single'
        if owner:
            loop = COMPONENTS.get(owner, {}).get('loop')
            per[owner] = {'total': report.get('total'),
                          'loop': report.get(loop) if loop
                          else report.get('total')}
    totals = [r['total'] for r in reports if r.get('total') is not None]
    choice = next((c for c in (wanted, 'atmo', *per) if c in per), '')
    return {'timers': per,
            'timer_total_s': max(totals) if totals else None,
            'timer_loop_s': per[choice]['loop'] if choice else None,
            'loop_component': choice}
