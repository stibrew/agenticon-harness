"""The verification gates a port must pass, and the ways they must not pass.

Each test names a way a run could pass without being a faithful port and
asserts that it fails: nothing compared, an all-NaN reference field, a
shifted time axis, a missing output file, a changed namelist, a reference
overwritten after the baseline was set, a loosened tolerance counted as
evidence, a physics bound violated.
"""
import json
import shutil
import unittest

from harness import HarnessError, util
from harness.config import Solve
from tests import support
from verification import (compare, integrity, ledger, namelist, physics,
                          runcheck, tolerance)

try:
    import numpy as np
    import netCDF4
except ImportError:  # the suite still runs without the scientific stack
    np = None

NML = """&run_nml
 dtime = 3600.   ! one hour
 output = 'nml'
/
&ocean_physics_nml
 l_with_gm = .TRUE.
 k_veloc_h = 1.0d+3
/
&output_nml
 output_filename = '{exp}/outdata/a'
/
&output_nml
 output_filename = '{exp}/outdata/b'
/
"""


def write_nc(path, to=None, time=(0.0, 1.0), extra=None, salt=(1.0, 1.0)):
    path.parent.mkdir(parents=True, exist_ok=True)
    with netCDF4.Dataset(path, 'w') as ds:
        ds.createDimension('time', len(time))
        ds.createDimension('cell', 4)
        t = ds.createVariable('time', 'f8', ('time',))
        t[:] = np.array(time)
        v = ds.createVariable('to', 'f8', ('time', 'cell'))
        v[:] = np.full((len(time), 4), 10.0) if to is None else to
        s = ds.createVariable('total_salt', 'f8', ('time',))
        s[:] = np.array(salt)
        for name, values in (extra or {}).items():
            e = ds.createVariable(name, 'f8', ('time', 'cell'))
            e[:] = values
    return path


@unittest.skipIf(np is None, 'numpy/netCDF4 not installed')
class CompareHolesTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()

    def tearDown(self):
        support.remove(self.root)

    def test_nothing_compared_fails(self):
        a = self.root / 'a.nc'
        with netCDF4.Dataset(a, 'w') as ds:
            ds.createDimension('x', 1)
        result = compare.compare_outputs(a, self.root / 'a.nc')
        self.assertFalse(result['passed'])  # same path
        b = self.root / 'b.nc'
        shutil.copy(a, b)
        result = compare.compare_outputs(a, b)
        self.assertFalse(result['passed'])
        self.assertIn('no numeric variable was compared', result['errors'])

    def test_all_nan_reference_fails(self):
        nan = np.full((2, 4), np.nan)
        a = write_nc(self.root / 'a.nc', to=nan)
        b = write_nc(self.root / 'b.nc', to=nan)
        result = compare.compare_outputs(a, b)
        self.assertFalse(result['passed'])
        self.assertTrue(any('no finite value' in f
                            for f in compare.failures(result)))

    def test_shifted_time_axis_fails(self):
        a = write_nc(self.root / 'a.nc')
        b = write_nc(self.root / 'b.nc', time=(1.0, 2.0))
        result = compare.compare_outputs(a, b)
        self.assertFalse(result['passed'])
        self.assertTrue(any('coordinate time' in f
                            for f in compare.failures(result)))

    def test_unknown_variable_filter_fails(self):
        a = write_nc(self.root / 'a.nc')
        b = write_nc(self.root / 'b.nc')
        result = compare.compare_outputs(a, b, variables=['nope'])
        self.assertFalse(result['passed'])

    def test_per_variable_tolerance(self):
        a = write_nc(self.root / 'a.nc')
        b = write_nc(self.root / 'b.nc', to=np.full((2, 4), 10.001))
        tight = compare.Tolerances(0.0, 0.0)
        self.assertFalse(compare.compare_outputs(a, b, tight)['passed'])
        loose = compare.Tolerances(0.0, 0.0, {'to': {'atol': 0.01}})
        self.assertTrue(compare.compare_outputs(a, b, loose)['passed'])

    def test_missing_file_in_set_fails(self):
        a = write_nc(self.root / 'r' / 'x.nc')
        b = write_nc(self.root / 'r' / 'y.nc')
        c = write_nc(self.root / 'c' / 'x.nc')
        result = compare.compare_output_sets({'x.nc': a, 'y.nc': b},
                                             {'x.nc': c})
        self.assertFalse(result['passed'])
        self.assertEqual(result['missing_files'], ['y.nc'])
        self.assertFalse(compare.compare_output_sets({}, {})['passed'])


class NamelistTest(unittest.TestCase):

    def test_parse_normalises(self):
        parsed = namelist.parse(NML.format(exp='/x'))
        self.assertEqual(parsed['run_nml.dtime'], repr(3600.0))
        self.assertEqual(parsed['ocean_physics_nml.l_with_gm'], '.true.')
        self.assertEqual(parsed['ocean_physics_nml.k_veloc_h'], repr(1000.0))
        self.assertEqual(parsed['run_nml.output'], "'nml'")
        self.assertIn('output_nml#1.output_filename', parsed)
        self.assertIn('output_nml#2.output_filename', parsed)

    def test_physics_switch_is_a_difference(self):
        ref = {'NAMELIST_oce:' + k: v for k, v in namelist.parse(
            NML.format(exp='<EXP_ROOT>')).items()}
        changed = NML.replace('.TRUE.', '.false.')
        run = {'NAMELIST_oce:' + k: v for k, v in namelist.parse(
            changed.format(exp='<EXP_ROOT>')).items()}
        differences, _ = namelist.diff(ref, run)
        self.assertEqual([d[0] for d in differences],
                         ['NAMELIST_oce:ocean_physics_nml.l_with_gm'])
        differences, allowed = namelist.diff(
            ref, run, ['NAMELIST_oce:ocean_physics_nml.*'])
        self.assertEqual(differences, [])
        self.assertEqual(len(allowed), 1)


@unittest.skipIf(np is None, 'numpy/netCDF4 not installed')
class PhysicsTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()

    def tearDown(self):
        support.remove(self.root)

    def test_atmosphere_preset_needs_one_of_its_variables(self):
        files = {'o.nc': write_nc(self.root / 'g.nc')}
        self.assertEqual(physics.default_spec(['land']), [])
        results = physics.check(files, physics.default_spec(['atmo']))
        self.assertEqual([ok for _, ok, _ in results], [False])
        hot = {'a.nc': write_nc(self.root / 'a.nc', extra={
            'ta': np.full((2, 4), 400.0)})}
        results = dict((n, ok) for n, ok, _ in physics.check(
            hot, physics.default_spec(['atmo'])))
        self.assertFalse(results['physics ta bounds'])

    def test_bounds_and_missing(self):
        good = {'o.nc': write_nc(self.root / 'g.nc')}
        hot = {'o.nc': write_nc(self.root / 'h.nc',
                                to=np.full((2, 4), 99.0))}
        spec = physics.spec_from('ocean')
        names = {n: ok for n, ok, _ in physics.check(good, spec)}
        self.assertTrue(names['physics to bounds'])
        self.assertFalse(names['physics so'])  # required, not in output
        names = {n: ok for n, ok, _ in physics.check(hot, spec)}
        self.assertFalse(names['physics to bounds'])

    def test_every_file_is_checked(self):
        files = {'o_1.nc': write_nc(self.root / 'o_1.nc'),
                 'o_2.nc': write_nc(self.root / 'o_2.nc',
                                    to=np.full((2, 4), 1e6),
                                    salt=(1.0, 2.0))}
        spec = [{'var': 'to', 'max': 45.0},
                {'var': 'total_salt', 'max-rel-drift': 1e-6}]
        names = {n: ok for n, ok, _ in physics.check(files, spec)}
        self.assertFalse(names['physics to bounds'])
        self.assertFalse(names['physics total_salt drift'])

    def test_drift_vs_reference(self):
        ref = {'o.nc': write_nc(self.root / 'r.nc', salt=(1.0, 1.0))}
        run = {'o.nc': write_nc(self.root / 'p.nc', salt=(1.0, 1.001))}
        spec = [{'var': 'total_salt', 'match-ref-drift': 1e-12}]
        [(_, ok, detail)] = physics.check(run, spec, ref)
        self.assertFalse(ok, detail)
        [(_, ok, _)] = physics.check(ref, spec, ref)
        self.assertTrue(ok)

    def test_frozen_reference_passes_against_itself(self):
        # Feedback 0.8.0 on the #7 OMIP outputs: hs -3.7e-20 is round-off,
        # and total_salt written as 0 before the first step gave inf drift.
        three = (0.0, 1.0, 2.0)
        run = {'o.nc': write_nc(self.root / 'o.nc', time=three,
                                to=np.full((3, 4), 10.0),
                                salt=(0.0, 3.5e19, 3.5e19 + 1e7),
                                extra={'hs': np.full((3, 4), -3.7e-20)})}
        spec = physics.spec_from('ocean')
        spec = [r for r in spec if r['var'] in ('hs', 'total_salt')]
        result = {n: (ok, d) for n, ok, d in physics.check(run, spec, run)}
        self.assertTrue(result['physics hs bounds'][0],
                        result['physics hs bounds'][1])
        self.assertTrue(result['physics total_salt drift vs ref'][0],
                        result['physics total_salt drift vs ref'][1])
        thick = {'o.nc': write_nc(self.root / 't.nc',
                                  extra={'hs': np.full((2, 4), -1e-3)})}
        [(_, ok, _)] = physics.check(thick, [r for r in spec
                                              if r['var'] == 'hs'])
        self.assertFalse(ok)

    def test_file_pattern_restricts_the_drift(self):
        # Monthly means in one file, snapshots in another: one rule per kind.
        files = {'mon.nc': write_nc(self.root / 'mon.nc', salt=(1.0, 2.0)),
                 'snap.nc': write_nc(self.root / 'snap.nc', salt=(1.0, 1.0))}
        spec = [{'var': 'total_salt', 'max-rel-drift': 1e-12,
                 'file': 'snap*'}]
        [(_, ok, detail)] = physics.check(files, spec)
        self.assertTrue(ok, detail)

    def test_spec_by_experiment(self):
        value = {'oce_omip_*': 'ocean', 'oce_swm_*': [{'var': 'to'}],
                 'oce_div_*': []}
        self.assertEqual(physics.spec_from(value, 'oce_omip_10d'),
                         physics.spec_from('ocean'))
        self.assertEqual(physics.spec_from(value, 'oce_swm_williamson2'),
                         [{'var': 'to'}])
        self.assertEqual(physics.spec_from(value, 'oce_div_torus'), [])
        self.assertEqual(physics.spec_from(value, 'cpl'), [])
        # A preset or a list applies to every experiment, as before.
        self.assertEqual(physics.spec_from('ocean', 'oce_div_torus'),
                         physics.spec_from('ocean'))


@unittest.skipIf(np is None, 'numpy/netCDF4 not installed')
class ToleranceTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()

    def tearDown(self):
        support.remove(self.root)

    def test_spread_becomes_atol(self):
        ref = {'o.nc': write_nc(self.root / 'r.nc')}
        m1 = {'o.nc': write_nc(self.root / 'm1.nc',
                               to=np.full((2, 4), 10.0 + 1e-8))}
        m2 = {'o.nc': write_nc(self.root / 'm2.nc')}
        tol, report = tolerance.derive(ref, [m1, m2], factor=5)
        self.assertAlmostEqual(tol.for_variable('to')[1], 5e-8, places=12)
        self.assertEqual(tol.for_variable('total_salt'), (0.0, 0.0))
        self.assertTrue(report['perturbation_effective'])

    def test_blown_up_member_rejected(self):
        ref = {'o.nc': write_nc(self.root / 'r.nc')}
        bad = {'o.nc': write_nc(self.root / 'b.nc',
                                to=np.full((2, 4), np.nan))}
        with self.assertRaises(ValueError):
            tolerance.derive(ref, [ref, bad])
        with self.assertRaises(ValueError):
            tolerance.derive(ref, [ref])


class LedgerTest(unittest.TestCase):

    def test_loosened_after_failure_is_flagged(self):
        records = [
            {'id': 'V1', 'subject': 'r1', 'passed': False, 'canonical': True},
            {'id': 'V2', 'subject': 'r1', 'passed': True, 'canonical': False},
            {'id': 'V3', 'subject': 'r2', 'passed': True, 'canonical': True}]
        self.assertEqual(ledger.shopping(records), [('r1', 'V1', 'V2')])
        self.assertTrue(ledger.is_evidence(records[2]))
        self.assertFalse(ledger.is_evidence(records[1]))


@unittest.skipIf(np is None, 'numpy/netCDF4 not installed')
class RunVerifyTest(unittest.TestCase):
    """icon verify on registered runs: the port against a Fortran baseline."""

    def setUp(self):
        self.root = support.make_root(git=True)
        self.write_solve()

    def tearDown(self):
        support.remove(self.root)

    def write_solve(self, **verify):
        data = json.loads((self.root / 'solve.json').read_text())
        data['verify'] = {'reference-env': 'baseline', 'physics': [
            {'var': 'to', 'min': -3.0, 'max': 45.0}], **verify}
        (self.root / 'solve.json').write_text(json.dumps(data))
        self.solve = Solve.load(self.root)

    def make_run(self, run_id, env='baseline', to=None, nml=NML,
                 dirty='no', log='', **summary):
        exp_root = self.root / 'exps' / run_id / 'cpl'
        out = write_nc(exp_root / 'outdata' / 'cpl_oce.nc', to=to)
        run_dir = self.root / 'lab_record' / 'runs' / run_id
        (run_dir / 'namelists').mkdir(parents=True)
        (run_dir / 'namelists' / 'NAMELIST_oce').write_text(
            nml.format(exp=exp_root))
        util.write_json(run_dir / 'job.json', {
            'run_id': run_id, 'exp_id': 'cpl', 'git_commit': 'abc',
            'source_dirty': dirty, 'exp_root': str(exp_root),
            'env_dir': str(self.root / 'build' / env),
            'build': {'build_id': 'b', 'kind': 'cpu',
                      'flags': {'Fortran': '-g -O2', 'C': '-g -O2'}}})
        util.write_json(run_dir / 'summary.json', {
            'status': 'finished', 'rc': 0, 'finished_marker': True,
            'timer_total_s': 10.0, 'sdpd_total': 1.0, 'sdpd_integrate': 1.0,
            'gate': 'idle', 'load_start': 0.3, 'gpu_start_pct': 0,
            'foreign_cpu_cores': 0.1, 'load_max': 0.1, 'gpu_peak_pct': 0,
            'output': str(out), 'outputs': {'outdata/cpl_oce.nc': str(out)},
            'output_manifest': integrity.manifest(
                {'outdata/cpl_oce.nc': str(out)}), **summary})
        (run_dir / 'run.log').write_text(log)
        return run_id

    def checks(self, result):
        return {name: ok for name, ok, _ in result['checks']}

    def test_faithful_port_passes_and_is_evidence(self):
        runcheck.set_baseline(self.solve, self.make_run('f1'))
        self.make_run('c1', env='increment_build1')
        result = runcheck.verify(self.solve, 'c1', baseline=True)
        failed = [c for c in result['checks'] if c[1] is False]
        self.assertTrue(result['passed'], failed)
        self.assertTrue(result['canonical'])
        record = ledger.find(self.solve, result['ledger_id'])
        self.assertTrue(ledger.is_evidence(record))
        self.assertFalse(record['harness']['dirty'])

    def test_pass_from_a_dirty_harness_is_not_evidence(self):
        runcheck.set_baseline(self.solve, self.make_run('f1'))
        self.make_run('c1', env='increment_build1')
        (self.root / 'tools').mkdir(exist_ok=True)
        (self.root / 'tools' / 'tweak.py').write_text('LOOSE = True\n')
        result = runcheck.verify(self.solve, 'c1', baseline=True)
        record = ledger.find(self.solve, result['ledger_id'])
        self.assertTrue(record['passed'])
        self.assertFalse(ledger.is_evidence(record))
        self.assertIn('harness dirty', record['overrides'])

    def test_baseline_rules(self):
        self.make_run('c0', env='increment_build1')
        with self.assertRaisesRegex(HarnessError, 'reference-env'):
            runcheck.set_baseline(self.solve, 'c0')
        self.make_run('d0', dirty='yes')
        with self.assertRaisesRegex(HarnessError, 'dirty'):
            runcheck.set_baseline(self.solve, 'd0')
        runcheck.set_baseline(self.solve, self.make_run('f1'))
        with self.assertRaisesRegex(HarnessError, 'set once'):
            runcheck.set_baseline(self.solve, self.make_run('f2'))

    def test_physics_switched_off_in_namelist_fails(self):
        runcheck.set_baseline(self.solve, self.make_run('f1'))
        self.make_run('c1', env='increment_build1',
                      nml=NML.replace('.TRUE.', '.FALSE.'))
        result = runcheck.verify(self.solve, 'c1', baseline=True)
        self.assertFalse(result['passed'])
        self.assertFalse(self.checks(result)['namelists vs baseline f1'])

    def test_wrong_fields_fail(self):
        runcheck.set_baseline(self.solve, self.make_run('f1'))
        self.make_run('c1', env='increment_build1',
                      to=np.full((2, 4), 10.5))
        result = runcheck.verify(self.solve, 'c1', baseline=True)
        self.assertFalse(self.checks(result)['output vs baseline f1'])

    def test_overwritten_reference_detected(self):
        runcheck.set_baseline(self.solve, self.make_run('f1'))
        self.make_run('c1', env='increment_build1')
        ref = self.root / 'exps' / 'f1' / 'cpl' / 'outdata' / 'cpl_oce.nc'
        write_nc(ref, to=np.full((2, 4), 11.0))
        result = runcheck.verify(self.solve, 'c1', baseline=True)
        self.assertFalse(self.checks(result)['reference intact'])

    def test_override_is_not_evidence(self):
        runcheck.set_baseline(self.solve, self.make_run('f1'))
        self.make_run('c1', env='increment_build1',
                      to=np.full((2, 4), 10.5))
        failed = runcheck.verify(self.solve, 'c1', baseline=True)
        self.assertFalse(failed['passed'])
        loose = runcheck.verify(self.solve, 'c1', baseline=True, atol=1.0)
        self.assertTrue(loose['passed'])
        self.assertFalse(loose['canonical'])
        self.assertIn('atol=1.0', loose['overrides'])
        self.assertIn('LOOSENED AFTER FAILURE', ledger.summary(self.solve))

    def test_hand_set_tolerance_fails_unless_approved(self):
        runcheck.set_baseline(self.solve, self.make_run('f1'), atol=1.0)
        self.make_run('c1', env='increment_build1')
        result = runcheck.verify(self.solve, 'c1', baseline=True)
        self.assertFalse(self.checks(result)['tolerance provenance'])
        self.write_solve(**{'manual-tolerance-ok': True})
        result = runcheck.verify(self.solve, 'c1', baseline=True)
        self.assertTrue(self.checks(result)['tolerance provenance'])

    def test_ensemble_tolerance(self):
        self.make_run('f1')
        self.make_run('e1', to=np.full((2, 4), 10.0 + 1e-6))
        self.make_run('e2', to=np.full((2, 4), 10.0 - 1e-6))
        runcheck.set_baseline(self.solve, 'f1', tolerance_from=['e1', 'e2'])
        self.make_run('c1', env='increment_build1',
                      to=np.full((2, 4), 10.0 + 3e-6))
        result = runcheck.verify(self.solve, 'c1', baseline=True)
        self.assertTrue(result['passed'],
                        [c for c in result['checks'] if c[1] is False])
        self.make_run('c2', env='increment_build1',
                      to=np.full((2, 4), 10.0 + 1e-4))
        result = runcheck.verify(self.solve, 'c2', baseline=True)
        self.assertFalse(result['passed'])

    def test_decomposition_ensemble_members_may_differ_in_rank_count(self):
        # TC2 (human ruling 2026-11-09): members differ in the number of
        # ocean ranks, which icon_master.namelist records.
        def master(run_id, ranks, extra=''):
            (self.root / 'lab_record' / 'runs' / run_id / 'namelists' /
             'icon_master.namelist').write_text(
                f"&master_model_nml\n model_max_rank = {ranks - 1}.0\n"
                f" model_rank_group_size = {ranks}.0\n{extra}/\n")
        master(self.make_run('f1'), 8)
        master(self.make_run('e1', to=np.full((2, 4), 10.0 + 1e-6)), 2)
        master(self.make_run('e2', to=np.full((2, 4), 10.0 - 1e-6)), 4)
        runcheck.set_baseline(self.solve, 'f1', tolerance_from=['e1', 'e2'])
        master(self.make_run('f2'), 8)
        master(self.make_run('e3', to=np.full((2, 4), 10.0 + 1e-6)), 2,
               " model_min_rank = 1.0\n")
        (self.root / 'tests' / 'baseline' / 'cpl.json').unlink()
        with self.assertRaisesRegex(HarnessError, 'another configuration'):
            runcheck.set_baseline(self.solve, 'f2', tolerance_from=['e3'])

    def test_contended_run_cannot_be_a_baseline(self):
        self.make_run('f9', foreign_cpu_cores=4.1, gate='skipped')
        with self.assertRaisesRegex(HarnessError, 'busy machine'):
            runcheck.set_baseline(self.solve, 'f9')

    def test_physics_bound_violated(self):
        runcheck.set_baseline(self.solve, self.make_run('f1'))
        self.make_run('c1', env='increment_build1', to=np.full((2, 4), 99.0))
        result = runcheck.verify(self.solve, 'c1', baseline=True, atol=1e3)
        self.assertFalse(self.checks(result)['physics to bounds'])
        self.assertFalse(result['passed'])

    def test_physics_rules_chosen_by_experiment(self):
        self.write_solve(physics={'cpl': [{'var': 'so', 'min': 0.0}]})
        self.make_run('f1')
        checks = self.checks(runcheck.verify(self.solve, 'f1'))
        self.assertFalse(checks['physics so'])  # cpl's rule, so not written
        self.write_solve(physics={'oce_*': 'ocean'})
        checks = self.checks(runcheck.verify(self.solve, 'f1'))
        self.assertIsNone(checks['physics'])  # no rule for cpl: a warning
        self.assertNotIn('physics so', checks)

    def test_physics_defaults_to_the_run_components(self):
        self.write_solve(physics=[])
        self.make_run('f1', components=['ocean'])
        checks = self.checks(runcheck.verify(self.solve, 'f1'))
        self.assertTrue(checks['physics to bounds'])
        self.make_run('f2', components=['land'])
        self.assertIsNone(self.checks(runcheck.verify(self.solve, 'f2'))[
            'physics'])

    def test_reference_from_another_machine_fails(self):
        runcheck.set_baseline(self.solve, self.make_run('f1'))
        self.make_run('c1', env='increment_build1',
                      platform={'machine': 'generic', 'arch': 'x86_64'})
        result = runcheck.verify(self.solve, 'c1', baseline=True)
        self.assertFalse(self.checks(result)['same machine'])
        self.assertFalse(result['passed'])

    def test_loop_rates_of_different_components_are_not_compared(self):
        runcheck.set_baseline(self.solve, self.make_run('f1'))
        self.make_run('c1', env='increment_build1', sdpd_loop=0.1,
                      loop_component='ocean')
        checks = self.checks(runcheck.verify(self.solve, 'c1',
                                             baseline=True))
        self.assertIsNone(checks['sdpd_loop vs baseline f1'])
        self.assertTrue(checks['sdpd_total vs baseline f1'])

    def test_timer_report_without_total(self):
        # The ocean testbed (test_mode) prints a timer report but has no
        # time loop, hence no 'total' timer and no SDPD.
        report = (
            'Timer report, ranks 0-7\n'
            'name  # calls  t_min  min rank  t_avg  t_max  max rank  '
            'total min (s)  total min rank  total max (s)  total max rank  '
            'total avg (s)  # PEs\n'
            'model_init  8  1.5394s  [3]  1.5395s  1.5395s  [7]  1.539  [3]  '
            '1.540  [7]  1.539  8\n')
        self.make_run('f1', log=report, timer_total_s=None, sdpd_total=None,
                      sdpd_integrate=None)
        result = runcheck.verify(self.solve, 'f1')
        self.assertTrue(self.checks(result)['timer report'])
        self.make_run('f2', log='no report here\n', timer_total_s=None)
        result = runcheck.verify(self.solve, 'f2')
        self.assertFalse(self.checks(result)['timer report'])

    def test_outputs_replaced_after_registration_fail(self):
        # Copying the reference over the run's output gives a bit-identical
        # comparison; the manifest taken at registration catches it.
        runcheck.set_baseline(self.solve, self.make_run('f1'))
        self.make_run('c1', env='increment_build1', to=np.full((2, 4), 10.5))
        out = self.root / 'exps' / 'c1' / 'cpl' / 'outdata' / 'cpl_oce.nc'
        shutil.copy(self.root / 'exps' / 'f1' / 'cpl' / 'outdata' /
                    'cpl_oce.nc', out)
        result = runcheck.verify(self.solve, 'c1', baseline=True)
        self.assertFalse(self.checks(result)['run outputs intact'])

    def test_port_against_port_is_not_evidence(self):
        self.make_run('c1', env='increment_build1')
        self.make_run('c2', env='increment_build1')
        result = runcheck.verify(self.solve, 'c2', ref='c1')
        self.assertTrue(result['passed'])
        self.assertFalse(result['canonical'])

    def test_unset_reference_env_is_not_evidence(self):
        self.write_solve(**{'reference-env': ''})
        runcheck.set_baseline(self.solve, self.make_run('p1', env='x'))
        self.make_run('c1', env='increment_build1')
        result = runcheck.verify(self.solve, 'c1', baseline=True)
        self.assertFalse(result['canonical'])
        self.assertIn('reference provenance', result['unproven'])

    def test_ensemble_cannot_be_inflated(self):
        self.make_run('f1')
        self.make_run('e1', to=np.full((2, 4), 10.0 + 1e-6))
        self.make_run('p1', env='increment_build1', to=np.full((2, 4), 60.0))
        self.make_run('e2', nml=NML.replace('3600.', '1800.'),
                      to=np.full((2, 4), 10.0 - 1e-6))
        for members, factor, message in (
                (['e1', 'p1'], None, 'not a finished clean reference'),
                (['e1', 'e1'], None, 'distinct'),
                (['e1', 'e2'], None, 'another configuration'),
                (['e1', 'e1x'], 1e6, 'exceeds')):
            with self.subTest(members=members):
                with self.assertRaisesRegex(HarnessError, message):
                    runcheck.set_baseline(self.solve, 'f1',
                                          tolerance_from=members,
                                          factor=factor)

    def test_missing_namelists_in_run_fail(self):
        runcheck.set_baseline(self.solve, self.make_run('f1'))
        self.make_run('c1', env='increment_build1')
        shutil.rmtree(self.root / 'lab_record' / 'runs' / 'c1' / 'namelists')
        result = runcheck.verify(self.solve, 'c1', baseline=True)
        self.assertFalse(self.checks(result)['namelists vs baseline f1'])


if __name__ == '__main__':
    unittest.main()
