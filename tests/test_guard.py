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
    # Spellings the shell resolves to the same command.
    '/usr/bin/git push origin main',
    '\\git push',
    "git 'push' origin",
    'GIT_DIR=.git git push',
    'nice -n 5 git push',
    'env -u X git push',
    'x=push; git $x',
    'git -c alias.p=push p',
    'git config alias.p push',
    'git config --global url.x.insteadOf y',
    '/usr/bin/sudo ls',
    '/usr/bin/mpirun -n 2 ./icon',
    'bash ./exp.run_start',
    'git send-pack origin main',
    # Work that git may not bring back.
    'git reset --hard HEAD~1',
    'git clean -fdx',
    'git checkout .',
    'git checkout -f main',
    'git restore .',
    'git stash drop',
    'git branch -D work',
    # Credentials.
    'cat ~/.ssh/id_rsa',
    'cp $HOME/.git-credentials workspace/tmp/x',
    'echo $GH_TOKEN',
    'echo "${GITHUB_TOKEN}"',
    'printenv GH_TOKEN',
    'env',
    'env | grep ICON',
    'printenv',
    'cat /proc/self/environ',
    "python3 -c \"import os; print(os.environ['GH_TOKEN'])\"",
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
    "git commit -m 'never git push' -- lab_record",
    'git -c user.name=x -c user.email=y commit -m z',
    'git checkout -- src/mo_ocean.f90',
    'git restore --staged .',
    'git stash',
    'git clean -n',
    'git config --get alias.st',
    'printenv HOME',
    'env OMP_NUM_THREADS=4 ./a.out',
    'grep -rn GH_TOKEN docs/',
    "echo 'set $GH_TOKEN before running'",
    'make -j8 2>&1 | tail -5',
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
        for command in ('echo x > /tmp/out.txt',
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

    def test_relative_paths_start_at_the_cwd(self):
        cwd = str(self.root / 'workspace' / 'tmp')
        self.assertIsNone(self.check('echo x > out.txt', cwd))
        self.assertIsNotNone(self.check('echo x > ../../out.txt', cwd))

    def test_template_needs_maintenance(self):
        command = 'sed -i s/a/b/ tools/harness/guard.py'
        self.assertIn('template path', self.check(command))
        self.assertIsNone(guard.check_shell_paths(
            self.root, command, [], str(self.root), maintenance=True))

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
