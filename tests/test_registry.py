import unittest

from harness import registry
from tests import support


class RegistryTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()
        self.path = self.root / 'lab_record' / 'runs.csv'

    def tearDown(self):
        support.remove(self.root)

    def test_header_and_append(self):
        self.assertEqual(registry.header(self.path)[0], 'run_id')
        self.assertEqual(registry.last_run_id(self.path), '')
        registry.append(self.path, {'run_id': 'r1', 'status': 'finished',
                                    'sdpd_total': 41.23456789,
                                    'change': 'a, b', 'ignored': 'x'})
        rows = registry.rows(self.path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['run_id'], 'r1')
        self.assertEqual(rows[0]['change'], 'a, b')
        self.assertEqual(rows[0]['sdpd_total'], '41.2346')
        self.assertEqual(rows[0]['notes'], '')
        self.assertEqual(registry.last_run_id(self.path), 'r1')

    def test_stats_header_skips_comment(self):
        stats = self.root / 'session_stats.csv'
        self.assertEqual(registry.header(stats)[-1], 'human-interventions')
        registry.append(stats, {'session_id': 's1', 'tokens-in': 10})
        self.assertEqual(registry.rows(stats)[0]['tokens-in'], '10')

    def test_ensure_header(self):
        path = self.root / 'lab_record' / 'builds.csv'
        registry.ensure_header(path, ['build_id', 'status'])
        registry.ensure_header(path, ['other'])
        self.assertEqual(registry.header(path), ['build_id', 'status'])


if __name__ == '__main__':
    unittest.main()
