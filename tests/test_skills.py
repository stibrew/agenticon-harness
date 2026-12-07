"""Every skill and agent is named in AGENTS.md."""
import re
import unittest

from tests import support

# Links an enabled extension added to skills/ are not core skills.
SKILLS = sorted(p.parent.name for p in
                (support.REPO / 'skills').glob('*/SKILL.md')
                if not p.parent.is_symlink())
AGENTS = sorted(p.stem for p in (support.REPO / 'agents').glob('*.md'))


class RepoSkillsTest(unittest.TestCase):

    def test_every_skill_in_agents_md(self):
        text = (support.REPO / 'AGENTS.md').read_text()
        for name in SKILLS:
            with self.subTest(skill=name):
                self.assertRegex(text, r'`' + re.escape(name) + r'`')

    def test_every_extension_skill_in_its_readme(self):
        for path in (support.REPO / 'extensions').glob('*/skills/*/SKILL.md'):
            readme = (path.parents[2] / 'README.md').read_text()
            with self.subTest(skill=path.parent.name):
                self.assertIn(f'`{path.parent.name}`', readme)

    def test_every_agent_in_agents_md(self):
        agents_md = (support.REPO / 'AGENTS.md').read_text()
        for name in AGENTS:
            with self.subTest(agent=name):
                self.assertIn(f'`{name}`', agents_md)

    def test_frontmatter_names_match_directories(self):
        for path in [*(support.REPO / 'skills').glob('*/SKILL.md'),
                     *(support.REPO / 'extensions').glob('*/skills/*/SKILL.md')]:
            name = path.parent.name
            head = path.read_text()
            with self.subTest(skill=name):
                self.assertIn(f'\nname: {name}\n', head[:200])


if __name__ == '__main__':
    unittest.main()
