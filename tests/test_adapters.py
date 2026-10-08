import os
import re
import shutil
import unittest

from harness import guard, policy
from tests import support

DENY_SAMPLES = {'su': 'su - root', 'git * push *': 'git -C /x push origin'}


class PolicyTest(unittest.TestCase):

    def test_repository_adapters_match_policy(self):
        self.assertEqual(policy.drift(support.REPO), [])

    def test_denied_commands_are_caught_by_the_guard(self):
        for command in policy.DENIED_COMMANDS:
            sample = DENY_SAMPLES.get(command, f'{command} x')
            with self.subTest(command=command):
                self.assertIsNotNone(guard.check_command(sample))

    def test_every_runtime_gets_every_hook_event(self):
        claude = set(policy.claude_settings()['hooks'])
        openhands = {policy.OPENHANDS_EVENTS[e] for e in claude}
        self.assertEqual(set(policy.openhands_hooks()), openhands)
        self.assertEqual(claude, {e for e, _ in policy.HOOK_EVENTS})

    def test_opencode_denies_win_over_allows(self):
        bash = policy.opencode_config()['permission']['bash']
        keys = list(bash)
        self.assertEqual(keys[0], '*')
        self.assertGreater(keys.index('git push'), keys.index('git status'))
        self.assertEqual(bash['sudo *'], 'deny')
        self.assertEqual(bash['git * push*'], 'deny')
        self.assertEqual(bash['tools/bin/*'], 'allow')

    def test_sync_round_trip(self):
        root = support.make_root()
        try:
            shutil.copytree(support.REPO / 'agents', root / 'agents')
            (root / 'skills').mkdir()
            changed = policy.sync(root)
            self.assertIn('.claude/settings.json', changed)
            self.assertIn('.agents/skills', changed)
            self.assertEqual(os.readlink(root / '.claude' / 'skills'),
                             '../skills')
            self.assertEqual(policy.drift(root), [])
            self.assertEqual(policy.sync(root), [])
            stub = (root / '.opencode' / 'agents' / 'verifier.md').read_text()
            self.assertIn('agents/verifier.md', stub)
            self.assertIn('mode: subagent', stub)
        finally:
            support.remove(root)


class SkillsAndAgentsTest(unittest.TestCase):

    def test_skill_frontmatter(self):
        for skill_md in sorted((support.REPO / 'skills').glob('*/SKILL.md')):
            text = skill_md.read_text()
            with self.subTest(skill=skill_md.parent.name):
                name = re.search(r'^name:\s*(\S+)$', text, re.M)
                self.assertIsNotNone(name)
                self.assertEqual(name.group(1), skill_md.parent.name)
                self.assertRegex(name.group(1), r'^[a-z0-9]+(-[a-z0-9]+)*$')
                self.assertIsNotNone(
                    re.search(r'^description:\s*\S', text, re.M))

    def test_every_agent_has_an_opencode_stub(self):
        for agent in (support.REPO / 'agents').glob('*.md'):
            stub = support.REPO / '.opencode' / 'agents' / agent.name
            with self.subTest(agent=agent.stem):
                self.assertTrue(stub.is_file())
                self.assertIn(f'agents/{agent.stem}.md', stub.read_text())


if __name__ == '__main__':
    unittest.main()
