"""harness.shell: the reader behind the command guard."""
import unittest

from harness import shell


def commands(text):
    return [[w.raw for w in s.words] for s in shell.parse(text)]


class ParseTest(unittest.TestCase):

    def test_separators_and_quotes(self):
        self.assertEqual(commands('a "b c" && d; e | f\ng'),
                         [['a', 'b c'], ['d'], ['e'], ['f'], ['g']])

    def test_a_quoted_newline_does_not_end_the_command(self):
        self.assertEqual(commands('git commit -m "one\n\ntwo" && ls'),
                         [['git', 'commit', '-m', 'one\n\ntwo'], ['ls']])

    def test_comments(self):
        self.assertEqual(commands("ls # it's a comment\npwd"),
                         [['ls'], ['pwd']])
        self.assertEqual(commands('echo a#b'), [['echo', 'a#b']])

    def test_substitutions_follow_their_command(self):
        self.assertEqual(commands('echo "$(a b)" `c` <(d)'),
                         [['echo', '$(a b)', '`c`', '<(d)'], ['a', 'b'],
                          ['c'], ['d']])

    def test_heredoc_body_is_not_commands(self):
        simples = shell.parse("cat > f <<'EOF'\nsudo ls\nEOF\npwd")
        self.assertEqual([[w.raw for w in s.words] for s in simples],
                         [['cat'], ['pwd']])
        self.assertEqual(simples[0].redirects[1].body, 'sudo ls')
        self.assertTrue(simples[0].redirects[1].body_quoted)

    def test_unquoted_heredoc_runs_its_substitutions(self):
        self.assertEqual(commands('cat <<EOF\n$(rm x)\nEOF'),
                         [['cat'], ['rm', 'x']])

    def test_redirections(self):
        simple = shell.parse('make 2>&1 >out.log </dev/null &>>all')[0]
        self.assertEqual([(r.op, r.target.raw) for r in simple.redirects],
                         [('>&', '1'), ('>', 'out.log'), ('<', '/dev/null'),
                          ('&>>', 'all')])

    def test_arithmetic_and_conditions_are_not_redirections(self):
        for text in ('if (( n > 3 )); then ls; fi', '[[ a > b ]] && ls',
                     'x=$(( 8 >> 2 ))'):
            with self.subTest(text=text):
                self.assertFalse(any(s.redirects for s in shell.parse(text)))

    def test_ansi_quotes_are_decoded(self):
        self.assertEqual(commands("$'\\x67it' push"), [['git', 'push']])

    def test_pipes_are_marked(self):
        first, second = shell.parse('echo x | sh')
        self.assertFalse(first.piped)
        self.assertTrue(second.piped)

    def test_word_parts(self):
        word = shell.parse('echo "$HOME/x"${Y:-z}\'$Q\'')[0].words[1]
        self.assertEqual(word.parts, [('lit', ''), ('var', 'HOME'),
                                      ('lit', '/x'), ('dyn', '${Y:-z}'),
                                      ('lit', '$Q')])
        self.assertIsNone(word.literal)

    def test_unreadable_text_raises(self):
        for text in ("echo 'open", 'echo "open', 'echo $(open', 'echo `open',
                     'echo >'):
            with self.subTest(text=text):
                with self.assertRaises(shell.Unparsed):
                    shell.parse(text)


if __name__ == '__main__':
    unittest.main()
