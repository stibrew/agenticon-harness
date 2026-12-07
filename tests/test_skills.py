"""Every skill is named in AGENTS.md and routed by ask-sid."""
import re
import unittest

from tests import support

# Links an enabled extension added to skills/ are not core skills.
SKILLS = sorted(p.parent.name for p in
                (support.REPO / 'skills').glob('*/SKILL.md')
                if not p.parent.is_symlink())
EXTENSION_SKILLS = sorted(p.parent.name for p in
                          (support.REPO / 'extensions').glob(
                              '*/skills/*/SKILL.md'))


class RepoSkillsTest(unittest.TestCase):

    def test_every_skill_in_agents_md(self):
        text = (support.REPO / 'AGENTS.md').read_text()
        for name in SKILLS:
            with self.subTest(skill=name):
                self.assertRegex(text, r'`' + re.escape(name) + r'`')

    def test_ask_sid_routes_to_every_skill(self):
        text = (support.REPO / 'skills' / 'ask-sid' / 'SKILL.md').read_text()
        for name in SKILLS:
            if name != 'ask-sid':
                with self.subTest(skill=name):
                    self.assertIn(f'`{name}`', text)

    def test_ask_sid_routes_to_every_extension_skill(self):
        text = (support.REPO / 'skills' / 'ask-sid' / 'SKILL.md').read_text()
        for name in EXTENSION_SKILLS:
            with self.subTest(skill=name):
                self.assertIn(f'`{name}`', text)

    def test_frontmatter_names_match_directories(self):
        for path in [*(support.REPO / 'skills').glob('*/SKILL.md'),
                     *(support.REPO / 'extensions').glob('*/skills/*/SKILL.md')]:
            name = path.parent.name
            head = path.read_text()
            with self.subTest(skill=name):
                self.assertIn(f'\nname: {name}\n', head[:200])


if __name__ == '__main__':
    unittest.main()
