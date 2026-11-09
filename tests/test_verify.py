import unittest

from tests import support
from verification import compare, logcheck

try:
    import numpy as np
except ImportError:  # the suite still runs without the scientific stack
    np = None

LOG = """
 atm_procs: 1
 MPI_Init done
 Timer report, rank 0
 total   1   10s 10s 10s 10s
 Script run successfully: OK
"""
BAD_LOG = """
 value is NaN at step 3
 MPI_ABORT was invoked on rank 0
"""


class LogCheckTest(unittest.TestCase):

    def test_good(self):
        result = logcheck.check_text(LOG)
        self.assertTrue(result['finished_marker'])
        self.assertTrue(result['has_timer_report'])
        self.assertFalse(result['aborted'])
        self.assertEqual(result['nan_lines'], [])

    def test_new_run_template_completion(self):
        # Tail of run omip_r2b4_gb10_n8-20261104T215404Z (ICON cfff867f1d).
        result = logcheck.check_text(
            '2026-11-04T21:57:46.014: finish.status: OK\n'
            '2026-11-04T21:57:46.015: finish_oce.status: OK\n'
            '2026-11-04T21:57:46.015: Experiment finished successfully\n')
        self.assertTrue(result['finished_marker'])
        self.assertFalse(result['aborted'])

    def test_bad(self):
        result = logcheck.check_text(BAD_LOG)
        self.assertFalse(result['finished_marker'])
        self.assertTrue(result['aborted'])
        self.assertEqual(len(result['nan_lines']), 1)

    def test_ic_reader_missing_value_is_not_a_nan(self):
        # run.log of ocean-cp1-20261109T120114Z (OMIP, PHC3 initial state).
        result = logcheck.check_text(
            '2026-11-09T12:04:06.703:  Tread miss=  T                       NaN\n'
            '2026-11-09T12:04:06.706:  oceInitCond :init_cell_3D_variable_'
            'fromFile:  miss value=                       NaN  T\n'
            ' mo_ocean_ab_timestepping: max vn = NaN\n')
        self.assertEqual(result['nan_lines'],
                         ['mo_ocean_ab_timestepping: max vn = NaN'])


@unittest.skipIf(np is None, 'numpy not installed')
class CompareTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()
        self.ref = self._write('ref.nc', 0.0)
        self.close = self._write('close.nc', 1e-9)
        self.far = self._write('far.nc', 1e-2)

    def tearDown(self):
        support.remove(self.root)

    def _write(self, name, offset):
        import netCDF4
        path = self.root / name
        with netCDF4.Dataset(path, 'w') as ds:
            ds.createDimension('cell', 4)
            ds.createDimension('lev', 2)
            t = ds.createVariable('temp', 'f8', ('lev', 'cell'))
            t[:] = np.arange(8.0).reshape(2, 4) + 270.0 + offset
            s = ds.createVariable('label', str, ('cell',))
            s[:] = np.array(['a', 'b', 'c', 'd'], dtype=object)
        return path

    def test_within_tolerance(self):
        result = compare.compare_outputs(self.ref, self.close, rtol=1e-6)
        self.assertTrue(result['passed'])
        group = result['groups'][compare.ROOT_GROUP]
        self.assertEqual(group['variables']['temp']['n_mismatch'], 0)
        self.assertNotIn('label', group['variables'])

    def test_outside_tolerance(self):
        result = compare.compare_outputs(self.ref, self.far, rtol=1e-6)
        self.assertFalse(result['passed'])
        group, name, entry = compare.worst(result)
        self.assertEqual(name, 'temp')
        self.assertEqual(entry['n_mismatch'], 8)
        self.assertAlmostEqual(entry['max_abs'], 1e-2)


if __name__ == '__main__':
    unittest.main()
