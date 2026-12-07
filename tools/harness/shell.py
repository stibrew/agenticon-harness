"""A small shell reader for the command guard.

`parse(text)` turns a Bash command line (several lines, quotes, heredocs,
command substitutions, redirections) into the flat list of simple commands
that would run, in order, including those inside `$(...)`, backquotes,
`<(...)` and unquoted heredoc bodies. It raises `Unparsed` for text it
cannot read; the guard denies such a command instead of guessing.

It is not a shell: it does not expand anything. A `Word` keeps its parts
(literal text, a variable, something only the shell can compute) so the
guard can resolve what it knows (`$HOME`, `$PWD`, a variable assigned
earlier in the same command, a `for` list) and treat the rest as unknown.
"""
import re
from dataclasses import dataclass, field

MAX_DEPTH = 8
_OPERATOR_CHARS = ';&|()'
_WORD_END = ' \t\n;&|()<>'
_NAME = re.compile(r'[A-Za-z_]\w*')
_REDIRECTS = ('&>>', '&>', '<<<', '<<-', '<<', '<>', '<&', '>>', '>|', '>&',
              '<', '>')
_SEPARATORS = (';;&', ';;', ';&', '&&', '||', '|&', ';', '&', '|', '(', ')')


# Reserved words that may stand before a command word.
KEYWORDS = ('if', 'then', 'elif', 'else', 'fi', 'do', 'done', 'while',
            'until', '!', '{', '}', 'esac', 'time', 'coproc')


class Unparsed(Exception):
    """The text is not something this reader can split safely."""


@dataclass
class Word:
    """One shell word. `parts` is a list of (kind, text): 'lit' literal
    text, 'var' a plain $NAME or ${NAME}, 'dyn' anything else the shell
    computes (the raw text is kept)."""
    parts: list = field(default_factory=list)
    quoted: bool = False       # any part came from quotes or an escape
    glob: bool = False         # an unquoted * ? or [
    subs: list = field(default_factory=list)  # command substitution bodies

    @property
    def raw(self):
        return ''.join('$' + t if k == 'var' else t for k, t in self.parts)

    @property
    def literal(self):
        """The text when every part is literal, else None."""
        if all(k == 'lit' for k, _ in self.parts):
            return ''.join(t for _, t in self.parts)
        return None

    @property
    def names(self):
        """Variable names the word reads: [(name, raw expansion)]."""
        out = [(t, '$' + t) for k, t in self.parts if k == 'var']
        for kind, text in self.parts:
            if kind == 'dyn' and text.startswith('${'):
                match = _NAME.search(text)
                if match:
                    out.append((match.group(0), text))
        return out

    def add(self, kind, text):
        if kind == 'lit' and self.parts and self.parts[-1][0] == 'lit':
            self.parts[-1] = ('lit', self.parts[-1][1] + text)
        else:
            self.parts.append((kind, text))


@dataclass
class Redirect:
    op: str
    target: Word
    body: str = None           # heredoc body
    body_quoted: bool = False  # heredoc delimiter was quoted: no expansion


@dataclass
class Simple:
    """One simple command: its words and redirections. `piped` is true when
    its standard input is the previous command's output."""
    words: list = field(default_factory=list)
    redirects: list = field(default_factory=list)
    piped: bool = False
    depth: int = 0


def _match(text, i, open_ch, close_ch):
    """Index just past the `close_ch` that closes the `open_ch` at i-1,
    skipping quotes."""
    depth = 1
    n = len(text)
    while i < n:
        c = text[i]
        if c == '\\':
            i += 2
            continue
        if c == "'":
            end = text.find("'", i + 1)
            if end < 0:
                raise Unparsed('unterminated single quote')
            i = end + 1
            continue
        if c == '"':
            i = _skip_double(text, i + 1)
            continue
        if c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise Unparsed(f'unbalanced {open_ch}')


def _skip_double(text, i):
    n = len(text)
    while i < n:
        c = text[i]
        if c == '\\':
            i += 2
            continue
        if c == '"':
            return i + 1
        if c == '$' and text[i + 1:i + 2] == '(':
            i = _match(text, i + 2, '(', ')')
            continue
        if c == '`':
            end = _find_backquote(text, i + 1)
            i = end + 1
            continue
        i += 1
    raise Unparsed('unterminated double quote')


def _find_backquote(text, i):
    n = len(text)
    while i < n:
        if text[i] == '\\':
            i += 2
            continue
        if text[i] == '`':
            return i
        i += 1
    raise Unparsed('unterminated backquote')


def _expansion(text, i, word):
    """Reads the expansion that starts at text[i] ('$' or '`'), adds its
    part to `word`, returns the index after it."""
    if text[i] == '`':
        end = _find_backquote(text, i + 1)
        body = text[i + 1:end].replace('\\`', '`')
        word.subs.append(body)
        word.add('dyn', text[i:end + 1])
        return end + 1
    nxt = text[i + 1:i + 2]
    if nxt == '(':
        if text[i + 2:i + 3] == '(':
            end = _match(text, i + 3, '(', ')')
            if text[end:end + 1] == ')':  # $(( arithmetic ))
                inner = text[i + 3:end - 1]
                _collect_subs(inner, word)
                word.add('dyn', text[i:end + 1])
                return end + 1
        end = _match(text, i + 2, '(', ')')
        body = text[i + 2:end - 1]
        if body.strip() == 'pwd':
            word.add('var', 'PWD')
        else:
            word.subs.append(body)
            word.add('dyn', text[i:end])
        return end
    if nxt == '{':
        end = _match(text, i + 2, '{', '}')
        inner = text[i + 2:end - 1]
        if _NAME.fullmatch(inner):
            word.add('var', inner)
        else:
            _collect_subs(inner, word)
            word.add('dyn', text[i:end])
        return end
    match = _NAME.match(text, i + 1)
    if match:
        word.add('var', match.group(0))
        return match.end()
    if nxt and nxt in '?$!#@*-0123456789':
        word.add('dyn', text[i:i + 2])
        return i + 2
    word.add('lit', '$')
    return i + 1


def _collect_subs(text, word):
    """Command substitutions inside an expansion's own text."""
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c == '\\':
            i += 2
        elif c == "'":
            end = text.find("'", i + 1)
            i = n if end < 0 else end + 1
        elif c == '`' or (c == '$' and text[i + 1:i + 2] in ('(', '{')):
            i = _expansion(text, i, Word(subs=word.subs))
        else:
            i += 1


def _read_word(text, i):
    """(Word, index after it) for the word that starts at text[i]."""
    word = Word()
    n = len(text)
    while i < n:
        c = text[i]
        if c in _WORD_END:
            if c in '<>' and text[i + 1:i + 2] == '(':  # <(cmd) >(cmd)
                end = _match(text, i + 2, '(', ')')
                word.subs.append(text[i + 2:end - 1])
                word.add('dyn', text[i:end])
                i = end
                continue
            break
        if c == '\\':
            if text[i + 1:i + 2] == '\n':
                i += 2
                continue
            if i + 1 >= n:
                raise Unparsed('trailing backslash')
            word.add('lit', text[i + 1])
            word.quoted = True
            i += 2
        elif c == "'":
            end = text.find("'", i + 1)
            if end < 0:
                raise Unparsed('unterminated single quote')
            word.add('lit', text[i + 1:end])
            word.quoted = True
            i = end + 1
        elif c == '"':
            i = _read_double(text, i + 1, word)
        elif c == '$' and text[i + 1:i + 2] == "'":
            i = _read_ansi(text, i + 2, word)
        elif c == '$' and text[i + 1:i + 2] == '"':
            i = _read_double(text, i + 2, word)
        elif c in '$`':
            i = _expansion(text, i, word)
        else:
            if c in '*?[':
                word.glob = True
            word.add('lit', c)
            i += 1
    return word, i


def _read_double(text, i, word):
    word.quoted = True
    word.add('lit', '')
    n = len(text)
    while i < n:
        c = text[i]
        if c == '"':
            return i + 1
        if c == '\\' and text[i + 1:i + 2] in ('$', '`', '"', '\\', '\n'):
            if text[i + 1] != '\n':
                word.add('lit', text[i + 1])
            i += 2
        elif c in '$`':
            i = _expansion(text, i, word)
        else:
            word.add('lit', c)
            i += 1
    raise Unparsed('unterminated double quote')


_ANSI = {'n': '\n', 't': '\t', 'r': '\r', '\\': '\\', "'": "'", '"': '"',
         'a': '\a', 'b': '\b', 'e': '\x1b', 'f': '\f', 'v': '\v'}


def _read_ansi(text, i, word):
    """$'...': backslash escapes are decoded, so $'\\x67it' is not hidden."""
    word.quoted = True
    out = []
    n = len(text)
    while i < n:
        c = text[i]
        if c == "'":
            word.add('lit', ''.join(out))
            return i + 1
        if c == '\\' and i + 1 < n:
            nxt = text[i + 1]
            match = re.match(r'x([0-9a-fA-F]{1,2})|u([0-9a-fA-F]{1,4})|'
                             r'U([0-9a-fA-F]{1,8})|([0-7]{1,3})',
                             text[i + 1:])
            if match:
                digits = next(g for g in match.groups() if g)
                base = 8 if match.group(4) else 16
                out.append(chr(int(digits, base)))
                i += 1 + match.end()
            else:
                out.append(_ANSI.get(nxt, nxt))
                i += 2
            continue
        out.append(c)
        i += 1
    raise Unparsed("unterminated $'")


def _tokens(text):
    """[('word', Word) | ('op', str) | ('redirect', Redirect)]."""
    tokens = []
    pending = []  # heredocs whose bodies start after the next newline
    i = 0
    n = len(text)
    in_cond = False  # inside [[ ... ]]: < > ( ) && || are not operators

    def at_command_start():
        if not tokens or tokens[-1][0] == 'op':
            return True
        kind, last = tokens[-1]
        return kind == 'word' and not last.quoted and (
            last.literal in KEYWORDS)

    while i < n:
        c = text[i]
        if c == '\\' and text[i + 1:i + 2] == '\n':
            i += 2
            continue
        if c in ' \t':
            i += 1
            continue
        if c == '\n':
            i += 1
            for redirect, strip in pending:
                delimiter = redirect.target.raw
                lines = []
                while i < n:
                    end = text.find('\n', i)
                    end = n if end < 0 else end
                    line = text[i:end]
                    i = min(end + 1, n)
                    if (line.lstrip('\t') if strip else line) == delimiter:
                        break
                    lines.append(line)
                redirect.body = '\n'.join(lines)
            pending = []
            tokens.append(('op', '\n'))
            in_cond = False
            continue
        if c == '#' and (i == 0 or text[i - 1] in ' \t\n;&|()'):
            end = text.find('\n', i)
            i = n if end < 0 else end
            continue
        if in_cond and c in '<>()&|!=':
            j = i
            while j < n and text[j] in '<>()&|!=':
                j += 1
            tokens.append(('word', Word(parts=[('lit', text[i:j])])))
            i = j
            continue
        if c == '(' and text[i + 1:i + 2] == '(' and at_command_start():
            end = _match(text, i + 2, '(', ')')
            if text[end:end + 1] == ')':  # (( arithmetic command ))
                word = Word(parts=[('lit', '((')])
                _collect_subs(text[i + 2:end - 1], word)
                tokens.append(('word', word))
                i = end + 1
                continue
        digits = re.match(r'\d+(?=[<>])', text[i:])
        j = i + (digits.end() if digits else 0)
        is_redirect = (text[j:j + 1] in ('<', '>')
                       and text[j + 1:j + 2] != '(') or (
            not digits and text[i:i + 2] == '&>')
        if is_redirect:
            op = next(o for o in _REDIRECTS if text.startswith(o, j))
            j += len(op)
            while j < n and text[j] in ' \t':
                j += 1
            target, j = _read_word(text, j)
            if not target.parts:
                raise Unparsed(f'redirection {op} without a target')
            redirect = Redirect(op, target)
            if op in ('<<', '<<-'):
                redirect.body_quoted = target.quoted
                redirect.body = ''
                pending.append((redirect, op == '<<-'))
            tokens.append(('redirect', redirect))
            i = j
            continue
        if c in _OPERATOR_CHARS:
            op = next(o for o in _SEPARATORS if text.startswith(o, i))
            tokens.append(('op', op))
            i += len(op)
            continue
        word, j = _read_word(text, i)
        if j == i:
            raise Unparsed(f'unexpected {c!r}')
        if at_command_start() and word.literal == '[[' and not word.quoted:
            in_cond = True
        elif word.literal == ']]':
            in_cond = False
        tokens.append(('word', word))
        i = j
    return tokens


def _heredoc_subs(body):
    """Command substitutions an unquoted heredoc body runs."""
    word = Word()
    i = 0
    n = len(body)
    while i < n:
        c = body[i]
        if c == '\\':
            i += 2
        elif c == '`' or (c == '$' and body[i + 1:i + 2] in ('(', '{')):
            i = _expansion(body, i, word)
        else:
            i += 1
    return word.subs


def parse(text, depth=0):
    """The simple commands of `text`, in order; substitutions follow the
    command that contains them."""
    if depth > MAX_DEPTH:
        raise Unparsed('substitutions nested too deeply')
    out = []
    current = Simple(depth=depth)
    piped = False

    def flush(next_piped):
        nonlocal current
        if current.words or current.redirects:
            current.piped = piped
            out.append(current)
            for word in current.words + [r.target for r in current.redirects]:
                for body in word.subs:
                    out.extend(parse(body, depth + 1))
            for redirect in current.redirects:
                if redirect.body and not redirect.body_quoted:
                    for body in _heredoc_subs(redirect.body):
                        out.extend(parse(body, depth + 1))
        current = Simple(depth=depth)
        return next_piped

    for kind, value in _tokens(text):
        if kind == 'word':
            current.words.append(value)
        elif kind == 'redirect':
            current.redirects.append(value)
        else:
            had_command = bool(current.words or current.redirects)
            next_piped = value in ('|', '|&')
            flushed = flush(next_piped)
            # `a | \n b`: the newline after a pipe does not end the pipeline.
            piped = flushed if (had_command or value != '\n') else piped
    flush(False)
    return out
