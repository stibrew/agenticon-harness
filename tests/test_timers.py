import unittest

from harness import components, timers

SAMPLE = """
 some output
 ------------------------------------------------------------------
 Timer report, rank 1
 name                      # calls   t_min      t_avg      t_max      total
 ------------------------------------------------------------------
 total                           1   2m10s      2m10s      2m10s      2m10s
 L ocean_timestep              15   7.98s      8.10s      8.40s      2m01s
 ------------------------------------------------------------------
 Timer report, rank 0
 name                      # calls   t_min      t_avg      t_max      total
 ------------------------------------------------------------------
 total                           1   1m10s      1m10s      1m10s      1m10s
 L model_init                    1   13.62s     13.62s     13.62s     13.62s
 L integrate_nh                270   0.08316s   0.17963s   2.16160s   48.50s
 L L nh_solve                  270   0.05s      0.10s      1.0s       27.1s
"""

# icon-2026.10's run template (ICON cfff867f1d) prefixes every line with a
# timestamp, and a report over several ranks ends in a '# PEs' column.
# Excerpt of run cpl_r2b4_gb10_ompi-20261104T213955Z, columns trimmed.
STAMPED = """
2026-11-04T21:48:50.188:  Timer report, ranks 1-16
2026-11-04T21:48:50.190:  name                              # calls   t_min          min rank   t_avg          t_max          max rank   total min (s)   total min rank   total max (s)   total max rank   total avg (s)   # PEs
2026-11-04T21:48:50.190:  total                             16              01m27s   [8]              01m27s         01m27s   [0]              87.473    [8]                    87.479    [0]                    87.476    16
2026-11-04T21:48:50.190:   L solve_ab                       240           0.01078s   [1]            0.03675s       0.14022s   [13]              0.504     [1]                     0.504    [1]                     0.504    16
2026-11-04T21:48:50.190:      L triv-t init                 16            0.00004s   [11]           0.00404s       0.00897s   [13]              0.000     [1]                     0.000    [1]                     0.000    16
2026-11-04T21:48:51.259:  Timer report
2026-11-04T21:48:51.263:  name                                    # calls   t_min          t_avg          t_max          total min (s)   total max (s)   total avg (s)
2026-11-04T21:48:51.263:  total                                   1               01m27s         01m27s         01m27s         87.857          87.857          87.857
2026-11-04T21:48:51.263:   L integrate_nh                         270           0.23737s       0.31484s        3.6635s         85.006          85.006          85.006
2026-11-04T21:48:51.263:      L nh_solve                          1350          0.01271s       0.01363s       0.03838s         18.394          18.394          18.394
"""


class ParseTimeTest(unittest.TestCase):

    def test_formats(self):
        self.assertEqual(timers.parse_time('13.62s'), 13.62)
        self.assertEqual(timers.parse_time('1m10s'), 70)
        self.assertEqual(timers.parse_time('1h02m'), 3720)
        self.assertEqual(timers.parse_time('1d01h'), 90000)
        self.assertEqual(timers.parse_time('250ms'), 0.25)
        self.assertEqual(timers.parse_time('00:01:14'), 74)
        self.assertEqual(timers.parse_time('12.5'), 12.5)

    def test_rejects_non_time(self):
        with self.assertRaises(ValueError):
            timers.parse_time('calls')


class ReportTest(unittest.TestCase):

    def test_two_reports_atmosphere_identified(self):
        reports = timers.parse_reports(SAMPLE)
        self.assertEqual(len(reports), 2)
        self.assertEqual(reports[1]['nh_solve'], 27.1)
        metrics = components.timer_metrics(reports)
        # The run's total is the coupled wall time, the longest report.
        self.assertEqual(metrics['timer_total_s'], 130)
        self.assertEqual(metrics['timer_loop_s'], 48.5)
        self.assertEqual(metrics['loop_component'], 'atmo')

    def test_timestamped_multi_rank_reports(self):
        reports = timers.parse_reports(STAMPED)
        self.assertEqual(len(reports), 2)
        self.assertEqual(reports[0]['total'], 87.476)
        self.assertEqual(reports[0]['solve_ab'], 0.504)
        self.assertEqual(reports[0]['triv-t init'], 0.0)
        self.assertEqual(reports[1]['nh_solve'], 18.394)
        metrics = components.timer_metrics(reports)
        self.assertEqual(metrics['timer_total_s'], 87.857)
        self.assertEqual(metrics['timer_loop_s'], 85.006)
        self.assertEqual(metrics['timers']['ocean'],
                         {'total': 87.476, 'loop': 87.476})
        ocean = components.timer_metrics(reports, 'ocean')
        self.assertEqual((ocean['loop_component'], ocean['timer_loop_s']),
                         ('ocean', 87.476))

    def test_per_pe_reports_use_pe0(self):
        # run_nml profiling_output = 2 (the Williamson shallow-water type):
        # one block per PE, in no fixed order, each row led by a thread
        # column and closed by a plain total.
        per_pe = """
2026-11-05T08:03:21.752:  Timer report of PE 1
2026-11-05T08:03:21.752:  th name                        # calls       t_min   t_average       t_max           t_total
2026-11-05T08:03:21.752:  ----------------------------------------------------------------------------------------------------
2026-11-05T08:03:21.752:  00 total                             1    0.11602s    0.11602s    0.11602s    0.11602s       0.11602
2026-11-05T08:03:21.752:  Timer report of PE 0
2026-11-05T08:03:21.752:  th name                        # calls       t_min   t_average       t_max           t_total
2026-11-05T08:03:21.752:  ----------------------------------------------------------------------------------------------------
2026-11-05T08:03:21.752:  00 write_restart                     2    0.00000s    0.00001s    0.00002s    0.00002s       0.00002
2026-11-05T08:03:21.752:  00  L write_restart_io               1    0.00000s    0.00000s    0.00000s    0.00000s       0.00000
2026-11-05T08:03:21.752:  00 total                             1    0.11575s    0.11575s    0.11575s    0.11575s       0.11575
"""
        reports = timers.parse_reports(per_pe)
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0]['total'], 0.11575)
        self.assertEqual(reports[0]['write_restart_io'], 0.0)
        metrics = components.timer_metrics(reports)
        self.assertEqual(metrics['timer_total_s'], 0.11575)
        # One unmarked report is the run's only component.
        self.assertEqual(metrics['timer_loop_s'], 0.11575)

    def test_no_report(self):
        metrics = components.timer_metrics(timers.parse_reports('nothing'))
        self.assertIsNone(metrics['timer_total_s'])
        self.assertEqual(metrics['loop_component'], '')


class ComponentsTest(unittest.TestCase):

    def test_components_from_namelist_files(self):
        self.assertEqual(components.from_namelists(
            ['icon_master.namelist', 'NAMELIST_oce']), ['ocean'])
        self.assertEqual(components.from_namelists(
            ['NAMELIST_cpl_lnd', 'NAMELIST_cpl_atm', 'NAMELIST_cpl_oce']),
            ['atmo', 'ocean', 'land'])
        self.assertEqual(components.from_namelists(['NAMELIST_atmosphere']),
                         [])


if __name__ == '__main__':
    unittest.main()
