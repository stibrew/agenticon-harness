import contextlib
import json
import subprocess
import unittest
from unittest import mock

from harness import HarnessError, gitutil, labrecord, maintenance, registry
from tests import support


def git(repo, *args):
    subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t',
                    '-c', 'user.email=t@t', *args], check=True,
                   capture_output=True)


class FeedbackAndHarvestTest(unittest.TestCase):

    def setUp(self):
        self.boilerplate = support.make_root()
        (self.boilerplate / 'VERSION').write_text('0.1.0\n')
        self._skill(self.boilerplate, 'git', 'rules v1')
        (self.boilerplate / 'lab_record' / 'plan.md').write_text(
            labrecord.TEMPLATES['plan.md'])
        self.instance = support.make_root()
        (self.instance / 'VERSION').write_text('0.1.0\n')
        self._skill(self.instance, 'git', 'rules v1 amended')
        self._skill(self.instance, 'icon-tricks', 'how to read nvfortran')

    def tearDown(self):
        support.remove(self.boilerplate)
        support.remove(self.instance)

    @staticmethod
    def _skill(root, name, body):
        path = root / 'skills' / name / 'SKILL.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'---\nname: {name}\ndescription: {body}\n---\n'
                        f'# {name}\n{body}\n')

    def test_feedback_add_writes_frontmatter_and_logs(self):
        path = maintenance.feedback_add(
            self.instance, 'tools/harness/timers.py', 'fix',
            'Timer parser misses 1h02m', 'total was blank for run r1',
            evidence='r1')
        meta, body = maintenance.parse_frontmatter(path.read_text())
        self.assertEqual(meta['target'], 'tools/harness/timers.py')
        self.assertEqual(meta['version'], '0.1.0')
        self.assertEqual(meta['instance'], 'test')
        self.assertIn('# Timer parser misses 1h02m', body)
        self.assertIn('[learned] harness feedback',
                      labrecord.last_entries(self.instance, 1))
        with self.assertRaises(HarnessError):
            maintenance.feedback_add(self.instance, 'x', 'fix',
                                     'Timer parser misses 1h02m')
        with self.assertRaises(HarnessError):
            maintenance.feedback_add(self.instance, 'x', 'wish', 'y')

    def test_harvest_collects_feedback_and_skills_into_plan(self):
        maintenance.feedback_add(self.instance, 'tools/harness/timers.py',
                                 'fix', 'Timer parser misses 1h02m', 'body')
        (self.instance / '.harness').mkdir()
        (self.instance / '.harness' / 'hook-errors.log').write_text('boom\n')
        items, record = maintenance.harvest(self.boilerplate,
                                            [str(self.instance)])
        targets = sorted(i['target'] for i in items)
        self.assertEqual(targets, ['skills/git', 'skills/icon-tricks',
                                   'tools/harness/hooks.py',
                                   'tools/harness/timers.py'])
        kinds = {i['target']: i['kind'] for i in items}
        self.assertEqual(kinds['skills/git'], 'fix')
        self.assertEqual(kinds['skills/icon-tricks'], 'addition')
        self.assertTrue((record / 'items.json').is_file())
        self.assertTrue((record / 'timer-parser-misses-1h02m.md').is_file())
        staged = self.boilerplate / '.harness' / 'harvest'
        self.assertTrue(list(staged.glob('*/skills/icon-tricks/SKILL.md')))
        plan = (self.boilerplate / 'lab_record' / 'plan.md').read_text()
        self.assertIn('### Task 2: [harvest', plan)
        self.assertIn('### Task 6: [harvest', plan)
        self.assertIn('release', plan)
        self.assertIn('harness sync', plan)

    def test_harvest_with_nothing_new(self):
        self._skill(self.instance, 'git', 'rules v1')
        (self.instance / 'skills' / 'icon-tricks' / 'SKILL.md').unlink()
        items, record = maintenance.harvest(self.boilerplate,
                                            [str(self.instance)])
        self.assertEqual((items, record), ([], None))


class InitTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root(git=True)

    def tearDown(self):
        support.remove(self.root)

    def test_init_refuses_then_resets(self):
        registry.append(self.root / 'lab_record' / 'runs.csv',
                        {'run_id': 'r1', 'status': 'finished'})
        (self.root / 'lab_record' / 'STATE.md').write_text('# State\nused\n')
        with self.assertRaises(HarnessError):
            maintenance.init(self.root)
        maintenance.init(self.root, force=True)
        self.assertEqual(registry.rows(self.root / 'lab_record' / 'runs.csv'),
                         [])
        self.assertEqual((self.root / 'lab_record' / 'STATE.md').read_text(),
                         labrecord.TEMPLATES['STATE.md'])
        solve = json.loads((self.root / 'solve.json').read_text())
        self.assertEqual(solve['name'], '')
        self.assertEqual(solve['git']['user-name'], '')
        self.assertEqual((self.root / '.upstream').read_text().strip(),
                         gitutil.git(self.root, 'rev-parse', 'HEAD').strip())
        self.assertFalse((self.root / '.harness').exists())

    def test_init_force_leaves_nothing_of_the_last_issue(self):
        # icon_ocean_port#6: dod, PR record, ledger, deliverables and the
        # issue number survived init and would greet the next task.
        lab = self.root / 'lab_record'
        registry.append(lab / 'runs.csv', {'run_id': 'r1'})
        for rel in ('dod.md', 'dod-source.json', 'pr/pr.json',
                    'verify/ledger.jsonl', 'quality/q1.json'):
            (lab / rel).parent.mkdir(parents=True, exist_ok=True)
            (lab / rel).write_text('old\n')
        for rel in ('workspace/output/report.md', 'workspace/tmp/x/y.txt'):
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.root / rel).write_text('old\n')
        solve = json.loads((self.root / 'solve.json').read_text())
        solve['github'] = {'repo': 'o/r', 'issues': [6], 'milestone': 1,
                           'pr': {'required': ['x']}}
        solve['output'] = {'target-repo': './workspace/repo/r'}
        (self.root / 'solve.json').write_text(json.dumps(solve))
        maintenance.init(self.root, force=True)
        for rel in ('dod.md', 'dod-source.json', 'pr', 'verify', 'quality'):
            self.assertFalse((lab / rel).exists(), rel)
        for rel in ('workspace/output', 'workspace/tmp'):
            self.assertEqual([p.name for p in (self.root / rel).iterdir()],
                             ['.gitkeep'], rel)
        solve = json.loads((self.root / 'solve.json').read_text())
        # The repository stays; what belonged to the issue goes.
        self.assertEqual(solve['github'], {'repo': 'o/r'})
        self.assertEqual(solve['output']['target-repo'], './workspace/repo/r')

    def test_init_adds_no_remote(self):
        # The clone already has origin; init must not add another remote.
        before = gitutil.git(self.root, 'remote').split()
        maintenance.init(self.root)
        self.assertEqual(gitutil.git(self.root, 'remote').split(), before)
        self.assertNotIn('upstream', before)

    def test_init_on_a_bare_template_clone(self):
        # A fresh template clone has no instance files at all (they are
        # gitignored). init must create every one of them.
        root = support.bare_root(git=True)
        self.addCleanup(support.remove, root)
        self.assertFalse((root / 'solve.json').exists())
        self.assertFalse((root / 'lab_record').exists())
        maintenance.init(root)
        self.assertTrue((root / 'solve.json').is_file())
        self.assertEqual(maintenance.registry.header(
            root / 'lab_record' / 'runs.csv'), registry.RUN_COLUMNS)
        for name in ('STATE.md', 'log.md', 'plan.md'):
            self.assertTrue((root / 'lab_record' / name).is_file())
        for sub in ('runs', 'builds', 'backlog', 'harness-feedback',
                    'sessions'):
            self.assertTrue((root / 'lab_record' / sub).is_dir())
        self.assertTrue((root / 'session_stats.csv').is_file())
        solve = json.loads((root / 'solve.json').read_text())
        self.assertEqual(solve['name'], '')
        self.assertEqual(solve['definition-of-done'], [])


class UpgradeTest(unittest.TestCase):

    def setUp(self):
        self.upstream = support.make_root(git=True)
        self._write(self.upstream, 'VERSION', '0.1.0\n')
        self._write(self.upstream, 'skills/old/SKILL.md', 'old\n')
        self._write(self.upstream, 'tests/test_a.py', 'a\n')
        git(self.upstream, 'add', '-A')
        git(self.upstream, 'commit', '-q', '-m', 'Version 0.1.0')
        self.branch = gitutil.current_branch(self.upstream)
        self.instance = support.make_root()
        support.remove(self.instance)
        subprocess.run(['git', 'clone', '-q', str(self.upstream),
                        str(self.instance)], check=True)
        self._write(self.instance, 'tests/baseline/cpl.json', '{}\n')
        self._write(self.instance, 'skills/mine/SKILL.md', 'gained\n')
        state = self.instance / 'lab_record' / 'STATE.md'
        state.write_text(state.read_text() + 'local work\n')
        (self.instance / 'lab_record' / 'log.md').write_text('# Log\nmine\n')
        git(self.instance, 'add', '-A')
        git(self.instance, 'commit', '-q', '-m', 'Local work')
        # Upstream moves on: new version, a skill removed, a test added,
        # and its own lab record changed (which must never reach instances).
        self._write(self.upstream, 'VERSION', '0.2.0\n')
        (self.upstream / 'skills' / 'old' / 'SKILL.md').unlink()
        self._write(self.upstream, 'tests/test_b.py', 'b\n')
        (self.upstream / 'lab_record' / 'log.md').write_text('# Log\ntheirs\n')
        git(self.upstream, 'add', '-A')
        git(self.upstream, 'commit', '-q', '-m', 'Version 0.2.0')

    def tearDown(self):
        support.remove(self.upstream)
        support.remove(self.instance)

    @staticmethod
    def _write(root, rel, text):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def test_upgrade_replaces_owned_paths_only(self):
        result = maintenance.upgrade(self.instance, 'upstream', self.branch,
                                     url=str(self.upstream))
        self.assertTrue(result['updated'])
        self.assertEqual(result['version'], '0.2.0')
        self.assertFalse((self.instance / 'skills' / 'old').exists())
        self.assertTrue((self.instance / 'skills' / 'mine' /
                         'SKILL.md').is_file())
        self.assertTrue((self.instance / '.upstream').is_file())
        self.assertTrue((self.instance / 'tests' / 'test_b.py').is_file())
        self.assertTrue((self.instance / 'tests' / 'baseline' /
                         'cpl.json').is_file())
        self.assertIn('local work', (self.instance / 'lab_record' /
                                     'STATE.md').read_text())
        log = (self.instance / 'lab_record' / 'log.md').read_text()
        self.assertIn('mine', log)
        self.assertNotIn('theirs', log)
        self.assertIn('[upgrade] harness 0.1.0 -> 0.2.0', log)
        head = gitutil.git(self.instance, 'log', '-1', '--format=%an|%s')
        self.assertEqual(head.strip(),
                         'Test Agent|Upgrade harness 0.1.0 -> 0.2.0')
        self.assertEqual(gitutil.git(self.instance, 'status', '--porcelain',
                                     '--', 'skills', 'tests', 'VERSION'), '')
        again = maintenance.upgrade(self.instance, 'upstream', self.branch)
        self.assertFalse(again['updated'])

    def test_upgrade_refuses_dirty_owned_paths_and_missing_identity(self):
        self._write(self.instance, 'skills/old/SKILL.md', 'edited\n')
        with self.assertRaises(HarnessError):
            maintenance.upgrade(self.instance, 'upstream', self.branch,
                                url=str(self.upstream))
        git(self.instance, 'checkout', '--', 'skills/old/SKILL.md')
        solve = self.instance / 'solve.json'
        data = json.loads(solve.read_text())
        data['git'] = {'user-name': '', 'user-email': ''}
        solve.write_text(json.dumps(data))
        with self.assertRaises(HarnessError):
            maintenance.upgrade(self.instance, 'upstream', self.branch)

    def test_upgrade_leaves_gitignored_instance_files_alone(self):
        # A real template gitignores the instance files. Upgrade touches only
        # BOILERPLATE_PATHS, so untracked instance state must survive even
        # though upstream does not carry it.
        for rel in ('solve.json', 'lab_record/log.md', 'session_stats.csv'):
            git(self.instance, 'rm', '-q', '--cached', rel)
        (self.instance / '.gitignore').write_text(
            'solve.json\nlab_record/\nsession_stats.csv\ntests/baseline/\n')
        git(self.instance, 'add', '.gitignore')
        git(self.instance, 'commit', '-q', '-m', 'Untrack instance files')
        solve = json.loads((self.instance / 'solve.json').read_text())
        solve['name'] = 'live-task'
        (self.instance / 'solve.json').write_text(json.dumps(solve))
        result = maintenance.upgrade(self.instance, 'upstream', self.branch,
                                     url=str(self.upstream))
        self.assertTrue(result['updated'])
        self.assertTrue((self.instance / 'solve.json').is_file())
        self.assertTrue((self.instance / 'lab_record' / 'log.md').is_file())
        self.assertTrue((self.instance / 'session_stats.csv').is_file())
        self.assertEqual(json.loads(
            (self.instance / 'solve.json').read_text())['name'], 'live-task')


class PixiLockTest(unittest.TestCase):
    """check_pixi_lock is advisory: it warns, never fails init."""

    def setUp(self):
        self.root = support.make_root()

    def tearDown(self):
        support.remove(self.root)

    @contextlib.contextmanager
    def _pixi(self, returncode, which='/usr/bin/pixi'):
        def fake(cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, returncode, '', '')

        with mock.patch.object(maintenance.shutil, 'which',
                               return_value=which), \
                mock.patch.object(maintenance.subprocess, 'run',
                                  side_effect=fake):
            yield

    def test_no_manifest_is_silent(self):
        self.assertEqual(maintenance.check_pixi_lock(self.root), '')

    def test_missing_lock_warns(self):
        (self.root / 'pixi.toml').write_text('[workspace]\n')
        self.assertIn('pixi.lock is missing',
                      maintenance.check_pixi_lock(self.root))

    def test_stale_lock_warns(self):
        (self.root / 'pixi.toml').write_text('[workspace]\n')
        (self.root / 'pixi.lock').write_text('lock\n')
        with self._pixi(returncode=1):
            self.assertIn('stale', maintenance.check_pixi_lock(self.root))

    def test_good_lock_is_silent(self):
        (self.root / 'pixi.toml').write_text('[workspace]\n')
        (self.root / 'pixi.lock').write_text('lock\n')
        with self._pixi(returncode=0):
            self.assertEqual(maintenance.check_pixi_lock(self.root), '')

    def test_no_pixi_binary_is_silent(self):
        (self.root / 'pixi.toml').write_text('[workspace]\n')
        (self.root / 'pixi.lock').write_text('lock\n')
        with self._pixi(returncode=0, which=None), \
                mock.patch.object(maintenance.Path, 'home',
                                  return_value=self.root / 'nohome'):
            self.assertEqual(maintenance.check_pixi_lock(self.root), '')


if __name__ == '__main__':
    unittest.main()
