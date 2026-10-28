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
            provider = cfg['provider']['my-provider']
            self.assertEqual(provider['options']['baseURL'],
                             'http://127.0.0.1:9999/v1')
            # The key is referenced, never written literally.
            self.assertEqual(provider['options']['apiKey'],
                             '{env:' + policy.OPENCODE_API_KEY_ENV + '}')
            self.assertIn('my-model', provider['models'])
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_opencode_config_includes_known_providers(self):
        cfg = policy.opencode_config()
        self.assertIn('sglang-curiosity', cfg['provider'])
        self.assertIn('sglang-leonardo', cfg['provider'])

    def test_opencode_sglang_leonardo_provider(self):
        provider = policy.opencode_config()['provider']['sglang-leonardo']
        self.assertEqual(provider['options']['baseURL'],
                         'http://host.docker.internal:18081/v1')
        # Per-provider API key so sglang-curiosity and sglang-leonardo can
        # use different credentials.
        self.assertEqual(provider['options']['apiKey'],
                         '{env:HARNESS_OPENCODE_SGLANG_LEONARDO_API_KEY}')
        models = provider['models']
        self.assertIn('glm-4.7', models)
        self.assertIn('qwen3.8-flash-next', models)

    def test_opencode_model_can_select_sglang_leonardo(self):
        env = {
            policy.OPENCODE_MODEL_ENV: 'sglang-leonardo/glm-4.7',
        }
        old = {k: os.environ.get(k) for k in env}
        try:
            os.environ.update(env)
            cfg = policy.opencode_config()
            self.assertEqual(cfg['model'], 'sglang-leonardo/glm-4.7')
            self.assertIn('glm-4.7', cfg['provider']['sglang-leonardo']['models'])
            # The non-active provider keeps its default endpoint.
            self.assertEqual(
                cfg['provider']['sglang-curiosity']['options']['baseURL'],
                'http://host.docker.internal:18080/v1')
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_opencode_provider_has_request_bounds(self):
        # A hung served model must not wedge the session: the provider carries
        # a full-request timeout, a time-to-first-byte timeout and a
        # between-chunks timeout by default.
        options = policy.opencode_config()['provider'][
            'sglang-curiosity']['options']
        self.assertEqual(options['timeout'],
                         int(policy.DEFAULT_OPENCODE_TIMEOUT_MS))
        self.assertEqual(options['headerTimeout'],
                         int(policy.DEFAULT_OPENCODE_HEADER_TIMEOUT_MS))
        self.assertEqual(options['chunkTimeout'],
                         int(policy.DEFAULT_OPENCODE_CHUNK_TIMEOUT_MS))

    def test_opencode_request_bound_env_overrides(self):
        env = {
            policy.OPENCODE_TIMEOUT_ENV: '9000',
            policy.OPENCODE_HEADER_TIMEOUT_ENV: '8000',
            policy.OPENCODE_CHUNK_TIMEOUT_ENV: '7000',
            policy.OPENCODE_MAX_RETRIES_ENV: '2',
        }
        old = {k: os.environ.get(k) for k in env}
        try:
            os.environ.update(env)
            options = policy.opencode_config()['provider'][
                'sglang-curiosity']['options']
            self.assertEqual(options['timeout'], 9000)
            self.assertEqual(options['headerTimeout'], 8000)
            self.assertEqual(options['chunkTimeout'], 7000)
            self.assertEqual(options['maxRetries'], 2)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_opencode_max_retries_omitted_when_unset(self):
        old = os.environ.pop(policy.OPENCODE_MAX_RETRIES_ENV, None)
        try:
            options = policy.opencode_config()['provider'][
                'sglang-curiosity']['options']
            self.assertNotIn('maxRetries', options)
        finally:
            if old is not None:
                os.environ[policy.OPENCODE_MAX_RETRIES_ENV] = old

    def test_subagents_have_a_step_limit(self):
        cfg = policy.opencode_config()
        for name in ('explore', 'plan', 'critic'):
            with self.subTest(agent=name):
                self.assertEqual(cfg['agent'][name]['steps'],
                                 int(policy.DEFAULT_OPENCODE_SUBAGENT_STEPS))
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
                self.assertIn('model', frontmatter)
                self.assertIn('temperature', frontmatter)
                self.assertIn('tools', frontmatter)
                self.assertIn('permission', frontmatter)
                self.assertEqual(frontmatter['permission'].get('edit'), 'deny')
                self.assertEqual(frontmatter['permission'].get('write'), 'deny')
                self.assertEqual(frontmatter['steps'],
                                 int(policy.DEFAULT_OPENCODE_SUBAGENT_STEPS))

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
