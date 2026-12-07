"""Artifact emission: a session's state as one persistable directory."""
import json
import unittest

from harness import artifact, guard, registry
from harness.config import Solve
from tests import support


class ArtifactTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root(solve={
            'name': 'demo', 'icon': {}, 'git': {},
            'output': {'target-repo': ''}})
        (self.root / 'pixi.toml').write_text(
            '[workspace]\nname = "x"\nversion = "9.9.9"\n')
        registry.append(self.root / 'lab_record' / 'runs.csv', {
            'run_id': 'demo-1', 'exp_id': 'e', 'status': 'finished',
            'sdpd_total': 1.0})
        (self.root / 'lab_record' / 'runs' / 'demo-1').mkdir(parents=True)
        (self.root / 'lab_record' / 'runs' / 'demo-1' / 'summary.json'
         ).write_text('{}')
        (self.root / 'lab_record' / 'runs' / 'demo-1' / 'run.log'
         ).write_text('big ephemeral log\n')
        out = self.root / 'workspace' / 'output'
        out.mkdir(parents=True, exist_ok=True)
        (out / 'best.md').write_text('# best\n')
        self.solve = Solve.load(self.root)

    def tearDown(self):
        support.remove(self.root)

    def test_default_target_is_workspace_output(self):
        self.assertEqual(artifact.artifact_root(self.solve),
                         self.root / 'workspace' / 'output')

    def test_target_repo_override(self):
        root = support.make_root(solve={
            'name': 'demo', 'icon': {}, 'git': {},
            'output': {'target-repo': '../impl-repo'}})
        self.addCleanup(support.remove, root)
        solve = Solve.load(root)
        self.assertEqual(artifact.artifact_root(solve),
                         (root / '../impl-repo').resolve())

    def test_emit_writes_tree_and_provenance(self):
        out, info = artifact.emit(self.solve, 's1')
        self.assertTrue((out / 'solve.json').is_file())
        self.assertTrue((out / 'lab_record' / 'log.md').is_file())
        self.assertTrue((out / 'lab_record' / 'runs.csv').is_file())
        self.assertTrue((out / 'deliverables' / 'best.md').is_file())
        prov = json.loads((out / 'provenance.json').read_text())
        self.assertEqual(prov['task'], 'demo')
        self.assertEqual(prov['session_id'], 's1')
        self.assertEqual(prov['harness_version'], '9.9.9')
        self.assertEqual(prov['run_ids'], ['demo-1'])
        self.assertIn('harness_git_commit', prov)

    def test_guard_denials_of_the_session_are_carried(self):
        state = self.root / '.harness'
        state.mkdir(exist_ok=True)
        (state / guard.DENIALS_FILE).write_text(
            json.dumps({'session': 's1', 'input': 'git push'}) + '\n'
            + json.dumps({'session': 's0', 'input': 'sudo ls'}) + '\n')
        out, _ = artifact.emit(self.solve, 's1')
        lines = (out / guard.DENIALS_FILE).read_text().splitlines()
        self.assertEqual([json.loads(l)['input'] for l in lines],
                         ['git push'])
        prov = json.loads((out / 'provenance.json').read_text())
        self.assertEqual(prov['guard_denials'], 1)

    def test_ephemeral_files_are_not_copied(self):
        out, _ = artifact.emit(self.solve, 's1')
        self.assertFalse((out / 'lab_record' / 'runs' / 'demo-1' /
                          'run.log').exists())
        self.assertTrue((out / 'lab_record' / 'runs' / 'demo-1' /
                         'summary.json').is_file())

    def test_no_runs_omits_registries(self):
        out, _ = artifact.emit(self.solve, 's1', include_runs=False)
        self.assertFalse((out / 'lab_record' / 'runs').exists())

    def test_emit_is_idempotent(self):
        out, _ = artifact.emit(self.solve, 's1')
        (out / 'extra.txt').write_text('stale')
        artifact.emit(self.solve, 's1')
        self.assertFalse((out / 'extra.txt').exists())

    def test_emit_to_explicit_dest(self):
        dest = self.root / 'somewhere' / 'else'
        out, _ = artifact.emit(self.solve, 's1', dest=dest)
        self.assertEqual(out, dest.resolve())
        self.assertTrue((dest / 'provenance.json').is_file())

    def test_emit_under_the_deliverables_does_not_recurse(self):
        # Feedback 0.9.0: --to workspace/output/... copied the artifact into
        # itself; the local artefacts of pr prepare are never deliverables.
        output = self.root / 'workspace' / 'output'
        (output / 'artefacts' / 'issue-1').mkdir(parents=True)
        (output / 'artefacts' / 'issue-1' / 'old.md').write_text('old\n')
        out, _ = artifact.emit(self.solve, 's1', dest=output / 'here')
        self.assertTrue((out / 'deliverables' / 'best.md').is_file())
        self.assertFalse((out / 'deliverables' / 'here').exists())
        self.assertFalse((out / 'deliverables' / 'artefacts').exists())

    def test_session_id_is_required(self):
        from harness import HarnessError
        with self.assertRaises(HarnessError):
            artifact.emit(self.solve, '')


if __name__ == '__main__':
    unittest.main()
