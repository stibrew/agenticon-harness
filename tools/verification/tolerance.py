"""Per-variable tolerances derived from an ensemble of reference runs.

A hand-picked rtol is a guess, and an agent under pressure guesses loose.
The defensible tolerance for "the port does what the reference does" is the
reference's own sensitivity: run the reference several times with a
perturbation that should not matter (initial state perturbed at round-off,
a different domain decomposition) and take the spread. ICON's probtest
(externals/probtest) does this for the atmosphere; this module does the same
with the harness's comparison, so the tolerance is evidence with run ids,
not a number someone typed.

For each variable: atol = factor * max |member - reference| over all members
and points, rtol = 0. A variable whose members are all identical to the
reference gets atol 0: the port must then match it bit for bit. An ensemble
where every member equals the reference is reported: the perturbation did
nothing, so the spread is not evidence of anything.
"""
from verification import compare

DEFAULT_FACTOR = 5.0
MIN_MEMBERS = 2


def derive(ref_files, member_files, factor=DEFAULT_FACTOR):
    """(Tolerances, report) from the reference and a list of member sets.

    ref_files and each entry of member_files map relative output paths to
    absolute paths. Raises ValueError for fewer than MIN_MEMBERS members or a
    member that misses a reference file or variable.
    """
    if len(member_files) < MIN_MEMBERS:
        raise ValueError(f'an ensemble needs at least {MIN_MEMBERS} members, '
                         f'got {len(member_files)}')
    spread = {}
    for i, members in enumerate(member_files):
        loose = compare.Tolerances(rtol=0.0, atol=float('inf'))
        result = compare.compare_output_sets(ref_files, members, loose)
        # With an infinite atol only a NaN pattern that differs from the
        # reference can be "outside tolerance": a member that blew up.
        problems = compare.failures(result)
        if problems:
            raise ValueError(f'ensemble member {i}: ' + '; '.join(
                problems[:5]))
        for _, name, entry in compare.iter_entries(result):
            spread[name] = max(spread.get(name, 0.0), entry['max_abs'])
    variables = {name: {'rtol': 0.0, 'atol': factor * value}
                 for name, value in sorted(spread.items())}
    report = {'factor': factor, 'members': len(member_files),
              'spread': spread,
              'zero_spread': sorted(n for n, v in spread.items() if v == 0),
              'perturbation_effective': any(v > 0 for v in spread.values())}
    return compare.Tolerances(0.0, 0.0, variables), report
