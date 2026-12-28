"""Pin-source readers; README.md lists what each source pins."""
import ast
import base64
import json
import re
import subprocess
import tomllib
import warnings

from pr_diff import read_blobs


_ACTION_PIN = re.compile(r'@([0-9a-f]{40})\b')
_DOTTED = re.compile(r'\d+\.\d+')
_ARG_REF = re.compile(r'\$\{(\w+)(?::-([^}]*))?\}|\$(\w+)')
_DEP_KEYS = ('dependencies', 'devDependencies', 'peerDependencies', 'optionalDependencies', 'engines')
_CRATE_KEYS = ('dependencies', 'dev-dependencies', 'build-dependencies')
_CHANNEL = re.compile(r'(\d+\.\d+(?:\.\d+)?(?:-beta\.\d+)?|(?:nightly|beta|stable)-\d{4}-\d\d-\d\d)(?:-.*)?')
_EXACT = re.compile(r'[v=]?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?)')
_PIP_PIN = re.compile(r'''(?<![\w.-])[A-Za-z0-9][\w.-]*(?:\[[^\]]*\])?===?([^\s'"`;,)]+)''')
_NPM_PIN = re.compile(r'(?<![\w@/.-])@?[\w.-]+(?:/[\w.-]+)?@(\d+\.\d+[\w.+-]*)')
_YAML_LINE = re.compile(r'''(\s*)(-(?:\s+|$))?(?:(["']?)([\w-]+)\3:(?:\s+|$))?(.*)''')
_ITEM_KEY = {'image': 'name', 'services': 'name', 'include': 'local'}

_READS = re.compile(r'\b(?:readFileSync|readFile|read_text|read_bytes|open|glob|readdirSync|readdir|listdir|iterdir|'
                    r'safe_load|load_workflow\w*|read_to_string|read_dir)\s*\(|\bfs::(?:\{[^}]*\b)?read\b|'
                    r'\binclude_(?:str|bytes)!')
_RUST_JOIN = r'\.join\("\.github"\)\s*\.join\("workflows"\)'
_SOURCES = {  # what a test file names when it reads each pin source
    'workflow': re.compile(r'\.github/workflows|workflows/|' + _RUST_JOIN),
    'dockerfile': re.compile(r'Dockerfile|Containerfile'),
    'pin-shape': re.compile(r'\.github/(?:workflows|actions)|workflows/|action\.ya?ml|Dockerfile|Containerfile|(?:docker-)?compose[\w.-]*\.ya?ml|' + _RUST_JOIN),
    'requirements': re.compile(r'requirements[\w.-]*\.txt'),
    'package.json': re.compile(r'package\.json'),
    '.tool-versions': re.compile(r'\.tool-versions'),
    '.python-version': re.compile(r'\.python-version'),
    '.nvmrc': re.compile(r'\.nvmrc'),
    'gitlab-ci': re.compile(r'\.gitlab-ci\.ya?ml'),
    'Cargo.toml': re.compile(r'Cargo\.toml'),
    'rust-toolchain.toml': re.compile(r'rust-toolchain\.toml'),
}


class CannotScreen(Exception):
    """A pin source that cannot be parsed: it is named, never read as holding no pins."""


def source_kind(path):
    """Which pin source a repository path is, or None."""
    name = path.rsplit('/', 1)[-1]
    if path.startswith('.github/workflows/') and name.endswith(('.yml', '.yaml')):
        return 'workflow'
    if name in ('Dockerfile', 'Containerfile') or name.endswith('.Dockerfile'):
        return 'dockerfile'
    if re.fullmatch(r'requirements[\w.-]*\.txt', name):
        return 'requirements'
    if name in ('package.json', '.tool-versions', '.python-version', '.nvmrc', 'Cargo.toml', 'rust-toolchain.toml'):
        return name
    if path in ('.gitlab-ci.yml', '.gitlab-ci.yaml'):
        return 'gitlab-ci'
    return None


def image_pins(ref):
    """The literals an image reference pins by the FROM rules."""
    pins = set()
    ref, _, digest = ref.partition('@')
    name, colon, tag = ref.rsplit('/', 1)[-1].partition(':')
    if colon and re.search(r'\d', tag):
        pins.add(f'{name}:{tag}')
    if colon and _DOTTED.search(tag):
        pins.add(tag)
    if re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
        pins.add(digest[len('sha256:'):])
    return pins


def _flow_items(text):
    """The top-level items of a flow collection, `[...]` or `{...}`."""
    items, depth, quote, start = [], 0, '', 1
    for i, ch in enumerate(text):
        if quote or ch in '"\'':
            quote = '' if ch == quote else quote or ch
            continue
        depth += (ch in '[{') - (ch in ']}')
        if ch == ',' and depth == 1 or ch in ']}' and not depth:
            items.append(text[start:i].strip())
            start = i + 1
    return [item for item in items if item]


def _scalars(value, key):
    """A value's plain scalars: itself, a flow sequence's items, a flow mapping's `key:` value."""
    value = re.sub(r'^&\S+\s+', '', value)
    pair = re.fullmatch(r'''(["']?)([\w-]+)\1:\s+(.*)''', value, re.S)
    if pair:
        return _scalars(pair.group(3), '') if pair.group(2) == key else []
    if value[:1] in ('[', '{'):
        return [s for item in _flow_items(value) for s in _scalars(item, key)]
    return [value.strip('"\'')] if value and value[0] not in '*|>' else []


def gitlab_ci(text):
    """(image references, local include patterns) a GitLab CI file names."""
    found = {key: [] for key in _ITEM_KEY}
    block, scalar = [], -1  # [indent, key, dash column, key column]; block scalar indent
    for raw in text.splitlines():
        line = re.sub(r'(^|\s)#.*', '', raw).rstrip()
        m = _YAML_LINE.match(line)
        assert m is not None
        indent, dash, _, key, value = m.groups()
        at, value = len(indent), re.sub(r'^&\S+\s*', '', value)
        if not line.strip() or 0 <= scalar < at:
            continue
        scalar = at + len(dash or '') * bool(key) if re.fullmatch(r'[|>][-+0-9]*', value) else -1
        if block and (at > block[0] or at == block[0] and dash):
            if dash and block[2] < 0 and block[3] < 0:
                block[2] = at
            if dash and at == block[2]:  # a new item
                block[3] = at + len(dash) if key else -1
            elif key and block[3] < 0:
                block[3] = at
            if (key == _ITEM_KEY[block[1]] and at + len(dash or '') == block[3]
                    or dash and not key and at == block[2] and block[1] != 'image'):
                found[block[1]] += _scalars(value, _ITEM_KEY[block[1]])
            continue
        block = [at, key, -1, -1] if key in _ITEM_KEY and not value else []
        if key in _ITEM_KEY:
            found[key] += _scalars(value, _ITEM_KEY[key])
    return ([r for r in found['image'] + found['services'] if '$' not in r],
            [p.lstrip('/') for p in found['include'] if '$' not in p and not re.match(r'\w+://', p)])


def dockerfile_pins(text):
    """The literals the FROM lines pin (see the module docstring)."""
    args, pins = {}, set()
    for line in re.sub(r'\\\r?\n', ' ', text).splitlines():
        words = line.split()
        if not words:
            continue
        if words[0].upper() == 'ARG':
            for word in words[1:]:
                name, eq, value = word.partition('=')
                if eq:
                    args[name] = value.strip('"\'')
            continue
        rest = [w for w in words[1:] if not w.startswith('--')]
        if words[0].upper() != 'FROM' or not rest:
            continue
        unresolved = []
        ref = _ARG_REF.sub(lambda m, args=args, unresolved=unresolved:
                           args.get(m.group(1) or m.group(3), m.group(2))
                           or unresolved.append(m.group(0)) or '', rest[0])
        if unresolved:
            continue
        # A stage alias (FROM deps) and scratch carry no tag or digest, so they add nothing here.
        pins |= image_pins(ref)
    return pins


def _table(value):
    return value if isinstance(value, dict) else {}


def cargo_pins(data):
    """The full versions, git revisions and version tags a parsed Cargo.toml's dependency tables name."""
    roots = [data, data.get('workspace'), *_table(data.get('target')).values()]
    sections = [_table(root).get(key) for root in roots for key in _CRATE_KEYS] + [*_table(data.get('patch')).values()]
    pins = set()
    for crate in (crate for section in sections for crate in _table(section).values()):
        crate = crate if isinstance(crate, dict) else {'version': crate}
        version, rev, tag = (str(crate.get(key, '')) for key in ('version', 'rev', 'tag'))
        exact = _EXACT.fullmatch(re.sub(r'\s', '', version))
        if exact:
            pins.add(exact[1])
        if re.fullmatch(r'[0-9a-f]{7,40}', rev):
            pins.add(rev)
        if _DOTTED.search(tag):
            pins.add(tag.removeprefix('v'))
    return pins


def manifest_pins(kind, text):
    """The pinned literals in one pin source's text; CannotScreen when it does not parse."""
    if kind == 'dockerfile':
        return dockerfile_pins(text)
    if kind in ('Cargo.toml', 'rust-toolchain.toml'):
        try:
            data = tomllib.loads(text)
        except ValueError as exc:
            raise CannotScreen(f'not valid TOML ({exc})') from exc
        if kind == 'Cargo.toml':
            return cargo_pins(data)
        channel = _CHANNEL.fullmatch(str(_table(data.get('toolchain')).get('channel', '')))
        return {channel[1]} if channel else set()
    lines = [re.sub(r'(^|\s)#.*', '', line) for line in re.sub(r'\\\r?\n', ' ', text).splitlines()]
    pins = set()
    if kind == 'requirements':
        for line in lines:
            m = re.match(r'\s*[A-Za-z0-9][\w.-]*(?:\[[^\]]*\])?\s*===?\s*([^\s;,]+)', line)
            if m and _DOTTED.search(m.group(1)):
                pins.add(m.group(1))
    elif kind == 'package.json':
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise CannotScreen(f'not valid JSON ({exc})') from exc
        if not isinstance(data, dict):
            raise CannotScreen('not a JSON object')
        for key in _DEP_KEYS:
            section = data.get(key)
            for value in (section.values() if isinstance(section, dict) else ()):
                m = _EXACT.fullmatch(value.strip()) if isinstance(value, str) else None
                if m:
                    pins.add(m.group(1))
        m = re.fullmatch(r'[^@\s]+@(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)(?:\+.*)?', str(data.get('packageManager', '')))
        if m:
            pins.add(m.group(1))
    elif kind in ('workflow', 'gitlab-ci'):
        for line in lines:
            found = []
            if re.search(r'\bpip3?\s+install\b', line):
                found += _PIP_PIN.findall(line)
            if re.search(r'\bnpm\s+(?:i|install|add)\b', line):
                found += _NPM_PIN.findall(line)
            pins.update(v for v in found if _DOTTED.search(v))
        for ref in gitlab_ci(text)[0] if kind == 'gitlab-ci' else ():
            pins |= image_pins(ref)
    else:  # .tool-versions, .python-version, .nvmrc: each word that starts with a dotted version
        for line in lines:  # a tool name or a `ref:`/`path:` word never starts with a digit
            pins.update(w.removeprefix('v') for w in line.split() if _DOTTED.match(w.removeprefix('v')))
    return pins


def head_sources(gh, repo, sha, cannot_screen):
    """(SHAs the workflows pin, {source kind: pinned literals}, GitLab CI includes) from the head's tree.

    A tree GitHub truncated, or a source it cannot fetch, parse or find, is named to
    cannot_screen(what, why)."""
    tree = json.loads(gh('api', f'repos/{repo}/git/trees/{sha}?recursive=1'))
    if tree.get('truncated'):
        cannot_screen(f'the tree at {sha}', 'GitHub truncated the recursive listing')
    pins, held, included = set(), {}, []
    blobs = {e.get('path', ''): e['sha'] for e in tree.get('tree', []) if e.get('type') == 'blob'}
    queue = [(path, source_kind(path)) for path in blobs if source_kind(path)]
    try:  # one git fetch; the API reads each source when git cannot
        texts = read_blobs(gh, repo, sorted({blobs[path] for path, _ in queue}))
    except (subprocess.CalledProcessError, OSError):
        texts = {}
    while queue:
        path, kind = queue.pop(0)
        try:
            text = texts[blobs[path]] if blobs[path] in texts else base64.b64decode(
                json.loads(gh('api', f'repos/{repo}/git/blobs/{blobs[path]}'))['content']).decode('utf-8', 'replace')
            held.setdefault(kind, set()).update(manifest_pins(kind, text))
        except subprocess.CalledProcessError as exc:
            cannot_screen(path, (exc.stderr or str(exc)).strip())
            continue
        except (CannotScreen, KeyError, ValueError) as exc:
            cannot_screen(path, str(exc))
            continue
        if kind == 'workflow':
            pins.update(_ACTION_PIN.findall(text))
        for pattern in gitlab_ci(text)[1] if kind == 'gitlab-ci' else ():
            parts = re.split(r'(\*\*/|\*+)', pattern)
            if sum('*' in part for part in parts) > 3:
                cannot_screen(pattern, f'included by {path}, with more than 3 wildcards')
                continue
            glob = re.compile(''.join({'**/': '(?:.*/)?', '*': '[^/]*'}.get(part, '.*' if '*' in part else re.escape(part))
                                      for part in parts))
            found = [p for p in blobs if glob.fullmatch(p)]
            if not found:
                cannot_screen(pattern, f'included by {path}, not in the tree')
            new = [p for p in found if p not in included and source_kind(p) != 'gitlab-ci']
            included += new
            queue += [(p, 'gitlab-ci') for p in new]
    return pins, held, included


def _parse(text):
    """ast.parse of a scanned repo's code, without its SyntaxWarnings ("\\$" in a
    non-raw string) burying the verdict on stderr."""
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', SyntaxWarning)
        return ast.parse(text)


def _path_parts(node, bindings=None):
    if bindings is not None and isinstance(node, ast.Name):
        return bindings.get(node.id, [])
    if (bindings is not None and isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == 'Path' and len(node.args) == 1):
        return _path_parts(node.args[0], bindings)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return _path_parts(node.left, bindings) + _path_parts(node.right, bindings)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    return []


def _callee(call):
    return call.func.id if isinstance(call.func, ast.Name) else call.func.attr if isinstance(call.func, ast.Attribute) else None


def _file_name(node):
    """The last component of a path expression: a literal, a `/` join, os.path.join(...) or Path(...)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.replace('\\', '/').rsplit('/', 1)[-1]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return _file_name(node.right)
    if isinstance(node, ast.Call) and node.args and (_callee(node) == 'join' or _callee(node) in ('Path', 'str')
                                                     and len(node.args) == 1):
        return _file_name(node.args[-1])
    return None


def _loads_screen(tree):
    """Whether a module's code (not its comments or strings) loads this screen itself."""
    return any(isinstance(p, ast.Import) and any(a.name == 'check_pin_tests' for a in p.names)
               or isinstance(p, ast.ImportFrom) and not p.level and p.module == 'check_pin_tests'
               or isinstance(p, ast.Call) and _callee(p) == 'spec_from_file_location' and len(p.args) >= 2
               and isinstance(p.args[0], ast.Constant) and p.args[0].value == 'check_pin_tests'
               and _file_name(p.args[1]) == 'check_pin_tests.py'
               for p in ast.walk(tree))


_PATH_CALLS = ('open', 'Path', 'join', 'glob', 'iglob', 'rglob', 'listdir', 'readFileSync', 'readFile',
               'readdirSync', 'readdir')


def _names_source_in_code(tree, kind):
    """Whether code outside string literals names the pin source in a `/` join or a path/reader call."""
    for p in ast.walk(tree):
        if isinstance(p, ast.BinOp) and isinstance(p.op, ast.Div):
            path = '/'.join(_path_parts(p))
        elif isinstance(p, ast.Call) and _callee(p) in _PATH_CALLS:
            path = '/'.join(a.value for a in p.args if isinstance(a, ast.Constant) and isinstance(a.value, str))
        else:
            continue
        if _SOURCES[kind].search(path):
            return True
    return False


def couples(text, kind, included=()):
    """Whether a test file's text reads the pin source `kind`: the one coupling predicate."""
    if not _READS.search(text):
        return False
    tree = None
    named = _SOURCES[kind].search(text) or any(re.search(rf'(?<![\w.-]){re.escape(p)}(?![\w.-])', text) for p in included)
    if 'check_pin_tests' in text or not named and kind in ('workflow', 'pin-shape'):
        try:
            tree = _parse(text)
        except SyntaxError:
            pass
    # The screen's own suite: its fixture text is input to the screen, not a reading of the repository.
    if tree is not None and _loads_screen(tree) and not _names_source_in_code(tree, kind):
        return False
    if named:
        return True
    if tree is None or kind not in ('workflow', 'pin-shape'):
        return False
    return any(isinstance(p, ast.BinOp) and '/'.join(_path_parts(p)) == '.github/workflows'
               for p in ast.walk(tree))
