import os
import re
import shutil
import unittest
from unittest import mock

from harness import guard, policy
from tests import support

DENY_SAMPLES = {'su': 'su - root', 'git * push *': 'git -C /x push origin',
                'git config alias*': 'git config alias.p push',
                'git -c alias*': 'git -c alias.p=push p'}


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


def opencode_env(**values):
    """Patch HARNESS_OPENCODE_<KEY> variables for one test."""
    return mock.patch.dict(os.environ, {f'HARNESS_OPENCODE_{k}': v
                                        for k, v in values.items()})


class PolicyTest(unittest.TestCase):

    def test_repository_adapters_match_policy(self):
        self.assertEqual(policy.drift(support.REPO), [])

    def test_rendered_adapters_validate(self):
        # D11: a policy bug once emitted the wrong key and `drift` still
        # passed, because drift compares the file to the same policy. The
        # rendered config must at least parse as JSON.
        rendered = policy.rendered(support.REPO)
        import json as _json
        for rel, text in rendered.items():
            if rel.endswith('.json'):
                with self.subTest(rel=rel):
                    _json.loads(text)

    def test_validate_rejects_bad_json(self):
        root = support.make_root()
        try:
            (root / '.opencode').mkdir()
            (root / '.opencode' / 'opencode.json').write_text('{not json')
            problems = policy.validate(root)
            self.assertTrue(any('invalid JSON' in p for p in problems))
        finally:
            support.remove(root)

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

    def test_opencode_config_uses_the_singular_provider_key(self):
        # The opencode build here rejects the plural key with
        # "Unrecognized key: providers", which breaks every generated session.
        cfg = policy.opencode_config()
        self.assertIn('provider', cfg)
        self.assertNotIn('providers', cfg)

    def test_opencode_config_env_overrides(self):
        with opencode_env(MODEL='my-provider/my-model',
                          BASE_URL='http://127.0.0.1:9999/v1',
                          CRITIC_MODEL='other/critic'):
            cfg = policy.opencode_config()
        self.assertEqual(cfg['model'], 'my-provider/my-model')
        self.assertEqual(cfg['agent']['critic']['model'], 'other/critic')
        provider = cfg['provider']['my-provider']
        self.assertEqual(provider['options']['baseURL'],
                         'http://127.0.0.1:9999/v1')
        self.assertEqual(provider['options']['apiKey'],
                         '{env:HARNESS_OPENCODE_API_KEY}')
        self.assertIn('my-model', provider['models'])
        self.assertIn('sglang-curiosity', cfg['provider'])

    def test_opencode_model_selects_a_known_provider(self):
        with opencode_env(MODEL='sglang-leonardo/glm-4.7'):
            cfg = policy.opencode_config()
        leonardo = cfg['provider']['sglang-leonardo']
        self.assertEqual(leonardo['options']['apiKey'],
                         '{env:HARNESS_OPENCODE_SGLANG_LEONARDO_API_KEY}')
        self.assertIn('glm-4.7', leonardo['models'])
        self.assertEqual(
            cfg['provider']['sglang-curiosity']['options']['baseURL'],
            'http://host.docker.internal:18080/v1')

    def test_opencode_provider_request_bounds(self):
        # A hung served model must not wedge the session.
        options = policy.opencode_config()['provider'][
            'sglang-curiosity']['options']
        self.assertEqual((options['timeout'], options['headerTimeout'],
                          options['chunkTimeout']), (300000, 120000, 120000))
        self.assertNotIn('maxRetries', options)
        with opencode_env(TIMEOUT_MS='9000', MAX_RETRIES='2'):
            options = policy.opencode_config()['provider'][
                'sglang-curiosity']['options']
        self.assertEqual((options['timeout'], options['maxRetries']),
                         (9000, 2))

    def test_subagents_have_a_step_limit(self):
        cfg = policy.opencode_config()
        for name in ('explore', 'plan', 'critic'):
            with self.subTest(agent=name):
                self.assertEqual(cfg['agent'][name]['steps'],
                                 50)
        self.assertNotIn('steps', cfg['agent']['build'])

    def test_readonly_agents_can_run_the_verifier_procedure(self):
        # agents/verifier.md needs `icon status` and `icon verify`; the opencode
        # stub must allow them or the verifier cannot do its job.
        for command in ('tools/bin/icon status *', 'tools/bin/icon verify *'):
            with self.subTest(command=command):
                self.assertIn(command, policy.READONLY_ALLOWED_COMMANDS)
        for agent in ('explore', 'plan', 'critic'):
            bash = policy.opencode_config()['agent'][agent]['permission']['bash']
            self.assertEqual(bash['tools/bin/icon verify *'], 'allow')
            self.assertEqual(bash['tools/bin/icon status *'], 'allow')

    def test_readonly_agents_cannot_launch_or_commit(self):
        # Job-launching and write commands must stay denied for subagents.
        # verifier/plan-review are file stubs, not entries in the agent block.
        for name in ('verifier', 'plan-review'):
            stub = (support.REPO / '.opencode' / 'agents' /
                    f'{name}.md').read_text()
            with self.subTest(agent=name):
                self.assertIn('"tools/bin/icon verify *": allow', stub)
                self.assertNotIn('"tools/bin/icon build', stub)
                self.assertNotIn('"tools/bin/icon run', stub)
                self.assertNotIn('"tools/bin/harness commit', stub)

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
        self.assertIn('provider', cfg)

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
                # The calling session's model, never a pinned one.
                self.assertNotIn('model', frontmatter)
                self.assertIn('temperature', frontmatter)
                self.assertIn('tools', frontmatter)
                self.assertIn('permission', frontmatter)
                self.assertEqual(frontmatter['permission'].get('edit'), 'deny')
                self.assertEqual(frontmatter['permission'].get('write'), 'deny')
                self.assertEqual(frontmatter['steps'],
                                 50)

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
                self.assertNotIn('model:', text)
                self.assertIn('temperature:', text)
                self.assertIn('tools:', text)
                self.assertIn('permission:', text)
                self.assertIn('edit: deny', text)
                self.assertIn('write: deny', text)


if __name__ == '__main__':
    unittest.main()
