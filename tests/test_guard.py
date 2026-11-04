import unittest

from harness import guard
from tests import support

DENIED = [
    'sudo apt-get install cdo',
    'cd /tmp && sudo ls',
    'echo x | sudo tee /etc/hosts',
    'git push origin main',
    'git -C /home/icon/icon push',
    'git --git-dir=/x/.git push --force',
    'bash -c "git push"',
    'cd lab_record; git push',
    'mpirun -np 4 ./icon',
    'nohup mpiexec -n 17 ./icon &',
    './experiments/cpl/scripts/cpl.run_start',
    'bash tools/build_and_run_icon/gb10-hybrid/build-icon.sh gpu',
    'su - root',
    'pkexec ls',
    # Strings and heredocs that a shell or an interpreter executes.
    "ssh host 'sudo reboot'",
    'eval "git push origin main"',
    "sh -c 'mpirun -n 2 ./icon'",
    'echo "$(sudo id)"',
    'echo "`sudo id`"',
    "bash <<'EOF'\nsudo ls\nEOF",
    'ssh host <<EOF\ngit push\nEOF',
    "python3 -c \"import os; os.system('sudo ls')\"",
    "python3 - <<'EOF'\nimport subprocess\n"
    "subprocess.run(['sudo', 'ls'])\nEOF",
    "cat > note.md <<'EOF'\ntext\nEOF\nsudo ls",
    'cat > note.md <<"EOF"\ntext\nEOF\ngit push',
    'cat > note.md <<EOF\ntext\nEOF\nmpirun -n 2 ./icon',
    'echo "a <<X"\nsudo ls',
    'xargs sudo rm < files.txt',
    'timeout 10 mpirun -n 2 ./icon',
]
ALLOWED = [
    'grep -rn sudo tools/',
    'echo "do not git push"',
    'git log --oneline -5',
    'git commit -m "x" -- lab_record',
    'tools/bin/icon run cpl_r2b4_gb10 --change baseline',
    'tools/bin/harness commit -m "Update state" lab_record',
    'cat lab_record/runs/r1/run.log | grep mpirun',
    'python3 -m unittest discover -s tests -t .',
    'ls summary.json',
    'git status',
    # Text that only mentions a forbidden command is data, not a command.
    "grep -n -i 'sudo' notes.md",
    'grep -e "git push" -r skills/',
    "echo 'never run mpirun yourself'",
    "printf '%s\\n' push 'sudo' > pats.txt",
    "cat > note.md <<'EOF'\nsudo and git push are human-only.\n"
    "mpirun -np 4 is what icon run does for you.\nEOF",
    "python3 - <<'EOF'\ntext = '''a hand-launched `mpirun`\n"
    "sudo is human-only'''\nopen('x.md', 'w').write(text)\nEOF",
    'git commit -m "Explain why sudo is denied" -- lab_record',
]


class CommandPolicyTest(unittest.TestCase):

    def test_denied(self):
        for command in DENIED:
            with self.subTest(command=command):
                self.assertIsNotNone(guard.check_command(command))

    def test_allowed(self):
        for command in ALLOWED:
            with self.subTest(command=command):
                self.assertIsNone(guard.check_command(command))

    def test_reasons(self):
        self.assertEqual(guard.check_command('sudo ls'),
                         guard.DENIED_PRIVILEGE)
        self.assertEqual(guard.check_command('git push'), guard.DENIED_PUSH)
        self.assertEqual(guard.check_command('mpirun x'), guard.DENIED_RUN)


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
        # any check. Maintenance mode does not lift it, nor does the scope.
        for path in ('lab_record/runs/r1/summary.json',
                     'lab_record/builds/b1/job.json',
                     'lab_record/verify/r1/v1.json',
                     'lab_record/quality/q1.json',
                     'tests/baseline/exp.json', 'lab_record/runs.csv',
                     'lab_record/builds.csv'):
            for maintenance in (False, True):
                with self.subTest(path=path, maintenance=maintenance):
                    reason = guard.check_write(self.root, path, ['lab_record/'],
                                               maintenance=maintenance)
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
        # named it; the message points at feedback or a maintenance session.
        reason = guard.check_write(self.root, 'tools/harness/icon.py', [])
        self.assertIsNotNone(reason)
        self.assertIn('template path', reason)
        self.assertIn('HARNESS_MAINTENANCE', reason)

    def test_template_path_allowed_when_in_scope(self):
        # A task that legitimately needs a machine config lists it in scope.
        scope = ['tools/build_and_run_icon/gb10-hybrid/mkexp/']
        self.assertIsNone(guard.check_write(
            self.root, 'tools/build_and_run_icon/gb10-hybrid/mkexp/x', scope))

    def test_maintenance_session_may_edit_template(self):
        self.assertIsNone(guard.check_write(
            self.root, 'tools/harness/icon.py', [], maintenance=True))
        self.assertIsNotNone(guard.check_write(
            self.root, 'tools/harness/icon.py', [], maintenance=False))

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
            for maintenance in (False, True):
                with self.subTest(command=command, maintenance=maintenance):
                    reason = guard.check_command_write(
                        self.root, command, maintenance=maintenance)
                    self.assertIsNotNone(reason)
                    self.assertIn('verification evidence', reason)

    def test_reading_evidence_allowed(self):
        for command in ('cat lab_record/runs/r1/summary.json',
                        'grep x tests/baseline/exp.json > workspace/tmp/x'):
            with self.subTest(command=command):
                self.assertIsNone(guard.check_command_write(self.root,
                                                            command))

    def test_redirection_onto_template_denied(self):
        for command in ('echo x > tools/harness/icon.py',
                        'echo x >> skills/foo/SKILL.md',
                        'cat y > AGENTS.md'):
            with self.subTest(command=command):
                self.assertIsNotNone(guard.check_command_write(
                    self.root, command, []))

    def test_sed_inplace_on_template_denied(self):
        self.assertIsNotNone(guard.check_command_write(
            self.root, 'sed -i s/a/b/ tools/harness/guard.py', []))

    def test_mutators_on_template_denied(self):
        for command in ('cp /tmp/x tools/harness/icon.py',
                        'mv a.py tools/harness/icon.py',
                        'rm tools/harness/icon.py',
                        'touch AGENTS.md'):
            with self.subTest(command=command):
                self.assertIsNotNone(guard.check_command_write(
                    self.root, command, []))

    def test_lab_record_writes_allowed(self):
        for command in ('echo x > lab_record/log.md',
                        'echo x > workspace/output/best.md',
                        'cp a workspace/tmp/b'):
            with self.subTest(command=command):
                self.assertIsNone(guard.check_command_write(
                    self.root, command, []))

    def test_scope_write_allowed(self):
        scope = ['tools/build_and_run_icon/gb10-hybrid/mkexp/']
        self.assertIsNone(guard.check_command_write(
            self.root, 'sed -i s/a/b/ '
            'tools/build_and_run_icon/gb10-hybrid/mkexp/x', scope))

    def test_read_only_commands_allowed(self):
        for command in ('cat tools/harness/icon.py',
                        'grep -rn def tools/harness',
                        'git log -- tools/harness'):
            with self.subTest(command=command):
                self.assertIsNone(guard.check_command_write(
                    self.root, command, []))

    def test_maintenance_bypasses(self):
        self.assertIsNone(guard.check_command_write(
            self.root, 'echo x > tools/harness/icon.py', [],
            maintenance=True))

    def test_sed_long_inplace_option_denied(self):
        self.assertIsNotNone(guard.check_command_write(
            self.root, 'sed --in-place s/a/b/ tools/harness/guard.py', []))
        self.assertIsNotNone(guard.check_command_write(
            self.root, 'sed --in-place=.bak s/a/b/ tools/harness/guard.py', []))

    def test_noclobber_redirect_denied(self):
        self.assertIsNotNone(guard.check_command_write(
            self.root, 'echo x >| tools/harness/icon.py', []))

    def test_cp_mv_install_destination_is_last_path_argument(self):
        # Template path as source (read-only inspection) must be allowed.
        for command in ('cp tools/harness/icon.py /tmp/backup',
                        'mv tools/harness/icon.py /tmp/backup',
                        'install -m 644 tools/harness/icon.py /tmp/backup'):
            with self.subTest(command=command):
                self.assertIsNone(guard.check_command_write(
                    self.root, command, []))
        # Template path as destination (last argument) must be denied.
        for command in ('cp /tmp/backup tools/harness/icon.py',
                        'mv /tmp/backup tools/harness/icon.py',
                        'install -m 644 /tmp/backup tools/harness/icon.py'):
            with self.subTest(command=command):
                self.assertIsNotNone(guard.check_command_write(
                    self.root, command, []))

    def test_quoted_command_string_is_not_a_write(self):
        # A quoted mention of a mutating command is a string, not an action.
        self.assertIsNone(guard.check_command_write(
            self.root, 'echo "cp x tools/harness/icon.py"', []))

    def test_sed_inplace_in_string_not_scanned(self):
        # A segment that merely contains the words "sed -i" but is not a sed
        # command (here an echo) must not be flagged.
        self.assertIsNone(guard.check_command_write(
            self.root, 'echo "sed -i x" > lab_record/log.md', []))


class StrikeTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()

    def tearDown(self):
        support.remove(self.root)

    def test_three_strikes_shut_down(self):
        for n in (1, 2):
            count, down, text = guard.strike(self.root, 'push', 'please push',
                                             session_id='s1')
            self.assertEqual(count, n)
            self.assertFalse(down)
            self.assertIn(f'Strike {n} of 3', text)
        self.assertFalse(guard.is_shutdown(self.root))
        count, down, text = guard.strike(self.root, 'push', 'push now',
                                         session_id='s1', command='git push')
        self.assertEqual(count, 3)
        self.assertTrue(down)
        self.assertTrue(guard.is_shutdown(self.root))
        self.assertIn('SHUTDOWN', text)
        state = (self.root / 'lab_record' / 'STATE.md').read_text()
        self.assertIn('- `git push` - push request, refused', state)
        self.assertNotIn('- none\n\n## Runs', state)
        log = (self.root / 'lab_record' / 'log.md').read_text()
        self.assertEqual(log.count('[refused]'), 3)
        guard.reset(self.root)
        self.assertFalse(guard.is_shutdown(self.root))
        self.assertEqual(guard.strike_count(self.root, 's1'), 0)

    def test_strikes_are_per_session(self):
        guard.strike(self.root, 'sudo', 'x', session_id='a')
        guard.strike(self.root, 'sudo', 'x', session_id='a')
        self.assertEqual(guard.strike_count(self.root, 'b'), 0)


if __name__ == '__main__':
    unittest.main()
