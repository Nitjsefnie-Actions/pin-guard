"""Rust source text."""
import re

_STRINGS = (r'(?<!\w)[bc]?r(#*)"[\s\S]*?(?:"\1|\Z)|"(?:\\[\s\S]|[^"\\])*(?:"|\Z)'
            r"|'(?:\\(?:u\{[^}']*\}|x\w\w|.)|[^\\'\n])'")
_STRING = re.compile(_STRINGS)
_TOKEN = re.compile(_STRINGS + r'|//[^\n]*|/\*')
_COMMENT = re.compile(r'\s*(?://|/\*|\*(?:[\s/]|$))')
_CFG_MOD = re.compile(r'#\s*\[\s*cfg\s*\(([^\]]*)\)\s*\](?:\s*#\s*\[[^\]]*\])*'
                      r'\s*(?:pub\s*(?:\([^)]*\)\s*)?)?mod\s+(?:r#)?\w+\s*\{')
_OPTIONAL = re.compile(r'\b(?:any|not)\s*\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)')


def is_rust(path):
    return path.endswith('.rs')


def quoted(text):
    """The strings a statement holds."""
    return [] if _COMMENT.match(text) else [m[0] for m in _STRING.finditer(text) if m[0][0] != "'"]


def blank_strings(text):
    return _STRING.sub(lambda m: ' ' * len(m[0]), text)


def _close(marks, text, at):
    """Where the bracket opened before `at` closes."""
    depth = 1
    for mark in re.compile(marks).finditer(text, at):
        depth += 1 if mark[0] in ('{', '/*') else -1
        if not depth:
            return mark.end()
    return len(text)


def _code(text):
    out, at = [], 0
    while token := _TOKEN.search(text, at):
        end = token.end()
        if token[0] == '/*':
            end = _close(r'/\*|\*/', text, end)
        out += [text[at:token.start()], re.sub(r'[^\n]', ' ', text[token.start():end])]
        at = end
    return ''.join(out) + text[at:]


def cfg_test_lines(text):
    """The lines of the inline modules whose cfg needs `test`."""
    code, lines = _code(text), set()
    for mod in _CFG_MOD.finditer(code):
        if not re.search(r'\btest\b', _OPTIONAL.sub('', mod[1])):
            continue
        end = _close('[{}]', code, mod.end())
        first = code.count('\n', 0, mod.end()) + 1
        lines.update(range(first, first + code.count('\n', mod.end(), end) + 1))
    return lines
