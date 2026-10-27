import os
import re
import shutil
import unittest

from harness import guard, policy
from tests import support

DENY_SAMPLES = {'su': 'su - root', 'git * push *': 'git -C /x push origin'}


def _load_yaml(text):
    """Best-effort YAML frontmatter loader; returns None if yaml is absent."""
    try:
        import yaml
    except ImportError:
        return None
    # Frontmatter is the first `---` ... `---` block.
    m = re.search(r'^---\n(.*?)\n---\n', text, re.S | re.M)
    if not m:
        return None
    return yaml.safe_load(m.group(1))


class PolicyTest(unittest.TestCase):

    def test_repository_adapters_match_policy(self):
        self.assertEqual(policy.drift(support.REPO), [])

    def test_denied_commands_are_caught_by_the_guard(self):
        for command in policy.DENIED_COMMANDS:
            sample = DENY_SAMPLES.get(command, f'{command} x')
            with self.subTest(command=command):
                self.assertIsNotNone(guard.check_command(sample))

    def test_claude_gets_every_hook_event(self):
        claude = set(policy.claude_settings()['hooks'])
        self.assertEqual(claude, {e for e, _ in policy.HOOK_EVENTS})

    def test_opencode_build_agent_denies_win_over_allows(self):
        bash = policy.opencode_config()['agent']['build']['permission']['bash']
        keys = list(bash)
        self.assertEqual(keys[0], '*')
        self.assertGreater(keys.index('git push'), keys.index('git status'))
        self.assertEqual(bash['sudo *'], 'deny')
        self.assertEqual(bash['git * push'], 'deny')
        self.assertEqual(bash['git * push *'], 'deny')
        self.assertEqual(bash['tools/bin/*'], 'allow')

    def test_opencode_config_has_no_top_level_permission(self):
        self.assertNotIn('permission', policy.opencode_config())

    def test_opencode_config_env_overrides(self):
        env = {
            policy.OPENCODE_MODEL_ENV: 'my-provider/my-model',
            policy.OPENCODE_BASE_URL_ENV: 'http://127.0.0.1:9999/v1',
            policy.OPENCODE_API_KEY_ENV: 'secret-key',
            policy.OPENCODE_CRITIC_MODEL_ENV: 'other/critic',
        }
        old = {k: os.environ.get(k) for k in env}
        try:
            os.environ.update(env)
            cfg = policy.opencode_config()
            self.assertEqual(cfg['model'], 'my-provider/my-model')
            self.assertEqual(cfg['agent']['critic']['model'], 'other/critic')
            provider = cfg['providers']['my-provider']
            self.assertEqual(provider['options']['baseURL'],
                             'http://127.0.0.1:9999/v1')
            self.assertEqual(provider['options']['apiKey'], 'secret-key')
            self.assertIn('my-model', provider['models'])
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_opencode_config_is_self_contained(self):
        cfg = policy.opencode_config()
        self.assertIn('model', cfg)
        self.assertIn('default_agent', cfg)
        self.assertEqual(cfg['default_agent'], 'build')
        self.assertIn('agent', cfg)
        agents = cfg['agent']
        self.assertIn('build', agents)
        self.assertIn('explore', agents)
        self.assertIn('plan', agents)
        self.assertIn('critic', agents)
        self.assertEqual(agents['build']['mode'], 'primary')
        self.assertEqual(agents['build']['prompt'], '{file:../AGENTS.md}')
        self.assertEqual(agents['explore']['mode'], 'subagent')
        self.assertEqual(agents['critic']['mode'], 'subagent')
        self.assertIn('model', cfg)
        self.assertIn('providers', cfg)

    def test_opencode_shell_meta_patterns_are_denied(self):
        cfg = policy.opencode_config()
        build_bash = cfg['agent']['build']['permission']['bash']
        for pattern in policy.SHELL_META_PATTERNS:
            self.assertEqual(build_bash[pattern], 'deny',
                             f'{pattern} should be denied')

    def test_opencode_patterns_for_flagged_git_push(self):
        # `git * push *` should expand to both the exact form and the
        # trailing-wildcard form, so option-wrapped pushes are denied.
        patterns = policy._opencode_patterns('git * push *')
        self.assertIn('git * push', patterns)
        self.assertIn('git * push *', patterns)
        self.assertNotIn('git * push*', patterns)

    def test_opencode_agent_stub_yaml_is_valid(self):
        for agent in (support.REPO / 'agents').glob('*.md'):
            stub = (support.REPO / '.opencode' / 'agents' / agent.name)
            frontmatter = _load_yaml(stub.read_text())
            if frontmatter is None:
                self.skipTest('PyYAML not installed')
            with self.subTest(agent=agent.stem):
                self.assertEqual(frontmatter['mode'], 'subagent')
                self.assertIn('model', frontmatter)
                self.assertIn('temperature', frontmatter)
                self.assertIn('tools', frontmatter)
                self.assertIn('permission', frontmatter)
                self.assertEqual(frontmatter['permission'].get('edit'), 'deny')
                self.assertEqual(frontmatter['permission'].get('write'), 'deny')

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
            text = stub.read_text()
            with self.subTest(agent=agent.stem):
                self.assertTrue(stub.is_file())
                self.assertIn(f'agents/{agent.stem}.md', text)
                self.assertIn('mode: subagent', text)
                self.assertIn('model:', text)
                self.assertIn('temperature:', text)
                self.assertIn('tools:', text)
                self.assertIn('permission:', text)
                self.assertIn('edit: deny', text)
                self.assertIn('write: deny', text)


if __name__ == '__main__':
    unittest.main()
