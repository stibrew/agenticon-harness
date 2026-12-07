"""Extensions: enabled in solve.json, skills linked, commands added."""
import json
import os
import shutil
import unittest

from harness import HarnessError, extensions, session
from tests import support


class ExtensionsTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root(git=True)
        shutil.copytree(support.REPO / 'extensions', self.root / 'extensions')
        (self.root / 'skills').mkdir(exist_ok=True)

    def tearDown(self):
        support.remove(self.root)

    def enable(self, names):
        path = self.root / 'solve.json'
        data = json.loads(path.read_text())
        data['extensions'] = names
        path.write_text(json.dumps(data))

    def test_off_by_default(self):
        self.assertEqual(extensions.enabled(self.root), [])
        self.assertEqual(extensions.commands(self.root, 'icon'), {})
        self.assertEqual(extensions.link_skills(self.root), [])

    def test_port_adds_its_commands(self):
        self.enable(['port'])
        self.assertEqual(sorted(extensions.commands(self.root, 'icon')),
                         ['portmap', 'quality'])
        self.assertEqual(extensions.commands(self.root, 'harness'), {})

    def test_unknown_extension_fails_and_adds_nothing(self):
        self.enable(['nowhere'])
        with self.assertRaisesRegex(HarnessError, 'have port'):
            extensions.enabled(self.root)
        self.assertEqual(extensions.commands(self.root, 'icon'), {})

    def test_session_start_links_and_unlinks_skills(self):
        self.enable(['port'])
        context = session.start(self.root, 's1')
        link = self.root / 'skills' / 'port-verification'
        self.assertTrue(link.is_symlink())
        self.assertTrue((link / 'SKILL.md').is_file())
        self.assertFalse(os.path.isabs(os.readlink(link)))
        self.assertIn('extension port', context)
        exclude = (self.root / '.git' / 'info' / 'exclude').read_text()
        self.assertIn('/skills/port-verification\n', exclude)
        self.enable([])
        session.start(self.root, 's2')
        self.assertFalse(link.exists() or link.is_symlink())

    def test_a_core_skill_is_never_replaced(self):
        (self.root / 'skills' / 'port-verification').mkdir()
        self.enable(['port'])
        with self.assertRaisesRegex(HarnessError, 'not an extension link'):
            extensions.link_skills(self.root)


if __name__ == '__main__':
    unittest.main()
