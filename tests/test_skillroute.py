"""Skill routing: the hooks insist on the skill the work needs."""
import json
import re
import unittest
from unittest import mock

from harness import hooks, skillroute
from tests import support

HPC_SKILLS = ('hpc', 'node-performance', 'cache-optimization', 'mpi',
              'modern-cpp', 'fortran', 'openacc', 'kokkos', 'openmp',
              'tdd', 'code-maintainability', 'codebase-design',
              'improve-codebase-architecture', 'implement', 'wayfinder',
              'grilling', 'domain-modeling', 'spec-standards-review', 'ask-sid')


def skill_use(name):
    return {'type': 'assistant', 'message': {'role': 'assistant', 'content': [
        {'type': 'tool_use', 'id': 't', 'name': 'Skill',
         'input': {'skill': name}}]}}


class SkillRouteTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()
        for name in HPC_SKILLS + ('git',):
            path = self.root / 'skills' / name / 'SKILL.md'
            path.parent.mkdir(parents=True)
            path.write_text(f'---\nname: {name}\ndescription: x\n---\n')
        self.transcript = self.root / 'transcript.jsonl'
        self.transcript.write_text(json.dumps(
            {'type': 'user', 'message': {'role': 'user',
                                         'content': 'go'}}) + '\n')

    def tearDown(self):
        # A handler that raised was swallowed by handle(): fail the test.
        errors = self.root / '.harness' / 'hook-errors.log'
        try:
            self.assertFalse(errors.exists(), errors.exists()
                             and errors.read_text())
        finally:
            support.remove(self.root)

    def use(self, *names):
        with open(self.transcript, 'a') as f:
            for name in names:
                f.write(json.dumps(skill_use(name)) + '\n')

    def write(self, path, content, sid='s1'):
        return hooks.handle({
            'hook_event_name': 'PreToolUse', 'session_id': sid,
            'transcript_path': str(self.transcript), 'tool_name': 'Write',
            'tool_input': {'file_path': str(path), 'content': content}},
            self.root)

    def bash(self, command):
        return hooks.handle({
            'hook_event_name': 'PreToolUse', 'session_id': 's1',
            'transcript_path': str(self.transcript), 'tool_name': 'Bash',
            'tool_input': {'command': command}}, self.root)

    def test_routes_for_code(self):
        tmp = self.root / 'workspace' / 'tmp'
        self.assertCountEqual(skillroute.for_write(
            self.root, tmp / 'a.F90', '!$ACC PARALLEL LOOP\n'),
            ['fortran', 'openacc'])
        self.assertCountEqual(skillroute.for_write(
            self.root, tmp / 'k.cpp',
            'Kokkos::parallel_for(n, f);\nMPI_Allreduce(a, b);\n'),
            ['modern-cpp', 'code-maintainability', 'kokkos', 'mpi'])
        self.assertCountEqual(skillroute.for_write(
            self.root, tmp / 'o.cpp', '#pragma omp parallel for\n'),
            ['modern-cpp', 'code-maintainability', 'openmp'])
        self.assertCountEqual(skillroute.for_write(
            self.root, tmp / 'tests' / 'test_eos.cpp', 'int x;'),
            ['modern-cpp', 'tdd', 'code-maintainability'])
        self.assertCountEqual(skillroute.for_write(
            self.root, tmp / 'test_eos.py', 'x = 1'), ['tdd'])
        self.assertCountEqual(skillroute.for_write(
            self.root, tmp / 'tests' / 'notes.md', 'x'), [])
        self.assertCountEqual(skillroute.for_write(
            self.root, tmp / 'notes.md', '#pragma acc'), [])

    def test_existing_content_counts(self):
        path = self.root / 'workspace' / 'tmp' / 'kernel.f90'
        path.parent.mkdir(parents=True)
        path.write_text('  !$acc parallel loop\n  do i = 1, n\n')
        self.assertIn('openacc', skillroute.for_write(self.root, path,
                                                      'x = 1'))

    def test_write_denied_until_skill_activated(self):
        path = self.root / 'workspace' / 'tmp' / 'a.f90'
        code, _, err = self.write(path, '!$acc kernels\n')
        self.assertEqual(code, 2)
        self.assertIn('fortran, openacc', err)
        self.use('fortran')
        code, _, err = self.write(path, '!$acc kernels\n')
        self.assertEqual(code, 2)
        self.assertNotIn('fortran,', err)
        self.use('openacc')
        code, _, _ = self.write(path, '!$acc kernels\n')
        self.assertEqual(code, 0)

    def test_denial_text_does_not_count_as_activation(self):
        path = self.root / 'workspace' / 'tmp' / 'a.cpp'
        code, _, err = self.write(path, 'int f() { return 1; }\n')
        self.assertEqual(code, 2)
        with open(self.transcript, 'a') as f:
            f.write(json.dumps({'type': 'user', 'message': {
                'role': 'user', 'content': [{'type': 'tool_result',
                                             'content': err}]}}) + '\n')
        code, _, _ = self.write(path, 'int f() { return 1; }\n')
        self.assertEqual(code, 2)

    def test_slash_command_and_skill_file_read_count(self):
        with open(self.transcript, 'a') as f:
            f.write(json.dumps({'type': 'user', 'message': {
                'role': 'user',
                'content': '<command-name>/modern-cpp</command-name>'}})
                + '\n')
            f.write(json.dumps({'type': 'assistant', 'message': {
                'content': [{'type': 'tool_use', 'name': 'Read', 'input': {
                    'file_path': str(self.root / 'skills' / 'mpi' /
                                     'SKILL.md')}}]}}) + '\n')
            # Writing, grepping or partly reading a skill is not loading it.
            f.write(json.dumps({'type': 'assistant', 'message': {
                'content': [{'type': 'tool_use', 'name': 'Write', 'input': {
                    'file_path': str(self.root / 'skills' / 'kokkos' /
                                     'SKILL.md'), 'content': 'x'}},
                    {'type': 'tool_use', 'name': 'Bash', 'input': {
                        'command': 'grep x skills/openacc/SKILL.md'}},
                    {'type': 'tool_use', 'name': 'Read', 'input': {
                        'file_path': str(self.root / 'skills' / 'openmp' /
                                         'SKILL.md'), 'offset': 60}}]}})
                + '\n')
            # A command name quoted inside code an assistant writes.
            f.write(json.dumps({'type': 'assistant', 'message': {
                'content': [{'type': 'tool_use', 'name': 'Write', 'input': {
                    'file_path': 'x.py', 'content':
                        "'<command-name>/fortran</command-name>'"}}]}})
                + '\n')
        found = skillroute.loaded(self.root, 's1', self.transcript)
        self.assertEqual(found, {'modern-cpp', 'mpi'})

    def test_incremental_scan(self):
        self.assertEqual(skillroute.loaded(self.root, 's1', self.transcript),
                         set())
        self.use('kokkos')
        self.assertEqual(skillroute.loaded(self.root, 's1', self.transcript),
                         {'kokkos'})
        self.use('mpi')
        self.assertEqual(skillroute.loaded(self.root, 's1', self.transcript),
                         {'kokkos', 'mpi'})

    def test_subagent_activations_count(self):
        # Feedback 0.8.0: a worker that activated its skills was still
        # denied, because only the parent transcript was read.
        sub = self.root / 'transcript' / 'subagents'
        sub.mkdir(parents=True)
        (sub / 'agent-w3.jsonl').write_text(
            json.dumps(skill_use('modern-cpp')) + '\n')
        (sub / 'agent-w4.jsonl').write_text(
            json.dumps(skill_use('kokkos')) + '\n')
        self.assertEqual(skillroute.loaded(self.root, 's1', self.transcript),
                         {'modern-cpp', 'kokkos'})
        self.assertEqual(skillroute.loaded(self.root, 's2', self.transcript,
                                           'w3'), {'modern-cpp'})
        with open(sub / 'agent-w3.jsonl', 'a') as f:
            f.write(json.dumps(skill_use('mpi')) + '\n')
        self.assertEqual(skillroute.loaded(self.root, 's2', self.transcript,
                                           'w3'), {'modern-cpp', 'mpi'})

    def test_vanished_subagent_transcript_is_skipped(self):
        # 0.9.0 raised FileNotFoundError (hook-errors.log 2026-11-09) and
        # the hook denied the call.
        sub = self.root / 'transcript' / 'subagents'
        sub.mkdir(parents=True)
        gone = sub / 'agent-w9.jsonl'
        gone.write_text(json.dumps(skill_use('mpi')) + '\n')
        real_open = open

        def flaky_open(path, *args, **kwargs):
            if str(path) == str(gone):
                raise FileNotFoundError(path)
            return real_open(path, *args, **kwargs)

        with mock.patch('builtins.open', flaky_open):
            self.assertEqual(
                skillroute.loaded(self.root, 's1', self.transcript), set())

    def test_profiler_commands(self):
        code, _, err = self.bash('likwid-perfctr -C 0 -g L3 ./a.out')
        self.assertEqual(code, 2)
        self.assertIn('node-performance, cache-optimization', err)
        self.use('node-performance', 'cache-optimization')
        self.assertEqual(self.bash('likwid-perfctr -C 0 -g L3 ./a.out')[0],
                         0)
        self.assertEqual(self.bash('ls -l')[0], 0)

    def test_gate_modes(self):
        path = self.root / 'workspace' / 'tmp' / 'a.cpp'
        data = json.loads((self.root / 'solve.json').read_text())
        data['skills'] = {'gate': 'remind'}
        (self.root / 'solve.json').write_text(json.dumps(data))
        code, out, _ = self.write(path, 'int x;\n')
        self.assertEqual(code, 0)
        self.assertIn('modern-cpp', out)
        data['skills'] = {'gate': 'off'}
        (self.root / 'solve.json').write_text(json.dumps(data))
        self.assertEqual(self.write(path, 'int x;\n'), (0, '', ''))

    def test_no_transcript_no_gate(self):
        code, _, _ = hooks.handle({
            'hook_event_name': 'PreToolUse', 'session_id': 's1',
            'tool_name': 'Write', 'tool_input': {
                'file_path': str(self.root / 'workspace' / 'tmp' / 'a.cpp'),
                'content': 'int x;'}}, self.root)
        self.assertEqual(code, 0)

    def test_prompt_names_matching_skills(self):
        _, out, _ = hooks.handle({
            'hook_event_name': 'UserPromptSubmit', 'session_id': 's1',
            'prompt': 'Tune the MPI halo exchange and the L2 cache blocking '
                      'of the OpenACC kernels'}, self.root)
        for name in ('mpi', 'cache-optimization', 'openacc'):
            self.assertIn(name, out.splitlines()[1])
        self.assertIn('git', out.splitlines()[0])


class RepoSkillsTest(unittest.TestCase):
    """Every routed skill exists in the template, and every skill is named
    in AGENTS.md, so neither can drift out of use silently."""

    def test_routed_skills_exist(self):
        for route in skillroute.ROUTES:
            with self.subTest(skill=route.skill):
                self.assertTrue((support.REPO / 'skills' / route.skill /
                                 'SKILL.md').is_file())

    def test_every_skill_in_agents_md(self):
        text = (support.REPO / 'AGENTS.md').read_text()
        for name in skillroute.available(support.REPO):
            with self.subTest(skill=name):
                self.assertRegex(text, r'`' + re.escape(name) + r'`')

    def test_ask_sid_routes_to_every_skill(self):
        text = (support.REPO / 'skills' / 'ask-sid' / 'SKILL.md').read_text()
        for name in skillroute.available(support.REPO):
            if name == 'ask-sid':
                continue
            with self.subTest(skill=name):
                self.assertIn(f'`{name}`', text)


if __name__ == '__main__':
    unittest.main()
