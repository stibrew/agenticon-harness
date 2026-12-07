"""build-icon.sh against a stand-in ICON tree and machine profile.

The configure script records its arguments and writes a Makefile that
creates bin/icon, so the script's own logic runs: the profile's kinds, the
wrapper call, ICON_CONFIGURE_EXTRA quoting and the copied run inputs.
"""
import os
import shutil
import subprocess
import unittest

from tests import support

SCRIPT = support.REPO / 'tools' / 'build_and_run_icon' / 'build-icon.sh'
CONFIGURE = '''#!/bin/sh
echo "$*" > config.args
printf 'all:\\n\\tmkdir -p bin && touch bin/icon && chmod +x bin/icon\\n' > Makefile
'''


@unittest.skipUnless(shutil.which('make') and shutil.which('git'),
                     'needs make and git')
class BuildScriptTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()
        icon = self.root / 'icon'
        for d in ('run/mkexp', 'data', 'vertical_coord_tables', 'scripts'):
            (icon / d).mkdir(parents=True)
        for f in ('make_runscripts', 'run/standard_x', 'run/exp.x',
                  'run/exp.x.in'):
            (icon / f).write_text('')
        (icon / 'configure').write_text(CONFIGURE)
        (icon / 'configure').chmod(0o755)
        self.machine = self.root / 'machine'
        self.machine.mkdir()
        wrapper = self.machine / 'configure'
        wrapper.write_text('#!/bin/sh\nk=$1; shift\n'
                           'exec "$ICON_DIR/configure" "KIND=$k" "$@"\n')
        wrapper.chmod(0o755)
        (self.machine / 'env.sh').write_text(
            'MPICC=cc; MPICXX=c++; COMPILER_TAG=fake-1; DEFAULT_JOBS=1\n')
        (self.machine / 'profile.json').write_text('{"kinds": ["gpu"]}')
        self.env = {**os.environ, 'ICON_SRC': str(icon), 'SKIP_SOURCE': '1'}

    def tearDown(self):
        support.remove(self.root)

    def build(self, step, **env):
        return subprocess.run(
            ['bash', str(SCRIPT), '-m', str(self.machine), '-d',
             str(self.root / 'env'), step], env={**self.env, **env},
            capture_output=True, text=True)

    def test_builds_a_kind_of_the_profile(self):
        result = self.build('gpu', ICON_CONFIGURE_EXTRA="'--with-x=a b'")
        self.assertEqual(result.returncode, 0, result.stderr)
        build = self.root / 'env' / 'build_dir' / 'icon_gpu_fake-1'
        self.assertTrue((build / 'bin' / 'icon').is_file())
        self.assertEqual((build / 'config.args').read_text().strip(),
                         'KIND=gpu --with-x=a b')
        self.assertTrue((build / 'run' / 'exp.x').is_file())
        self.assertFalse((build / 'run' / 'exp.x.in').exists())
        self.assertTrue((build / 'run' / 'mkexp').is_symlink())
        self.assertTrue((build / 'data').is_symlink())

    def test_refuses_a_kind_the_profile_lacks(self):
        result = self.build('cpu')
        self.assertEqual(result.returncode, 2)
        self.assertIn('builds gpu, not cpu', result.stderr)
        self.assertFalse((self.root / 'env' / 'py_env').exists())

    def test_needs_a_source_tree(self):
        result = self.build('gpu', ICON_SRC=str(self.root / 'nowhere'))
        self.assertEqual(result.returncode, 1)
        self.assertIn('ICON_SRC', result.stderr)


if __name__ == '__main__':
    unittest.main()
