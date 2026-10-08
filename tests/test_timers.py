import unittest

from harness import timers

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
        metrics = timers.atmosphere_metrics(SAMPLE)
        self.assertEqual(metrics['timer_total_s'], 70)
        self.assertEqual(metrics['timer_integrate_nh_s'], 48.5)

    def test_no_report(self):
        metrics = timers.atmosphere_metrics('nothing here')
        self.assertIsNone(metrics['timer_total_s'])


if __name__ == '__main__':
    unittest.main()
