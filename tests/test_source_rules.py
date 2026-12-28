"""Rules the package's source keeps, checked by reading it.

Page knowledge (URLs, paths and selectors) belongs in pyfidelity._pages, so no module
of pyfidelity._core holds a literal shaped like one. Settings come from the caller, so
no module of the package reads an environment variable (#225). The session file's format
belongs to pyfidelity._core.session, so no other module names its keys (#148).
"""

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

import pyfidelity

pytestmark = pytest.mark.unit

PACKAGE = Path(pyfidelity.__file__).parent
CORE = PACKAGE / "_core"

# What an f-string's replaced parts read as, so that the text around them is seen whole.
PLACEHOLDER = "{}"

MIME_TYPE = re.compile(r"(?:application|audio|font|image|multipart|text|video|\*)/[\w.+*-]+")
PAGE_LITERAL = re.compile(
    r"""
    https?://                                       # a URL
    | ^/?[\w.{}-]+(?:/[\w.{}-]+)+/?(?:\?\S*)?$      # a path: portfolio/summary
    | ^/[\w.{}-]+/?(?:\?\S*)?$                      # a path of one part: /login
    | (?:^|[\s,>(+~])[#.][A-Za-z_][\w-]*            # an id or a class
    | [\w-]*\[[A-Za-z][\w-]*(?:[~|^$*]?=[^\]]*)?\]  # an attribute
    | :(?:has|has-text|is|not|text|text-is|text-matches|visible|nth-[\w-]+)\b(?:\(|$)
    | ^\(?\.?//\w                                   # an XPath
    | ^(?:css|id|role|text|xpath)=                  # one of Playwright's selector engines
    | \s>>\s                                        # Playwright's selector chain
    """,
    re.VERBOSE,
)


def _parts_that_name_no_page(node: ast.AST) -> list[ast.AST | None]:
    """The parts of `node` whose strings are a docstring, a type or a Camoufox build."""
    match node:
        case ast.Expr(value=ast.Constant()):
            return [node.value]
        case ast.arg() | ast.AnnAssign():
            return [node.annotation]
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            return [node.returns]
        case ast.Call(func=ast.Name(id="cast")):
            return [*node.args[:1]]
        case ast.Call(func=ast.Name(id="launch_options")):
            # A build's name, "<repository>/<version>", has the shape of a path.
            return [keyword for keyword in node.keywords if keyword.arg == "browser"]
        case _:
            return []


def _string_literals(node: ast.AST) -> Iterator[tuple[int, str]]:
    """Yield the line and text of each string literal under `node`, an f-string as one."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.lineno, node.value
    if isinstance(node, ast.JoinedStr):
        parts = (p.value if isinstance(p, ast.Constant) else PLACEHOLDER for p in node.values)
        yield node.lineno, "".join(map(str, parts))
    skipped = _parts_that_name_no_page(node)
    for child in ast.iter_child_nodes(node):
        in_f_string = isinstance(node, ast.JoinedStr) and isinstance(child, ast.Constant)
        if not in_f_string and child not in skipped:
            yield from _string_literals(child)


def page_literals(source: str) -> list[tuple[int, str]]:
    """The line and text of each literal in `source` shaped like a URL, path or selector."""
    return [
        (line, text)
        for line, text in _string_literals(ast.parse(source))
        if PAGE_LITERAL.search(text) and not MIME_TYPE.fullmatch(text)
    ]


@pytest.mark.parametrize("module", sorted(CORE.rglob("*.py")), ids=lambda path: path.name)
def test_core_holds_no_url_path_or_selector(module: Path):
    assert page_literals(module.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    ("expression", "literal"),
    [
        ('"/login" in path', "/login"),
        ('"/signin" in path', "/signin"),
        ('browser.is_visible("#kebabmenuitem-download")', "#kebabmenuitem-download"),
        (
            'browser.is_visible("#posweb-grid_top-kebab_popover-button")',
            "#posweb-grid_top-kebab_popover-button",
        ),
        ("meta_content(browser, f'meta[name=\"{NAME}\"]')", 'meta[name="{}"]'),
        ('"portfolio/summary" in current_url', "portfolio/summary"),
        ('browser.wait_for_selector("#dom-widget div", timeout_ms=5000)', "#dom-widget div"),
        (
            "f'.eq-ticket__type-ahead--result"
            ':has(.eq-ticket__type-ahead--symbol:text-is("{symbol.upper()}"))\'',
            '.eq-ticket__type-ahead--result:has(.eq-ticket__type-ahead--symbol:text-is("{}"))',
        ),
        ('f"{base}/ftgw/digital/transfer"', "{}/ftgw/digital/transfer"),
        ('"https://digital.fidelity.com"', "https://digital.fidelity.com"),
        ("'button:has-text(\"Log in\")'", 'button:has-text("Log in")'),
        ("\"//span[@class='last-price']\"", "//span[@class='last-price']"),
    ],
)
def test_the_scan_reports_a_page_literal(expression: str, literal: str):
    source = f'"""A module."""\n\n\ndef read():\n    return {expression}\n'

    assert page_literals(source) == [(5, literal)]


@pytest.mark.parametrize(
    "source",
    [
        '"""Opens https://digital.fidelity.com/login."""',
        'def read():\n    """#dom-widget div"""',
        'class Reader:\n    """portfolio/summary"""',
        'headers = {"accept": "application/json", "content-type": "text/html"}',
        'headers = {"accept": "*/*"}',
        'state = cast("dict[str, Any]", raw)',
        'items = cast("list[object]", raw)',
        'launch_options(browser="pyfidelity/not-installed")',
        'def read(items: "list[object]") -> "dict[str]":\n    names: "list[str]" = []',
        'logger.debug("%s: Listed %s accounts; Gain/Loss unread", name, count)',
    ],
)
def test_the_scan_ignores_text_that_is_no_page_literal(source: str):
    assert page_literals(source) == []


ENVIRONMENT_NAMES = {"environ", "environb", "getenv", "getenvb"}


def environment_reads(source: str) -> list[int]:
    """The line of each use of os.environ or os.getenv in `source`, imports included.

    Any attribute of those names counts, whatever it is read from, so that an alias of
    os can't hide one.
    """
    lines: list[int] = []
    for node in ast.walk(ast.parse(source)):
        match node:
            case ast.Attribute(attr=name) if name in ENVIRONMENT_NAMES:
                lines.append(node.lineno)
            case ast.ImportFrom(module="os", names=names) if any(
                alias.name in ENVIRONMENT_NAMES | {"*"} for alias in names
            ):
                lines.append(node.lineno)
            case _:
                pass
    return lines


@pytest.mark.parametrize(
    "module", sorted(PACKAGE.rglob("*.py")), ids=lambda path: str(path.relative_to(PACKAGE))
)
def test_the_package_reads_no_environment_variable(module: Path):
    assert environment_reads(module.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    "read",
    [
        'os.environ["FIDELITY_HEADLESS"]',
        'os.environ.get("FIDELITY_HEADLESS")',
        'os.getenv("FIDELITY_HEADLESS")',
        'system.getenv("FIDELITY_HEADLESS")',
        "from os import environ",
        "from os import getenv as read",
        "from os import *",
    ],
)
def test_the_scan_reports_an_environment_read(read: str):
    assert environment_reads(f"import os\nimport os as system\n{read}\n") == [3]


@pytest.mark.parametrize(
    "source",
    [
        '"""Camoufox reads os.environ itself."""',
        "import os\n\nos.replace(source, target)",
        "from os import PathLike",
    ],
)
def test_the_scan_ignores_code_that_reads_no_environment_variable(source: str):
    assert environment_reads(source) == []


SESSION_FILE_KEYS = ("browser_state", "camoufox_fingerprint")


def session_file_keys(source: str) -> list[tuple[int, str]]:
    """The line and text of each literal in `source` that names a key of the session file."""
    return [
        (line, text)
        for line, text in _string_literals(ast.parse(source))
        if any(key in text for key in SESSION_FILE_KEYS)
    ]


def test_one_module_holds_the_session_files_format():
    holders = {
        str(module.relative_to(PACKAGE).as_posix())
        for module in PACKAGE.rglob("*.py")
        if session_file_keys(module.read_text(encoding="utf-8"))
    }

    assert holders == {"_core/session.py"}


@pytest.mark.parametrize(
    ("expression", "literal"),
    [
        ('saved["browser_state"]', "browser_state"),
        ('metadata.get("camoufox_fingerprint")', "camoufox_fingerprint"),
    ],
)
def test_the_scan_reports_a_key_of_the_session_file(expression: str, literal: str):
    source = f'"""Reads browser_state."""\n\nstart(browser_state=state)\nvalue = {expression}\n'

    assert session_file_keys(source) == [(4, literal)]
