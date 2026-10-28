import unittest

from harness import icon, machine, util
from harness.config import Solve
from tests import support
from verification import runcheck

CFG = dict(machine.GATE_DEFAULTS, **{'checks': 2, 'interval-s': 1,
                                     'timeout-s': 5})
O1_O2 = {'Fortran': '-g -O1 -Mnofma', 'C': '-g -O2',
         'C++ ragnarok': '-g -O2 -Mnofma -Mnovect'}
O2_O2 = {'Fortran': '-g -O2 -Mnofma', 'C': '-g -O2',
         'C++ ragnarok': '-g -O2 -Mnofma -Mnovect'}
IDLE = {'gate': 'idle', 'load_start': 0.3, 'gpu_start_pct': 0,
        'foreign_cpu_cores': 0.1, 'gpu_peak_pct': 0}


class FlagsTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()

    def tearDown(self):
        support.remove(self.root)

    def test_build_flags(self):
        build = self.root / 'icon_cpu'
        (build / 'ragnarok' / 'build').mkdir(parents=True)
        (build / 'icon.mk').write_text(
            'FCFLAGS:= -Iinc -g -O1 -Mnofma -D__ICON__\nCFLAGS:= -g -O2\n')
        (build / 'ragnarok' / 'build' / 'CMakeCache.txt').write_text(
            'CMAKE_BUILD_TYPE:STRING=Release\n'
            'CMAKE_CXX_FLAGS:STRING=-g -O2 -I/usr/include\n'
            'CMAKE_CXX_FLAGS_RELEASE:STRING=-fast -O3 -DNDEBUG\n'
            'RGK_LAND_CXX_FLAGS:STRING=-Mnofma -Mnovect\n')
        flags = machine.build_flags(build)
        self.assertEqual(flags['Fortran'], '-g -O1 -Mnofma')
        self.assertEqual(flags['C++ ragnarok'],
                         '-g -O2 -fast -O3 -Mnofma -Mnovect')
        self.assertEqual(machine.opt_level(flags['C++ ragnarok']), '-O3')

    def test_mixed_levels(self):
        self.assertIn('-O1: Fortran', machine.mixed_levels(O1_O2))
        self.assertEqual(machine.mixed_levels(O2_O2), '')

    def test_flag_differences(self):
        self.assertEqual(machine.flag_differences(O2_O2, O1_O2),
                         ['Fortran -O2 vs -O1'])


class GateTest(unittest.TestCase):

    def _gate(self, loads, utils, check_gpu=True):
        clock = iter(range(100))
        return machine.wait_idle(CFG, check_gpu, read_load=iter(loads).__next__,
                                 read_gpu=iter(utils).__next__,
                                 sleep=lambda s: None,
                                 clock=lambda: next(clock))

    def test_waits_until_idle(self):
        result = self._gate([5.0, 0.2, 0.3], [0, 0, 0])
        self.assertEqual(result['gate'], 'idle')
        self.assertEqual(result['load_start'], 0.3)

    def test_busy_gpu_times_out(self):
        result = self._gate([0.1] * 10, [95] * 10)
        self.assertEqual(result['gate'], 'timeout')

    def test_cpu_run_ignores_gpu(self):
        result = self._gate([0.1] * 10, [95] * 10, check_gpu=False)
        self.assertEqual(result['gate'], 'idle')

    def test_contention(self):
        self.assertEqual(machine.contention('cpu', IDLE, CFG), [])
        busy = dict(IDLE, foreign_cpu_cores=4.2, gpu_peak_pct=95)
        reasons = machine.contention('cpu', busy, CFG)
        self.assertEqual(len(reasons), 2)
        self.assertEqual(machine.contention('gpu', dict(IDLE, gpu_peak_pct=95),
                                            CFG), [])
        self.assertIn('no machine-state record',
                      machine.contention('cpu', {}, CFG)[0])

    def test_load_sampler(self):
        sampler = machine.LoadSampler(interval=0.1)
        sampler.start()
        result = sampler.stop()
        self.assertGreaterEqual(result['foreign_cpu_cores'], 0.0)


class TimingCheckTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()
        self.solve = Solve.load(self.root)

    def tearDown(self):
        support.remove(self.root)

    def _run(self, run_id, flags, machine_state):
        run_dir = self.root / 'lab_record' / 'runs' / run_id
        util.write_json(run_dir / 'job.json', {
            'run_id': run_id, 'exp_id': 'e', 'git_commit': 'abc',
            'source_dirty': 'no',
            'build': {'build_id': 'b', 'kind': 'cpu', 'flags': flags}})
        util.write_json(run_dir / 'summary.json', {
            'status': 'finished', 'timer_total_s': 10.0, 'sdpd_total': 1.0,
            **machine_state})

    def _timing(self, result):
        return [c for c in result['checks'] if c[0] == 'timing comparable'][0]

    def test_mixed_levels_warn_or_fail(self):
        self._run('r1', O1_O2, IDLE)
        self.assertIsNone(self._timing(runcheck.verify(self.solve, 'r1'))[1])
        result = runcheck.verify(self.solve, 'r1', timing=True)
        self.assertFalse(self._timing(result)[1])
        self.assertFalse(result['passed'])

    def test_clean_pair(self):
        self._run('r1', O2_O2, IDLE)
        self._run('r2', O2_O2, IDLE)
        result = runcheck.verify(self.solve, 'r2', ref='r1', timing=True)
        self.assertTrue(self._timing(result)[1])

    def test_flags_and_load_differ_from_ref(self):
        self._run('r1', O2_O2, IDLE)
        self._run('r2', O2_O2, dict(IDLE, foreign_cpu_cores=5.0))
        self._run('r3', O1_O2, IDLE)
        detail = self._timing(runcheck.verify(self.solve, 'r1', ref='r2'))[2]
        self.assertIn('other load used 5.0', detail)
        detail = self._timing(runcheck.verify(self.solve, 'r1', ref='r3'))[2]
        self.assertIn('Fortran -O2 vs -O1', detail)


class ProvenanceTest(unittest.TestCase):

    def setUp(self):
        self.src = support.make_root(git=True)
        self.env = support.make_root()

    def tearDown(self):
        support.remove(self.src)
        support.remove(self.env)

    def test_stamp_wins_over_checkout(self):
        util.write_json(icon.stamp_path(self.env, 'cpu'), {
            'build_id': 'build-1', 'kind': 'cpu', 'git_commit': 'd9f6e26',
            'source_dirty': 'no', 'branch': 'agent/x', 'flags': O1_O2})
        state, build = icon._run_provenance(self.src, self.env, 'cpu')
        self.assertEqual(state['git_commit'], 'd9f6e26')
        self.assertEqual(build['build_id'], 'build-1')
        self.assertNotEqual(build['checkout_commit'], 'd9f6e26')

    def test_no_stamp_falls_back_to_checkout(self):
        state, build = icon._run_provenance(self.src, self.env, 'gpu')
        self.assertEqual(build, {})
        self.assertTrue(state['git_commit'])


if __name__ == '__main__':
    unittest.main()
