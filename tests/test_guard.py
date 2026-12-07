import os
import unittest
from pathlib import Path
from unittest import mock

from harness import guard, hooks
from tests import guard_corpus, support

class CorpusTest(unittest.TestCase):
    """Every row of tests/guard_corpus.py through the PreToolUse hook, with
    an empty allowed-scope.write and the root as the working directory."""

    @classmethod
    def setUpClass(cls):
        cls.root = support.make_root()

    @classmethod
    def tearDownClass(cls):
        support.remove(cls.root)

    def reason(self, command):
        return hooks._pre_tool_use_reason(
            {'tool_name': 'Bash', 'cwd': str(self.root),
             'tool_input': {'command': command}}, self.root)

    def test_denied(self):
        for command, about in guard_corpus.DENIED:
            with self.subTest(about=about, command=command):
                self.assertIsNotNone(self.reason(command))

    def test_allowed(self):
        for command, about in guard_corpus.ALLOWED:
            with self.subTest(about=about, command=command):
                self.assertIsNone(self.reason(command))

    def test_corpus_has_no_duplicate_rows(self):
        commands = [c for c, _ in guard_corpus.DENIED + guard_corpus.ALLOWED]
        self.assertEqual(len(commands), len(set(commands)))

    def test_reasons(self):
        self.assertEqual(guard.check_command('sudo ls'),
                         guard.DENIED_PRIVILEGE)
        self.assertEqual(guard.check_command('git push'), guard.DENIED_PUSH)
        self.assertEqual(guard.check_command('mpirun x'), guard.DENIED_RUN)
        self.assertIn('cannot read this command',
                      guard.check_command("echo 'open"))


class WriteScopeTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()

    def tearDown(self):
        support.remove(self.root)

    def test_always_writable_dirs_allowed(self):
        for path in ('lab_record/STATE.md', 'lab_record/log.md',
                     'workspace/output/best.md', 'workspace/tmp/x'):
            with self.subTest(path=path):
                self.assertIsNone(guard.check_write(self.root, path, []))

    def test_evidence_denied_in_every_session(self):
        # Verification reads these; an agent that could edit them could pass
        # any check. The scope does not lift it.
        for path in ('lab_record/runs/r1/summary.json',
                     'lab_record/builds/b1/job.json',
                     'lab_record/verify/r1/v1.json',
                     'lab_record/verify/quality/q1.json',
                     'tests/baseline/exp.json', 'lab_record/runs.csv',
                     'lab_record/builds.csv'):
            with self.subTest(path=path):
                reason = guard.check_write(self.root, path, ['lab_record/'])
                self.assertIn('verification evidence', reason)

    def test_evidence_lookalikes_allowed(self):
        for path in ('lab_record/runs.csv.md', 'lab_record/runsheet.md',
                     'tests/baseline_notes.md'):
            with self.subTest(path=path):
                self.assertIsNone(guard.evidence_name(self.root, path))

    def test_scope_write_allowed(self):
        scope = ['tools/build_and_run_icon/gb10-hybrid/mkexp/']
        self.assertIsNone(guard.check_write(
            self.root, 'tools/build_and_run_icon/gb10-hybrid/mkexp/a',
            scope))

    def test_outside_scope_denied(self):
        scope = ['tools/build_and_run_icon/gb10-hybrid/mkexp/']
        reason = guard.check_write(self.root, 'notes/scratch.md', scope)
        self.assertIsNotNone(reason)
        self.assertIn('allowed-scope.write', reason)

    def test_template_path_denied_for_a_task_session(self):
        # A path the template owns is denied even when it is outside no scope
        # named it; the message points at feedback or the scope.
        reason = guard.check_write(self.root, 'tools/harness/icon.py', [])
        self.assertIsNotNone(reason)
        self.assertIn('template path', reason)
        self.assertIn('allowed-scope.write', reason)

    def test_template_path_allowed_when_in_scope(self):
        # A task that legitimately needs a machine config lists it in scope.
        scope = ['tools/build_and_run_icon/gb10-hybrid/mkexp/']
        self.assertIsNone(guard.check_write(
            self.root, 'tools/build_and_run_icon/gb10-hybrid/mkexp/x', scope))

    def test_no_environment_switch_lifts_the_template_guard(self):
        with mock.patch.dict(os.environ, {'HARNESS_MAINTENANCE': '1'}):
            self.assertIsNotNone(guard.check_write(
                self.root, 'tools/harness/icon.py', []))

    def test_absolute_path_outside_denied(self):
        self.assertIsNotNone(guard.check_write(self.root, '/etc/passwd', []))

    def test_empty_path_allowed(self):
        self.assertIsNone(guard.check_write(self.root, '', []))


class CommandWriteTest(unittest.TestCase):
    """The shell forms the file-tool guard cannot see."""

    def setUp(self):
        self.root = support.make_root()

    def tearDown(self):
        support.remove(self.root)

    def test_shell_writes_to_evidence_denied(self):
        for command in ('echo x > lab_record/runs/r1/summary.json',
                        "sed -i 's/failed/finished/' lab_record/runs/r/summary.json",
                        'cp /tmp/b.json tests/baseline/exp.json',
                        'rm -rf lab_record/verify',
                        'tee -a lab_record/runs.csv'):
            with self.subTest(command=command):
                reason = guard.check_command_write(self.root, command)
                self.assertIn('verification evidence', reason)

    def test_reading_evidence_allowed(self):
        for command in ('cat lab_record/runs/r1/summary.json',
                        'grep x tests/baseline/exp.json > workspace/tmp/x'):
            with self.subTest(command=command):
                self.assertIsNone(guard.check_command_write(self.root,
                                                            command))

    def test_template_and_lab_record_shell_writes_are_not_this_check(self):
        # Template drift from the shell is caught by the dirty-harness rule
        # on the ledger, not by parsing every write form.
        for command in ('echo x > tools/harness/icon.py',
                        'echo x > lab_record/log.md',
                        'cp lab_record/runs/r1/summary.json workspace/tmp/',
                        'echo "rm lab_record/runs.csv"',
                        'sed s/a/b/ lab_record/runs.csv > workspace/tmp/x'):
            with self.subTest(command=command):
                self.assertIsNone(guard.check_command_write(self.root,
                                                            command))

    def test_shell_writes_inside_executed_strings(self):
        for command in ("bash -c 'rm -rf lab_record/verify'",
                        'echo x >| lab_record/builds.csv',
                        'dd if=/dev/zero of=tests/baseline/exp.json',
                        'sed --in-place s/a/b/ lab_record/runs.csv'):
            with self.subTest(command=command):
                self.assertIsNotNone(guard.check_command_write(self.root,
                                                               command))


if __name__ == '__main__':
    unittest.main()


class ShellPathsTest(unittest.TestCase):
    """Writes from the shell follow the Edit/Write rules; credential files
    are not read."""

    def setUp(self):
        self.root = support.make_root()
        self.scope = ['src/']

    def tearDown(self):
        support.remove(self.root)

    def check(self, command, cwd=None):
        return guard.check_shell_paths(self.root, command, self.scope,
                                       cwd or str(self.root))

    def test_writes_in_scope_allowed(self):
        for command in ('echo x > workspace/tmp/out.txt',
                        'tee -a lab_record/notes.md < x',
                        'cp a.f90 src/a.f90',
                        'sed -i s/a/b/ src/mo_x.f90',
                        'rm -rf workspace/tmp/build',
                        'make 2>/dev/null >/dev/null',
                        'ls 2>&1 | tee workspace/output/ls.txt',
                        'cat lab_record/STATE.md',
                        'cd workspace/tmp && echo x > y'):
            with self.subTest(command=command):
                self.assertIsNone(self.check(command))

    def test_writes_outside_scope_denied(self):
        for command in ('echo x > /etc/out.txt',
                        'echo x >> ~/.bashrc',
                        'cp x notes.md',
                        'sed -i s/a/b/ tools/harness/guard.py',
                        'rm -rf ~',
                        'rm -rf workspace/tmp/../../tools',
                        'mv src/a lib/a',
                        'curl -o bin/tool https://example.org/x',
                        'cd tools && rm harness/guard.py',
                        'echo x > "quoted dir/file"'):
            with self.subTest(command=command):
                self.assertIsNotNone(self.check(command))

    def test_system_tmp_allowed_unless_it_leads_into_the_repo(self):
        import tempfile
        self.assertIsNone(self.check('echo x > /tmp/agenticon-x.txt'))
        self.assertIsNone(self.check('mkdir -p /var/tmp/agenticon-x'))
        link = Path(tempfile.mkdtemp()) / 'tools'
        try:
            link.symlink_to(self.root / 'tools')
            self.assertIsNotNone(self.check(f'rm -rf {link}/harness'))
            self.assertIsNotNone(guard.check_write(
                self.root, str(link / 'harness' / 'x.py'), self.scope))
        finally:
            link.unlink()
            link.parent.rmdir()

    def test_relative_paths_start_at_the_cwd(self):
        cwd = str(self.root / 'workspace' / 'tmp')
        self.assertIsNone(self.check('echo x > out.txt', cwd))
        self.assertIsNotNone(self.check('echo x > ../../out.txt', cwd))

    def test_template_only_when_the_scope_names_it(self):
        command = 'sed -i s/a/b/ tools/harness/guard.py'
        self.assertIn('template path', self.check(command))
        self.assertIsNone(guard.check_shell_paths(
            self.root, command, ['tools/harness/'], str(self.root)))

    def test_evidence_denied_from_the_shell(self):
        reason = self.check('echo {} > lab_record/runs/r1/summary.json')
        self.assertIn('verification evidence', reason)

    def test_secret_files_not_read(self):
        for command in ('cat ~/.ssh/id_ed25519', 'base64 .env',
                        'grep -r x ~/.aws', 'cp ~/.netrc workspace/tmp/'):
            with self.subTest(command=command):
                self.assertEqual(self.check(command), guard.DENIED_SECRET)

    def test_is_secret(self):
        for path in ('~/.ssh/config', '~/.config/gh/hosts.yml',
                     '/proj/.env', '/proj/.env.local', '/x/server.pem',
                     '/proc/1/environ'):
            with self.subTest(path=path):
                self.assertTrue(guard.is_secret(path))
        for path in ('/proj/.env.example', '/proj/README.md',
                     '~/.ssh_notes.md', '/x/id_rsa.pub'):
            with self.subTest(path=path):
                self.assertFalse(guard.is_secret(path))
