"""Inspects the live proof suite and rehearses it, with no browser and no network.

The suite runs once, against a real account, with a login spent. So its source is read to
show that it can't place an order, and its whole run is played with a stand-in client.
"""

import ast
import asyncio
import inspect
import logging
import os
import re
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest

from pyfidelity import (
    Account,
    AccountError,
    AppNotificationFailedError,
    AppNotificationRequiredError,
    AuthenticationError,
    BrowserError,
    BrowserTimeoutError,
    FidelityAPIError,
    FidelityAsyncClient,
    InvalidCredentialsError,
    LoginPageChangedError,
    Order,
    OrderOutcome,
    OrderRejectedError,
    OrderRejection,
    OrderResult,
    Position,
    PositionType,
    RateLimitedError,
    SessionStateError,
    SMSCodeRequiredError,
    SymbolNotFoundError,
    TicketMismatchError,
    TOTPCodeRequiredError,
    TradingError,
    TwoFactorCodeRejectedError,
    ValidationError,
)
from pyfidelity._core import _confirmation, _preview_check
from pyfidelity._core._ticket_entry import AskQuoteService, EnteredOrder, enter_order
from pyfidelity._core.accounts import (
    AsyncAccountModule,
    _PositionsDownload,
    _TransferAccount,
    _TransferListing,
)
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._core.trading import AsyncTradingModule
from pyfidelity._pages import preview
from tests.live_proof import gate, library, runner
from tests.live_proof.report import CheckFailedError, PrivateValues, Report, error_text

pytestmark = pytest.mark.unit

REPOSITORY = Path(__file__).resolve().parents[1]
SUITE = REPOSITORY / "tests" / "live_proof"

GATE_ORDER = [
    "#203",
    "#204",
    "#214",
    "#138",
    "#143",
    "#217",
    "#220",
    "#138 preview",
    "#139 preview",
    "#216 preview",
    "#217 preview",
    "#221 preview",
    "#146",
    "#205",
]
PREVIEWS = [label for label in GATE_ORDER if label.endswith("preview")]
REQUIRED = [label for label in GATE_ORDER if label not in PREVIEWS]

ACCOUNT_VARIABLES = ("PYFIDELITY_LIVE_PROOF_ACCOUNT", "PYFIDELITY_LIVE_PROOF_TRADING_ACCOUNT")
CREDENTIAL_VARIABLES = ("FIDELITY_USERNAME", "FIDELITY_PASSWORD", "FIDELITY_TOTP_SECRET")


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Fail a test that starts a browser, and hide the operator's own environment."""
    started: list[str] = []

    async def start(*_args: object, **_kwargs: object) -> None:
        started.append("browser")
        raise BrowserError("no browser in these tests")

    monkeypatch.setattr(AsyncBrowserManager, "start", start)
    for name in (*CREDENTIAL_VARIABLES, *ACCOUNT_VARIABLES, "PYTEST_ADDOPTS"):
        monkeypatch.delenv(name, raising=False)
    yield
    assert started == []


# --- Collection ---


def collected(*arguments: str) -> list[str]:
    """The test ids pytest lists in a process of its own."""
    listing = subprocess.run(  # noqa: S603 -- this interpreter, with fixed arguments
        [sys.executable, "-m", "pytest", "--collect-only", "-q", *arguments],
        cwd=REPOSITORY,
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    return [line for line in listing.stdout.splitlines() if "::" in line]


def test_naming_the_file_lists_the_checks_in_the_gates_order():
    labels: list[str] = []
    for test_id in collected("tests/live_proof/check_gate.py"):
        named = re.fullmatch(r"tests/live_proof/check_gate\.py::test_(preview_)?(\d+)_\w+", test_id)
        assert named is not None, test_id
        labels.append(f"#{named[2]}{' preview' if named[1] else ''}")

    assert labels == GATE_ORDER


def test_a_default_run_collects_no_check():
    test_ids = collected()

    assert any(test_id.startswith("tests/test_live_proof.py::") for test_id in test_ids)
    assert [test_id for test_id in test_ids if test_id.startswith("tests/live_proof/")] == []


# --- Inspection ---

DRY_WORD = re.compile(r"(?<![a-z])dry(?![a-z])", re.IGNORECASE)
HUMP = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")

# Ways to change an order, or to reach a name that the scan then can't see.
INDIRECT = {
    "setattr",
    "delattr",
    "getattr",
    "vars",
    "globals",
    "locals",
    "replace",
    "eval",
    "exec",
    "import_module",
    "attrgetter",
    "methodcaller",
    "__setattr__",
    "__dict__",
    "__class__",
    "__replace__",
    "__import__",
    "__getattribute__",
}
ENVIRONMENT = {"environ", "environb", "getenv", "getenvb", "putenv"}
OPTION_READS = {"getoption", "getini", "addoption", "pytest_addoption", "option", "argv"}
OPTIONS = {"issue", "--session", "--show-browser"}

PRIVATE_NAMES = {
    "_core",
    "_page_fetch",
    "_ticket_entry",
    "_pages",
    "_browser",
    "_accounts",
    "_trading",
    "_fetch_transfer_accounts",
    "_quote_error",
    "_validate_order_request",
}
PAGE_INPUT = {
    "check",
    "clear",
    "click",
    "dblclick",
    "dispatch_event",
    "drag_and_drop",
    "drag_to",
    "eval_on_selector",
    "eval_on_selector_all",
    "evaluate",
    "evaluate_all",
    "evaluate_handle",
    "fill",
    "focus",
    "frame_locator",
    "hover",
    "keyboard",
    "locator",
    "mouse",
    "press",
    "press_key",
    "press_sequentially",
    "query_selector",
    "query_selector_all",
    "select",
    "select_all",
    "select_option",
    "select_text",
    "set_checked",
    "set_input_files",
    "tap",
    "touchscreen",
    "type",
    "type_text",
    "uncheck",
}
SUBMISSION = {
    "_confirmation",
    "_execute_order",
    "_preview_check",
    "check_preview",
    "read_confirmation_number",
    "confirmation_number",
    "placed_at",
    "placed",
    "PLACED",
    "OrderMayBePlacedError",
    *(
        name
        for name in vars(preview)
        if re.search("PLACE_ORDER|PREVIEW_BUTTON|SUCCESS|CONFIRMATION", name)
    ),
}
PLACE_ORDER_TEXT = re.compile(r"place\s+order", re.IGNORECASE)
SKIPS = {"skipif", "importorskip", "xfail", "SkipTest", "skipTest"}
SKIPPING_LOOKUP = "preview_account"

PURE_CALLS = {"Decimal", "Path", "frozenset", "re.compile"}
DECORATOR_CALLS = re.compile(
    r"dataclass|pytest\.hookimpl|pytest\.mark\.\w+|pytest_asyncio\.fixture"
)


@dataclass
class Scan:
    """What the inspection found in the suite's files."""

    breaches: list[tuple[str, str, str]] = field(default_factory=list[tuple[str, str, str]])
    """The rule, the file and the line's code of each."""
    orders: int = 0
    skips: int = 0

    @property
    def rules(self) -> set[str]:
        return {rule for rule, _, _ in self.breaches}


def inspect_suite(files: dict[str, str]) -> Scan:
    """Read Python files, by path in the suite's folder, for what the suite must not do."""
    scan = Scan()
    for path, source in files.items():
        FileInspection(path, source, scan).run()
    if scan.orders > 1:
        scan.breaches.append(("order built", "", "more than one order"))
    if scan.skips > 1:
        scan.breaches.append(("skip", "", "more than one skip"))
    return scan


class FileInspection:
    """Applies every rule to one file."""

    def __init__(self, path: str, source: str, scan: Scan) -> None:
        self.path = path
        self.name = path.rsplit("/", 1)[-1]
        self.lines = source.splitlines()
        self.tree = ast.parse(source)
        self.scan = scan
        self.parents = {
            child: parent
            for parent in ast.walk(self.tree)
            for child in ast.iter_child_nodes(parent)
        }
        self.docstrings = {
            node.value
            for node in ast.walk(self.tree)
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
        }
        self.annotations = {
            part
            for node in ast.walk(self.tree)
            for annotation in _annotations(node)
            for part in ast.walk(annotation)
        }
        self.own_private = {
            node.attr
            for node in ast.walk(self.tree)
            if isinstance(node, ast.Attribute)
            and isinstance(node.ctx, ast.Store)
            and _on_self(node)
        } | {
            node.name
            for node in ast.walk(self.tree)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        }
        # Nodes a rule has found to be its one exception.
        self.excused: set[ast.AST] = set()

    def breach(self, rule: str, node: ast.AST) -> None:
        line = self.lines[node.lineno - 1].strip() if isinstance(node, ast.stmt | ast.expr) else ""
        self.scan.breaches.append((rule, self.path, line))

    def run(self) -> None:
        self.file_name()
        if self.name != "__main__.py":
            self.module_level(self.tree.body)
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Call):
                self.order_call(node)
                self.input_call(node)
                self.skip_call(node)
        for node in ast.walk(self.tree):
            if node in self.docstrings:
                continue
            if isinstance(node, ast.Assert):
                self.breach("assert", node)
            if isinstance(node, ast.Import | ast.ImportFrom):
                self.imports(node)
            if isinstance(node, ast.Attribute):
                self.attribute(node)
            for word in _words(node):
                self.word(node, word)

    def file_name(self) -> None:
        holds_checks = any(
            isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            and node.name.startswith("test_")
            for node in ast.walk(self.tree)
        )
        collected_by_default = self.name == "conftest.py" or re.fullmatch(
            r"test_.*\.py|.*_test\.py", self.name
        )
        if collected_by_default or (holds_checks and not re.fullmatch(r"check_.*\.py", self.name)):
            self.breach("file name", self.tree)

    def module_level(self, body: Sequence[ast.stmt]) -> None:
        for statement in body:
            match statement:
                case ast.Import() | ast.ImportFrom() | ast.TypeAlias() | ast.Pass():
                    allowed = True
                case ast.Expr(value=ast.Constant()):
                    allowed = True
                case ast.FunctionDef() | ast.AsyncFunctionDef():
                    allowed = _decorated_plainly(statement) and not any(
                        isinstance(part, ast.Call)
                        for default in [*statement.args.defaults, *statement.args.kw_defaults]
                        if default is not None
                        for part in ast.walk(default)
                    )
                case ast.ClassDef():
                    allowed = _decorated_plainly(statement)
                    self.module_level(statement.body)
                case ast.Assign(value=value) | ast.AnnAssign(value=value):
                    allowed = value is None or _is_constant(value)
                case _:
                    allowed = False
            if not allowed:
                self.breach("module level", statement)

    def order_call(self, node: ast.Call) -> None:
        match node.func:
            case ast.Name(id="Order") as name:
                self.excused.add(name)
                self.scan.orders += 1
                if node.args or any(keyword.arg is None for keyword in node.keywords):
                    self.breach("order built", node)
                stops = [keyword for keyword in node.keywords if keyword.arg == "dry"]
                match stops:
                    case [ast.keyword(value=ast.Constant(value=True))]:
                        self.excused.add(stops[0])
                    case _:
                        self.breach("dry", node)
            case ast.Call(func=ast.Name(id="type")):
                self.breach("order built", node)
            case _:
                pass

    def input_call(self, node: ast.Call) -> None:
        given = [arg.value if isinstance(arg, ast.Constant) else ... for arg in node.args]
        match node.func:
            case ast.Attribute(attr="add_argument") as function if given and set(given) <= OPTIONS:
                self.excused.add(function)
            case ast.Attribute(value=environment):
                function = ast.unparse(node.func)
                reads = function == "os.environ.get" and len(given) == 1
                removes = function == "os.environ.pop" and given == ["PYTEST_ADDOPTS", None]
                if (reads and given[0] in ACCOUNT_VARIABLES) or removes:
                    self.excused.add(environment)
            case _:
                pass

    def skip_call(self, node: ast.Call) -> None:
        function = ast.unparse(node.func)
        if function == "pytest.skip":
            self.scan.skips += 1
            if self.function_around(node) == SKIPPING_LOOKUP:
                self.excused.add(node.func)
        if function == "isinstance" and ast.unparse(node.args[1]) == "pytest.skip.Exception":
            self.excused |= set(ast.walk(node.args[1]))

    def imports(self, node: ast.Import | ast.ImportFrom) -> None:
        module = f"{node.module}." if isinstance(node, ast.ImportFrom) else ""
        for alias in node.names:
            path = f"{module}{alias.name}"
            parts = path.split(".")
            if alias.name == "*":
                self.breach("import", node)
            if parts[:2] == ["tests", "integration"] and parts[2:3] != ["credentials"]:
                self.breach("import", node)
            if parts[:3] == ["pyfidelity", "_pages", "preview"]:
                self.breach("submission", node)
            if alias.name == "Order" and alias.asname is not None:
                self.breach("order built", node)
            if parts[-1] in PAGE_INPUT:
                self.breach("page input", node)
            for part in parts:
                self.private_name(node, part)

    def private_name(self, node: ast.AST, name: str) -> None:
        is_private = name.startswith("_") and not (name.startswith("__") and name.endswith("__"))
        if is_private and not (self.name == "library.py" and name in PRIVATE_NAMES):
            self.breach("private name", node)

    def attribute(self, node: ast.Attribute) -> None:
        if not isinstance(node.ctx, ast.Load) and not _on_self(node):
            self.breach("order changed", node)
        if not (_on_self(node) and node.attr in self.own_private):
            self.private_name(node, node.attr)
        if node.attr in PAGE_INPUT or node.attr.startswith("get_by_"):
            self.breach("page input", node)

    def word(self, node: ast.AST, word: str) -> None:
        if node in self.excused:
            return
        if DRY_WORD.search(HUMP.sub("_", word)):
            self.breach("dry", node)
        if word == "Order" and not isinstance(node, ast.alias) and node not in self.annotations:
            self.breach("order built", node)
        if word in INDIRECT:
            self.breach("order changed", node)
        if word in ENVIRONMENT | OPTION_READS | {"add_argument"}:
            self.breach("input", node)
        if word in SUBMISSION or PLACE_ORDER_TEXT.search(word):
            self.breach("submission", node)
        if "run_integration_tests" in word:
            self.breach("import", node)
        if word in SKIPS | {"skip"}:
            self.breach("skip", node)
        if (
            word == SKIPPING_LOOKUP
            and not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            and not self.function_around(node).startswith("test_preview_")
        ):
            self.breach("skip", node)

    def function_around(self, node: ast.AST) -> str:
        """The name of the innermost function that holds `node`, or ""."""
        parent = self.parents.get(node)
        while parent is not None:
            if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef):
                return parent.name
            parent = self.parents.get(parent)
        return ""


def _words(node: ast.AST) -> list[str]:
    """The names a node holds, and the text of a string."""
    match node:
        case ast.Name(id=word) | ast.Attribute(attr=word) | ast.arg(arg=word):
            return [word]
        case ast.FunctionDef(name=word) | ast.AsyncFunctionDef(name=word) | ast.ClassDef(name=word):
            return [word]
        case ast.keyword(arg=str(word)) | ast.Constant(value=str(word)):
            return [word]
        case ast.alias(name=word, asname=other):
            return [*word.split("."), other or ""]
        case ast.ImportFrom(module=str(word)):
            return word.split(".")
        case _:
            return []


def _annotations(node: ast.AST) -> list[ast.expr]:
    match node:
        case ast.arg(annotation=ast.expr() as annotation) | ast.AnnAssign(annotation=annotation):
            return [annotation]
        case (
            ast.FunctionDef(returns=ast.expr() as annotation)
            | ast.AsyncFunctionDef(returns=ast.expr() as annotation)
            | ast.TypeAlias(value=annotation)
        ):
            return [annotation]
        case _:
            return []


def _on_self(node: ast.Attribute) -> bool:
    return isinstance(node.value, ast.Name) and node.value.id == "self"


def _is_constant(node: ast.expr) -> bool:
    match node:
        case ast.Constant():
            return True
        case ast.Tuple(elts=parts) | ast.List(elts=parts) | ast.Set(elts=parts):
            return all(map(_is_constant, parts))
        case ast.Call(func=function, args=parts, keywords=[]):
            return ast.unparse(function) in PURE_CALLS and all(map(_is_constant, parts))
        case _:
            return False


def _decorated_plainly(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> bool:
    return all(
        DECORATOR_CALLS.fullmatch(ast.unparse(decorator.func))
        for decorator in node.decorator_list
        if isinstance(decorator, ast.Call)
    )


def test_the_suite_keeps_every_rule():
    files = {
        path.relative_to(SUITE).as_posix(): path.read_text(encoding="utf-8")
        for path in SUITE.rglob("*.py")
    }
    scan = inspect_suite(files)

    assert scan.breaches == []
    assert "check_gate.py" in files
    assert (scan.orders, scan.skips) == (1, 1)


CLEAN = {
    "__main__.py": "import sys\n\nsys.exit(0)\n",
    "gate.py": '''
"""Builds orders for a dry run."""
import os
import re
from decimal import Decimal
from pathlib import Path

import pytest

from pyfidelity import Order
from tests.integration.credentials import get_credentials

LIMIT = Decimal("1.5")
NAMES = ("laundry", Path("x"), re.compile("sundry"))

type Build = Callable[[], Order]


class Gate:
    def __init__(self):
        self._order = None

    async def preview_account(self) -> str:
        """Skip the dry preview."""
        pytest.skip("none given")

    def build_order(self, account: str) -> Order:
        return Order(account_number=account, dry=True)

    def read(self, parser):
        self._order = os.environ.get("PYFIDELITY_LIVE_PROOF_ACCOUNT")
        os.environ.pop("PYTEST_ADDOPTS", None)
        parser.add_argument("--session", metavar="PATH")
        return isinstance(self._order, pytest.skip.Exception)
''',
    "library.py": """
from pyfidelity._core import _page_fetch


async def read(client):
    await client._browser.goto("x")
""",
    "check_gate.py": """
import pytest


@pytest.mark.asyncio(loop_scope="module")
async def test_preview_138_x(gate):
    await gate.preview_account()
""",
}


def test_a_clean_source_breaks_no_rule():
    assert inspect_suite(CLEAN).breaches == []


def in_function(code: str) -> str:
    return "\n\ndef planted(x, order, parser, client):\n    " + code.replace("\n", "\n    ") + "\n"


@pytest.mark.parametrize(
    ("rules", "file", "code"),
    [
        ("dry, input", "gate.py", in_function('parser.add_argument("--dry")')),
        ("dry, input", "gate.py", in_function('parser.add_argument("--no-dry")')),
        ("dry", "gate.py", in_function("return client(dry=x)")),
        ("dry", "gate.py", in_function("dry_run = x")),
        ("dry", "gate.py", in_function("return x.isDry")),
        ("dry", "gate.py", in_function('return x["DRY_RUN"]')),
        ("order built", "gate.py", in_function("return Order(account_number=x, dry=True)")),
        ("order built", "gate.py", in_function("return type(order)(symbol=x)")),
        ("order built", "gate.py", in_function("build = Order\nreturn build(symbol=x)")),
        ("order built", "gate.py", in_function("return x.models.Order")),
        ("order built", "gate.py", "\n\nclass Live(Order):\n    pass\n"),
        ("order built", "library.py", "\nfrom pyfidelity import Order as Request\n"),
        ("order changed", "gate.py", in_function("order.quantity = 2")),
        ("order changed", "gate.py", in_function("order.quantity += 2")),
        ("order changed", "gate.py", in_function("for order.quantity in x:\n    pass")),
        ("order changed", "gate.py", in_function("del order.quantity")),
        ("order changed", "gate.py", in_function('setattr(order, "d" + "ry", x)')),
        ("order changed", "gate.py", in_function('object.__setattr__(order, "d" + "ry", x)')),
        ("order changed", "gate.py", in_function('order.__dict__["d" + "ry"] = x')),
        ("order changed", "gate.py", in_function('vars(order)["d" + "ry"] = x')),
        ("order changed", "gate.py", in_function("return dataclasses.replace(order, **x)")),
        ("order changed", "gate.py", "\nfrom copy import replace\n"),
        ("order changed", "gate.py", in_function("return order.__replace__(**x)")),
        ("order changed", "gate.py", in_function("exec(x)")),
        ("order changed", "gate.py", in_function("return eval(x)")),
        ("order changed", "gate.py", in_function("return __import__(x)")),
        ("order changed", "gate.py", in_function("return importlib.import_module(x)")),
        ("order changed", "gate.py", in_function("return getattr(client, x)")),
        ("input", "gate.py", in_function('parser.add_argument("--live")')),
        ("input", "gate.py", in_function('parser.add_argument("--session", "--live")')),
        ("input", "gate.py", in_function("add = parser.add_argument\nadd(x)")),
        ("input", "gate.py", in_function('return os.environ.get("PYFIDELITY_LIVE")')),
        ("input", "gate.py", in_function("return os.environ.get(x)")),
        ("input", "gate.py", in_function('return os.environ["PYFIDELITY_LIVE_PROOF_ACCOUNT"]')),
        ("input", "gate.py", in_function('return os.getenv("PYFIDELITY_LIVE")')),
        ("input", "gate.py", in_function('return os.environ.get("PYTEST_ADDOPTS")')),
        ("input", "gate.py", "\nfrom os import environ\n"),
        ("input", "gate.py", in_function('return x.config.getoption("--live")')),
        ("input", "gate.py", in_function('return x.config.getini("live")')),
        ("input", "gate.py", in_function("return x.config.option")),
        ("input", "gate.py", in_function("return sys.argv")),
        ("private name", "gate.py", in_function("return client._browser")),
        ("private name", "library.py", in_function("return client._auth")),
        ("private name", "gate.py", "\nfrom pyfidelity._core import trading\n"),
        ("private name", "library.py", "\nfrom pyfidelity._settings import ClientSettings\n"),
        (
            "private name",
            "gate.py",
            "\n\nclass X:\n    def y(self):\n        self._browser.goto()\n",
        ),
        ("page input", "library.py", in_function('return client._browser.click("x")')),
        ("page input", "library.py", in_function('return client._browser.fill("x", "y")')),
        ("page input", "library.py", in_function('return client._browser.type_text("x", "y")')),
        ("page input", "library.py", in_function('return client._browser.press_key("Enter")')),
        ("page input", "library.py", in_function('return client._browser.locator("x")')),
        ("page input", "library.py", in_function('return x.get_by_role("button")')),
        ("page input", "library.py", in_function('return x.evaluate("submit()")')),
        ("page input", "library.py", in_function("return x.keyboard")),
        ("page input", "library.py", in_function("return x.mouse")),
        ("submission", "gate.py", in_function('return "Place Order"')),
        ("submission", "gate.py", in_function('return f"{x} place  order"')),
        ("submission", "gate.py", in_function("return OrderOutcome.PLACED")),
        ("submission", "gate.py", in_function('return OrderOutcome("placed")')),
        ("submission", "gate.py", in_function("return x.confirmation_number")),
        ("submission", "gate.py", in_function("return x.VISIBLE_PLACE_ORDER_BUTTON")),
        ("submission", "gate.py", "\nfrom pyfidelity import OrderMayBePlacedError\n"),
        ("submission", "library.py", "\nfrom pyfidelity._pages import preview\n"),
        ("import", "gate.py", "\nfrom tests.integration import conftest\n"),
        ("import", "gate.py", "\nimport tests.integration.test_03_trading\n"),
        ("import", "gate.py", "\nimport run_integration_tests\n"),
        ("import", "gate.py", in_function('subprocess.run(["run_integration_tests.py"])')),
        ("import", "gate.py", "\nfrom pyfidelity import *\n"),
        ("skip", "gate.py", in_function('pytest.skip("not today")')),
        ("skip", "gate.py", in_function("raise pytest.skip.Exception(x)")),
        ("skip", "gate.py", in_function('pytest.importorskip("x")')),
        ("skip", "gate.py", in_function('pytest.xfail("known")')),
        ("skip", "gate.py", in_function("raise unittest.SkipTest(x)")),
        ("skip", "check_gate.py", "\n\n@pytest.mark.skip\nasync def test_1_x():\n    pass\n"),
        ("skip", "check_gate.py", "\n\n@pytest.mark.skipif(True)\ndef test_1_x():\n    pass\n"),
        ("skip", "check_gate.py", "\n\n@pytest.mark.xfail\ndef test_1_x():\n    pass\n"),
        ("skip", "check_gate.py", "\n\nasync def test_1_x(gate):\n    gate.preview_account()\n"),
        ("assert", "check_gate.py", in_function("assert x == order")),
        ("module level", "gate.py", "\nprint(LIMIT)\n"),
        ("module level", "gate.py", '\nif LIMIT:\n    NAME = "x"\n'),
        ("module level", "gate.py", '\nTEXT = Path("x").read_text()\n'),
        ("module level", "gate.py", '\n\nclass X:\n    text = open("x")\n'),
        ("module level", "gate.py", '\n\ndef read(text=open("x")):\n    return text\n'),
        ("module level", "gate.py", "\n\n@register(1)\ndef read():\n    pass\n"),
        ("file name", "gate.py", "\n\ndef test_1_x():\n    pass\n"),
        ("file name", "conftest.py", ""),
        ("file name", "test_gate.py", ""),
        ("file name", "gate_test.py", ""),
    ],
    ids=lambda value: " ".join(value.split()),
)
def test_a_planted_breach_is_reported(rules: str, file: str, code: str):
    planted = {**CLEAN, file: CLEAN.get(file, "") + code}

    assert inspect_suite(planted).rules == set(rules.split(", "))


@pytest.mark.parametrize(
    ("replaced", "rules"),
    [
        ("dry=False", {"dry"}),
        ("dry=flag", {"dry"}),
        ("dry=1", {"dry"}),
        ("symbol=x", {"dry"}),
        ("dry=True, **more", {"order built"}),
    ],
)
def test_an_order_that_could_be_live_is_reported(replaced: str, rules: set[str]):
    source = CLEAN["gate.py"].replace("dry=True", replaced)

    assert inspect_suite({**CLEAN, "gate.py": source}).rules == rules


def test_the_names_the_inspection_forbids_are_the_librarys():
    """A renamed one would leave its rule guarding nothing."""
    assert inspect.isfunction(AsyncTradingModule._execute_order)
    assert inspect.isfunction(_confirmation.read_confirmation_number)
    assert inspect.isfunction(_preview_check.check_preview)
    assert {"placed_at", "confirmation_number"} <= set(OrderResult.__dataclass_fields__)
    assert OrderOutcome.PLACED.value in SUBMISSION
    assert "VISIBLE_PLACE_ORDER_BUTTON" in SUBMISSION
    input_methods = {"click", "fill", "type_text", "press_key", "select_option", "locator"}
    assert input_methods <= set(dir(AsyncBrowserManager)) & PAGE_INPUT


# --- The stand-in for the library ---

USERNAME = "plum.harbor"
PASSWORD = "Tr0ub4dor-x9"  # noqa: S105 -- made up
CODE = "482913"
ACCOUNT = "Z41827365"
ACCOUNT_NAME = "Quillfeather 88 Reserve"
OTHER_ACCOUNT = "Y20406080"
OTHER_NAME = "Marrowby Trust"
BALANCE = "73918.46"
PLANTED = (
    USERNAME,
    PASSWORD,
    CODE,
    "482914",
    ACCOUNT,
    ACCOUNT[1:],
    ACCOUNT[-4:],
    ACCOUNT_NAME,
    OTHER_ACCOUNT,
    OTHER_NAME,
    BALANCE,
    "73,918.46",
    "NVQX",
    "signin/retail",
)

PRICE_DECIMALS = 2
QUANTITY_DECIMALS = 3

UNSET = object()


def places(number: Decimal | None) -> int:
    """How many decimals a number is written with."""
    return 0 if number is None else len(str(number).partition(".")[2])


def positions_csv(*rows: str) -> str:
    return "\n".join(
        [
            "Account number,Account name,Symbol,Description,Type",
            *rows,
            "",
            '"The data and information in this spreadsheet is provided to you"',
        ]
    )


class StandInBrowser:
    def __init__(self) -> None:
        self.url = "https://digital.fidelity.com/ftgw/digital/portfolio/summary"

    async def goto(self, url: str) -> None:
        self.url = url


class StandIn:
    """Plays the library and Fidelity behind it, and remembers what was asked.

    `script` holds answers by method, each used once before the usual one: an exception is
    raised, anything else returned.
    """

    def __init__(self, session_path: Path) -> None:
        self.session_path = session_path
        self.calls: list[tuple[str, object]] = []
        self.script: dict[str, list[object]] = {}
        self.typed = [CODE]
        self.seconds = 0.0
        self.clients = 0
        self.names_are_known = False
        self.logged_in = False
        self.approved = False
        self.wrong_login: Exception | None = InvalidCredentialsError("Refused")
        self.stays_logged_in = False
        self.on_order: Callable[[Order], object] = lambda order: UNSET
        self.entered: Callable[[EnteredOrder], EnteredOrder] = lambda entered: entered
        self.close_error: Exception | None = None

        self.cash = {
            "totalAcctCashToWithdraw": Decimal(BALANCE),
            "cashWithoutEquity": Decimal(BALANCE),
            "totalCashWithMargin": Decimal(BALANCE),
        }
        self.raw_accounts = [
            _TransferAccount(OTHER_ACCOUNT, OTHER_NAME, {}),
            _TransferAccount(ACCOUNT, ACCOUNT_NAME, dict(self.cash)),
        ]
        self.csv = positions_csv(
            f"{ACCOUNT},{ACCOUNT_NAME.upper()},FCASH**,HELD IN FCASH,Cash",
            f"{ACCOUNT},{ACCOUNT_NAME.upper()},NVQX,NOVAQUARTZ,Cash",
        )
        received = datetime.now(UTC)
        self.core = Position(
            account_number=ACCOUNT,
            account_name=ACCOUNT_NAME.upper(),
            symbol="FCASH",
            position_type=PositionType.CASH,
            current_value=Decimal(BALANCE),
            downloaded_at=received,
        )
        self.held = replace(self.core, symbol="NVQX", position_type=PositionType.LONG)
        self.account = Account(
            account_number=ACCOUNT,
            account_name=ACCOUNT_NAME,
            total_value=Decimal(BALANCE),
            cash_available_to_withdraw=Decimal(BALANCE),
            balances_as_of=received - timedelta(hours=1),
            positions=[self.core, self.held],
        )
        self.managed = Account(
            account_number=OTHER_ACCOUNT,
            account_name=OTHER_NAME,
            total_value=None,
            cash_available_to_withdraw=None,
        )

    def count(self, method: str) -> int:
        return [name for name, _ in self.calls].count(method)

    @property
    def passwords(self) -> list[object]:
        """The password of each login() call, in order."""
        return [detail for name, detail in self.calls if name == "login"]

    def make_client(self, **options: object) -> FidelityAsyncClient:
        assert options == {"headless": True, "session_file_path": self.session_path}
        self.clients += 1
        return cast(FidelityAsyncClient, StandInClient(self))

    async def ask_code(self, prompt: str) -> str:
        self.calls.append(("ask_code", prompt))
        return self.typed.pop(0)

    def clock(self) -> float:
        return self.seconds

    def planted_text(self) -> str:
        """Every private value, but the names only once the run has read an account."""
        values = [USERNAME, PASSWORD, BALANCE, "73,918.46", f"***{ACCOUNT[-4:]}"]
        if CODE not in self.typed:
            values.append(CODE)
        if self.names_are_known:
            values += [ACCOUNT, ACCOUNT_NAME, ACCOUNT_NAME.upper(), OTHER_ACCOUNT, OTHER_NAME]
        return f"{' '.join(values)} at https://digital.fidelity.com/prgw/digital/signin/retail"

    def give(self, answer: object) -> object:
        """Return an answer, or raise it with every private value added to its text."""
        if isinstance(answer, FidelityAPIError):
            answer.message = f"{answer.message} {self.planted_text()}"
            answer.args = (answer.message,)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def scripted(self, method: str, detail: object = None) -> object:
        """Note the call and give the script's next answer to it, or UNSET without one."""
        self.calls.append((method, detail))
        answers = self.script.get(method)
        return self.give(answers.pop(0)) if answers else UNSET

    def log_in(self) -> None:
        self.logged_in = True
        self.session_path.write_text("a session", encoding="utf-8")

    def answer_order(self, order: Order) -> object:
        answer = self.on_order(order)
        if answer is not UNSET:
            return answer
        if order.account_number != ACCOUNT:
            return TicketMismatchError("Not in the list")
        if order.symbol != "AAPL":
            self.seconds += 4
            return SymbolNotFoundError(
                "Unknown",
                symbol=order.symbol,
                context={"error_code": "10", "error_text": f"Unknown {self.planted_text()}"},
            )
        if places(order.quantity) > QUANTITY_DECIMALS:
            return refusal(QUANTITY_DECIMALS)
        if places(order.limit_price) > PRICE_DECIMALS:
            return refusal(PRICE_DECIMALS)
        return result_of(order, OrderOutcome.PREVIEWED)

    async def enter_order(
        self, browser: AsyncBrowserManager, order: Order, ask_quote_service: AskQuoteService
    ) -> EnteredOrder:
        self.calls.append(("enter_order", browser.url))
        return self.entered(
            EnteredOrder(
                account_number=order.account_number,
                symbol=order.symbol,
                action=order.action,
                quantity=order.quantity,
                order_type=order.order_type,
                limit_price=order.limit_price,
                time_in_force="Day",
            )
        )


def refusal(decimals: int) -> ValidationError:
    return ValidationError(
        f"Fidelity's trade ticket doesn't take this: it takes at most {decimals} decimal places"
    )


def result_of(order: Order, outcome: OrderOutcome) -> OrderResult:
    return OrderResult(
        request=order,
        outcome=outcome,
        entered_order_type=order.order_type,
        entered_limit_price=order.limit_price,
        placed_at=None,
        confirmation_number=None,
    )


class StandInAccounts:
    """The raw reads of the account module."""

    def __init__(self, fidelity: StandIn) -> None:
        self.fidelity = fidelity

    async def _fetch_transfer_accounts(self, operation: str) -> _TransferListing:
        return _TransferListing(self.fidelity.raw_accounts, "", 200)

    async def download_positions_csv(self) -> _PositionsDownload:
        return _PositionsDownload(self.fidelity.csv, datetime.now(UTC))


class StandInClient:
    """Answers the client's calls that the suite makes."""

    def __init__(self, fidelity: StandIn) -> None:
        self.fidelity = fidelity
        self._browser = StandInBrowser()
        self._accounts = StandInAccounts(fidelity)
        # The real one, whose request check reads nothing from the page.
        self._trading = AsyncTradingModule(cast(AsyncBrowserManager, self._browser))

    @property
    def is_authenticated(self) -> bool:
        return self.fidelity.logged_in

    async def close(self) -> None:
        self.fidelity.calls.append(("close", None))
        self.fidelity.give(self.fidelity.close_error)

    async def login(
        self, username: str, password: str, *, save_device: bool = True, save_session: bool = True
    ) -> None:
        assert username == USERNAME
        answer = self.fidelity.scripted("login", password)
        if password != PASSWORD:
            self.fidelity.logged_in = self.fidelity.stays_logged_in
            answer = self.fidelity.give(self.fidelity.wrong_login)
        if answer is UNSET:
            self.fidelity.give(AppNotificationRequiredError())
        self.fidelity.log_in()

    async def confirm_2fa(self, *, timeout_ms: int = 120_000, save_session: bool = True) -> None:
        if (
            self.fidelity.scripted("confirm_2fa", timeout_ms) is UNSET
            and not self.fidelity.approved
        ):
            self.fidelity.seconds += timeout_ms / 1000
            self.fidelity.give(AppNotificationRequiredError())
        self.fidelity.log_in()

    async def request_sms_code(self) -> bool:
        answer = self.fidelity.scripted("request_sms_code")
        self.fidelity.approved = answer is False
        return answer is not False

    async def submit_2fa(
        self, code: str, *, save_device: bool = True, save_session: bool = True
    ) -> None:
        if self.fidelity.scripted("submit_2fa", code) is UNSET and code != CODE:
            self.fidelity.give(TwoFactorCodeRejectedError("Rejected"))
        self.fidelity.log_in()

    async def load_session(self) -> bool:
        answer = self.fidelity.scripted("load_session")
        self.fidelity.logged_in = self.fidelity.session_path.exists() and answer is not False
        return self.fidelity.logged_in

    async def get_accounts(self, *, allow_unreadable_balances: bool = False) -> list[Account]:
        self.fidelity.scripted("get_accounts")
        self.fidelity.names_are_known = True
        return [self.fidelity.managed, self.fidelity.account]

    async def get_current_price(self, symbol: str) -> Decimal:
        self.fidelity.scripted("get_current_price", symbol)
        return Decimal("187.43")

    async def place_order(self, order: Order) -> OrderResult:
        assert order.dry is True
        self.fidelity.calls.append(("place_order", order))
        return cast(OrderResult, self.fidelity.give(self.fidelity.answer_order(order)))


@pytest.mark.parametrize(
    "method",
    [
        name
        for name, member in vars(StandInClient).items()
        if inspect.isfunction(member) and not name.startswith("_")
    ],
)
def test_the_stand_in_has_the_clients_signatures(method: str):
    assert inspect.signature(getattr(StandInClient, method)) == inspect.signature(
        getattr(FidelityAsyncClient, method)
    )


def test_the_stand_ins_private_parts_have_the_librarys_signatures():
    def parameters(function: Callable[..., Any]) -> list[str]:
        return list(inspect.signature(function).parameters)

    assert parameters(StandIn.enter_order) == ["self", *parameters(enter_order)]
    for name in ("_fetch_transfer_accounts", "download_positions_csv"):
        assert parameters(getattr(StandInAccounts, name)) == parameters(
            getattr(AsyncAccountModule, name)
        )
    client = FidelityAsyncClient()
    assert isinstance(client._accounts, AsyncAccountModule)
    assert isinstance(client._trading, AsyncTradingModule)
    assert isinstance(client._browser, AsyncBrowserManager)


# --- Rehearsal ---


class Terminal:
    def __init__(self, *, answers: bool) -> None:
        self.answers = answers

    def isatty(self) -> bool:
        return self.answers


LINE = re.compile(r"(#\d+(?: preview)?) (passed|failed|not run): (.+)")


@dataclass
class Rehearsal:
    """What one run printed and returned."""

    exit_code: int
    output: str

    def __post_init__(self) -> None:
        self.lines = [
            (line[1], line[2], line[3])
            for line in map(LINE.fullmatch, self.output.splitlines())
            if line is not None
        ]

    def labels(self, status: str) -> list[str]:
        return [label for label, found, _ in self.lines if found == status]

    def text(self, label: str) -> str:
        return next(text for found, _, text in self.lines if found == label)


type Rehearse = Callable[..., Rehearsal]


@pytest.fixture
def fidelity(tmp_path: Path) -> StandIn:
    return StandIn(tmp_path / "session.json")


@pytest.fixture
def rehearse(
    fidelity: StandIn, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> Rehearse:
    """Run the command on the stand-in, and check that it shows no private value."""
    monkeypatch.setenv("FIDELITY_USERNAME", USERNAME)
    monkeypatch.setenv("FIDELITY_PASSWORD", PASSWORD)
    monkeypatch.setenv("PYFIDELITY_LIVE_PROOF_TRADING_ACCOUNT", ACCOUNT)
    monkeypatch.setattr(sys, "stdin", Terminal(answers=True))
    monkeypatch.setattr(library, "enter_order", fidelity.enter_order)

    def run(*arguments: str) -> Rehearsal:
        with monkeypatch.context() as patch:
            # Without this test's own handlers, logging falls back to the terminal.
            patch.setattr(logging.getLogger(), "handlers", [])
            exit_code = runner.main(
                ["--session", str(fidelity.session_path), *arguments],
                make_client=fidelity.make_client,
                ask_code=fidelity.ask_code,
                clock=fidelity.clock,
            )
            logging.getLogger("asyncio").error("Never retrieved: %s", fidelity.planted_text())
        output = "".join(capfd.readouterr())
        shown = [value for value in PLANTED if value.lower() in output.lower()]
        assert shown == []
        return Rehearsal(exit_code, output)

    return run


def test_the_whole_gate_passes_with_two_logins(fidelity: StandIn, rehearse: Rehearse):
    run = rehearse()

    assert [label for label, _, _ in run.lines] == GATE_ORDER
    assert run.labels("passed") == GATE_ORDER
    assert run.exit_code == 0
    assert run.output.splitlines()[-1] == "Every required check passed."
    assert fidelity.passwords == [PASSWORD, gate.WRONG_PASSWORD]
    assert [name for name, _ in fidelity.calls][-2:] == ["login", "close"]
    assert fidelity.count("request_sms_code") == 1
    assert (fidelity.clients, fidelity.count("close")) == (1, 1)
    assert [code for name, code in fidelity.calls if name == "submit_2fa"] == ["482914", CODE]
    assert run.text("#143") == "the ticket takes 2 decimals in the limit price, and no more"
    assert run.text("#217") == "the ticket takes 3 decimals in the quantity, and no more"
    assert "not found after 4 s; the quote service's code: 10, text: Unknown" in run.text("#220")
    assert "invalid-credentials message was shown" in run.text("#205")


def test_the_orders_of_the_gate(fidelity: StandIn, rehearse: Rehearse):
    rehearse()

    orders = [cast(Order, detail) for name, detail in fidelity.calls if name == "place_order"]
    assert [(o.account_number, o.symbol, str(o.quantity), str(o.limit_price)) for o in orders] == [
        (ACCOUNT[1:], "AAPL", "1", "None"),
        (ACCOUNT, "AAPL", "1", "187.123456789"),
        (ACCOUNT, "AAPL", "1", "187.123"),
        (ACCOUNT, "AAPL", "1.123456789", "None"),
        (ACCOUNT, "AAPL", "1.1234", "None"),
        (ACCOUNT, "QZXJWVKQ", "1", "None"),
        (ACCOUNT, "AAPL", "1", "187.12"),
        (ACCOUNT, "AAPL", "1.5", "None"),
    ]
    entered_on = {detail for name, detail in fidelity.calls if name == "enter_order"}
    assert entered_on == {library.ticket.TRADE_URL}


def test_without_a_trading_account_only_the_previews_do_not_run(
    rehearse: Rehearse, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("PYFIDELITY_LIVE_PROOF_TRADING_ACCOUNT")

    run = rehearse()

    assert run.labels("not run") == PREVIEWS
    assert run.labels("passed") == REQUIRED
    assert run.exit_code == 0


def test_a_required_check_that_skips_has_failed(fidelity: StandIn, rehearse: Rehearse):
    fidelity.script["get_accounts"] = [pytest.skip.Exception("not today")]

    run = rehearse()

    assert run.labels("failed") == ["#214"]
    assert run.labels("not run") == []
    assert run.exit_code == 1


AFTER_LOGIN = [label for label in GATE_ORDER if label not in ("#203", "#204")]
WRONG_LOGIN = ["#146", "#205"]
LIMIT_PREVIEWS = ["#138 preview", "#139 preview", "#216 preview", "#221 preview"]
MARKET_PREVIEWS = ["#139 preview", "#216 preview", "#217 preview", "#221 preview"]


@dataclass(frozen=True)
class Case:
    """A gate in which something goes wrong, and all that may come of it."""

    name: str
    change: Callable[[StandIn], object]
    failed: dict[str, str]
    """The checks that fail, with a part of each one's reason; every other one passes."""
    logins: int = 2
    texts: int = 1


def script(method: str, *answers: object) -> Callable[[StandIn], object]:
    return lambda fidelity: fidelity.script.update({method: list(answers)})


def change(**values: object) -> Callable[[StandIn], object]:
    return lambda fidelity: vars(fidelity).update(values)


def change_account(**values: object) -> Callable[[StandIn], object]:
    return lambda fidelity: vars(fidelity.account).update(values)


def change_position(**values: object) -> Callable[[StandIn], object]:
    return lambda fidelity: vars(fidelity.held).update(values)


def change_cash(**values: Decimal | None) -> Callable[[StandIn], object]:
    return lambda fidelity: change(
        raw_accounts=[_TransferAccount(ACCOUNT, ACCOUNT_NAME, {**fidelity.cash, **values})]
    )(fidelity)


def change_csv(old: str, new: str, count: int = -1) -> Callable[[StandIn], object]:
    return lambda fidelity: change(csv=fidelity.csv.replace(old, new, count))(fidelity)


def change_entry(
    field_name: str, value: object, chosen: Callable[[EnteredOrder], bool]
) -> Callable[[StandIn], object]:
    """Let the ticket hold something else for the orders chosen."""

    def entered(held: EnteredOrder) -> EnteredOrder:
        return replace(held, **{field_name: value}) if chosen(held) else held

    return change(entered=entered)


def answer_orders(chosen: Callable[[Order], bool], *answers: object) -> Callable[[StandIn], object]:
    """Give these answers, in turn, to the orders chosen; the last one from then on."""
    left = list(answers)

    def on_order(order: Order) -> object:
        if not chosen(order):
            return UNSET
        answer = left.pop(0) if len(left) > 1 else left[0]
        if callable(answer):
            return answer(order)
        return answer

    return change(on_order=on_order)


def previewed(order: Order) -> object:
    return result_of(order, OrderOutcome.PREVIEWED)


def placed(order: Order) -> object:
    return result_of(order, OrderOutcome.PLACED)


def limit_places(*wanted: int) -> Callable[[Order | EnteredOrder], bool]:
    return lambda order: order.limit_price is not None and places(order.limit_price) in wanted


def quantity_places(*wanted: int) -> Callable[[Order | EnteredOrder], bool]:
    return lambda order: places(order.quantity) in wanted


def is_shortened(order: Order) -> bool:
    return order.account_number == ACCOUNT[1:]


def is_unknown(order: Order) -> bool:
    return order.symbol != "AAPL" and not is_shortened(order)


def all_failing(labels: Sequence[str], reason: str) -> dict[str, str]:
    return dict.fromkeys(labels, reason)


NO_SESSION = all_failing(AFTER_LOGIN, "no saved session")
WEEK_AND_A_DAY = timedelta(days=8)

CASES = [
    # The login, and what is left of the session after it
    Case(
        "no 2FA",
        script("login", None),
        all_failing(["#203", "#204"], "no second factor"),
        texts=0,
    ),
    Case(
        "a text wanted at once",
        script("login", SMSCodeRequiredError()),
        {"#203": "SMSCodeRequiredError"},
    ),
    Case(
        "an authenticator code wanted",
        script("login", TOTPCodeRequiredError()),
        {"#203": "TOTPCodeRequiredError"},
    ),
    Case(
        "the login refused",
        script("login", InvalidCredentialsError("Refused")),
        {**all_failing(["#203", "#204"], "InvalidCredentialsError"), **NO_SESSION},
        logins=1,
        texts=0,
    ),
    Case(
        "the login fails in the browser",
        script("login", BrowserTimeoutError("Slow")),
        {**all_failing(["#203", "#204"], "BrowserTimeoutError"), **NO_SESSION},
        logins=1,
        texts=0,
    ),
    Case(
        "approved during the wait",
        script("confirm_2fa", None),
        all_failing(["#203", "#204"], "approved"),
        texts=0,
    ),
    Case(
        "approved when the text is asked for",
        script("request_sms_code", False),
        all_failing(["#203", "#204"], "approved"),
    ),
    Case(
        "approved, but the login never finishes",
        lambda fidelity: (
            script("request_sms_code", False)(fidelity),
            fidelity.script.update(
                confirm_2fa=[AppNotificationRequiredError(), BrowserTimeoutError("Slow")]
            ),
        ),
        {
            "#203": "didn't finish: BrowserTimeoutError",
            "#204": "didn't finish: BrowserTimeoutError",
            **NO_SESSION,
        },
        logins=1,
    ),
    Case(
        "the wait ends at once",
        script("confirm_2fa", AppNotificationRequiredError()),
        {"#203": "ended after 0 s"},
    ),
    Case(
        "the wait lasts too long",
        change(clock=iter([0.0, 61.0, 0.0, 4.0]).__next__),
        {"#203": "ended after 61 s"},
    ),
    Case(
        "the notification ends during the wait",
        script("confirm_2fa", AppNotificationFailedError()),
        {"#203": "AppNotificationFailedError"},
    ),
    Case(
        "the wait fails in the browser",
        script("confirm_2fa", BrowserTimeoutError("Slow")),
        {"#203": "BrowserTimeoutError"},
    ),
    Case(
        "the wait ends the login",
        script("confirm_2fa", LoginPageChangedError("Unknown page")),
        {**all_failing(["#203", "#204"], "LoginPageChangedError"), **NO_SESSION},
        logins=1,
        texts=0,
    ),
    Case(
        "no text route",
        script("request_sms_code", AuthenticationError("No text offered")),
        {**all_failing(["#203", "#204"], "No text offered"), **NO_SESSION},
        logins=1,
    ),
    Case(
        "the text may have been sent",
        script("request_sms_code", BrowserTimeoutError("Slow")),
        {"#203": "BrowserTimeoutError"},
    ),
    Case("a mistyped code", change(typed=["111111", CODE]), {}),
    Case("letters for a code", change(typed=["48291E", CODE]), {}),
    Case("no answer for a code", change(typed=["", CODE]), {}),
    Case(
        "a code mistyped twice",
        change(typed=["111111", "222222"]),
        {"#204": "asked for twice", **NO_SESSION},
        logins=1,
    ),
    Case(
        "the code can't be read",
        change(typed=[]),
        {"#204": "couldn't be read: IndexError", **NO_SESSION},
        logins=1,
    ),
    Case(
        "the wrong code accepted",
        script("submit_2fa", None),
        {"#204": "one digit changed was accepted"},
    ),
    Case(
        "the wrong code not answered",
        script("submit_2fa", BrowserTimeoutError("Slow")),
        {"#204": "wasn't rejected: BrowserTimeoutError"},
    ),
    Case(
        "the wrong code ends the login",
        script("submit_2fa", RateLimitedError("Blocked")),
        {"#204": "RateLimitedError", **NO_SESSION},
        logins=1,
    ),
    Case(
        "the right code not answered at first",
        script("submit_2fa", TwoFactorCodeRejectedError("Wrong"), BrowserTimeoutError("Slow")),
        {"#204": "got no answer: BrowserTimeoutError"},
    ),
    Case(
        "the right code ends the login",
        script("submit_2fa", TwoFactorCodeRejectedError("Wrong"), RateLimitedError("Blocked")),
        {"#204": "didn't log in: RateLimitedError", **NO_SESSION},
        logins=1,
    ),
    # Accounts
    Case("a margin row", change_csv(",Cash", ",Margin", 1), {"#214": "other than Cash"}),
    Case("no cash row", change_csv(",Cash", ","), {"#214": "holds no Cash"}),
    Case("another core fund", change_csv("NVQX", "SPAXX**"), {"#214": "a symbol other than"}),
    Case("no core fund", change_csv("FCASH**", "FCASH"), {"#214": "the download has no FCASH**"}),
    Case(
        "cash figures that differ",
        change_cash(cashWithoutEquity=Decimal("0.01")),
        {"#214": "differ in 1 accounts"},
    ),
    Case(
        "a missing cash figure",
        change_cash(cashWithoutEquity=None),
        {"#214": "no account reports all"},
    ),
    Case(
        "a short position",
        change_position(position_type=PositionType.SHORT),
        {"#214": "neither LONG nor CASH"},
    ),
    Case(
        "a core position that isn't cash",
        lambda fidelity: vars(fidelity.core).update(position_type=PositionType.LONG),
        {"#214": "a core position isn't CASH"},
    ),
    Case(
        "a cell that wasn't read",
        change_position(unparsed_fields={"last_price": BALANCE}),
        {"#214": "unparsed_fields names last_price"},
    ),
    Case("no positions", change_account(positions=[]), {"#214": "no position was read"}),
    Case("no balance time", change_account(balances_as_of=None), {"#214": "is missing"}),
    Case(
        "a balance time to come",
        change_account(balances_as_of=datetime.now(UTC) + timedelta(days=1)),
        {"#214": "in the future"},
    ),
    Case(
        "an old balance time",
        change_account(balances_as_of=datetime.now(UTC) - WEEK_AND_A_DAY),
        {"#214": "more than a week old"},
    ),
    Case(
        "accounts that can't be read at first",
        script("get_accounts", AccountError("Outage")),
        {"#214": "AccountError: Outage"},
    ),
    # The ticket
    Case(
        "another account selected",
        change_entry("account_number", OTHER_ACCOUNT, quantity_places(0)),
        {"#138": "holds another account"},
    ),
    Case(
        "a shortened account taken",
        answer_orders(is_shortened, previewed),
        {"#138": "wasn't refused"},
    ),
    Case(
        "a shortened account refused otherwise",
        answer_orders(is_shortened, ValidationError("Format")),
        {"#138": "ValidationError: Format"},
    ),
    Case(
        "a far too precise price taken",
        answer_orders(limit_places(9), previewed, refusal(2)),
        {"#143": "with 9 decimals wasn't refused"},
    ),
    Case(
        "a price refused without a number",
        answer_orders(limit_places(9), ValidationError("Under $1"), refusal(2)),
        {"#143": "names no number of decimals"},
    ),
    Case(
        "a price allowed what was refused",
        answer_orders(limit_places(9), refusal(9), refusal(2)),
        {"#143": "a limit price with 9 decimals allows as many"},
    ),
    Case(
        "another price held",
        change_entry("limit_price", Decimal("187.1"), limit_places(2)),
        {"#143": "holds another limit price"},
    ),
    Case(
        "a price one too precise taken",
        answer_orders(limit_places(3), previewed),
        {"#143": "with 3 decimals wasn't refused"},
    ),
    Case(
        "two limits named for a price",
        answer_orders(limit_places(3), refusal(1)),
        {"#143": "allows 2, the next 1"},
    ),
    Case(
        "a far too precise quantity taken",
        answer_orders(quantity_places(9), previewed),
        {"#217": "with 9 decimals wasn't refused"},
    ),
    Case(
        "a quantity refused without a number",
        answer_orders(quantity_places(9), ValidationError("Too many shares")),
        {"#217": "names no number of decimals"},
    ),
    Case(
        "another quantity held",
        change_entry("quantity", Decimal("1.1"), quantity_places(3)),
        {"#217": "holds another quantity"},
    ),
    Case(
        "a quantity one too precise taken",
        answer_orders(quantity_places(4), previewed),
        {"#217": "with 4 decimals wasn't refused"},
    ),
    Case(
        "two limits named for a quantity",
        answer_orders(quantity_places(4), refusal(2)),
        {"#217": "allows 3, the next 2"},
    ),
    Case(
        "an invented symbol taken",
        answer_orders(is_unknown, previewed),
        {"#220": "wasn't refused"},
    ),
    Case(
        "an invented symbol refused otherwise",
        answer_orders(is_unknown, TradingError("No price")),
        {"#220": "TradingError: No price"},
    ),
    # Previews
    Case(
        "the limit preview refused",
        answer_orders(
            limit_places(2), OrderRejectedError("Quoted", reason=OrderRejection.INSUFFICIENT_FUNDS)
        ),
        all_failing(LIMIT_PREVIEWS, "OrderRejectedError: insufficient_funds"),
    ),
    Case(
        "the market preview differs",
        answer_orders(quantity_places(1), TicketMismatchError("Quantity differs")),
        all_failing(MARKET_PREVIEWS, "TicketMismatchError: Quantity differs"),
    ),
    Case(
        "another outcome than previewed",
        answer_orders(limit_places(2), placed),
        all_failing(LIMIT_PREVIEWS, "otherwise than previewed"),
    ),
    # The login with a wrong password
    Case(
        "the open browser in the way",
        change(wrong_login=BrowserError("A browser is already opened")),
        all_failing(WRONG_LOGIN, "BrowserError"),
    ),
    Case(
        "a wrong password accepted",
        change(wrong_login=None),
        all_failing(WRONG_LOGIN, "went through"),
    ),
    Case(
        "an unknown page after the wrong password",
        change(wrong_login=LoginPageChangedError("Unknown page")),
        {"#205": "LoginPageChangedError: Unknown page"},
    ),
    Case(
        "still logged in after the wrong password",
        change(stays_logged_in=True),
        {"#205": "still logged in"},
    ),
]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_a_wrong_answer_fails_its_checks_and_no_other(
    case: Case, fidelity: StandIn, rehearse: Rehearse
):
    case.change(fidelity)

    run = rehearse()

    assert {label: text for label, status, text in run.lines if status == "failed"}.keys() == (
        case.failed.keys()
    )
    assert [label for label, reason in case.failed.items() if reason not in run.text(label)] == []
    assert run.labels("not run") == []
    assert run.exit_code == (1 if case.failed else 0)
    assert fidelity.passwords == [PASSWORD, gate.WRONG_PASSWORD][: case.logins]
    assert fidelity.count("request_sms_code") == case.texts
    assert fidelity.count("close") == 1


def test_every_check_has_a_case_that_fails_it():
    broken = {label for case in CASES if len(case.failed) < 5 for label in case.failed}

    assert broken == set(GATE_ORDER)


def test_a_rate_limit_passes_and_says_what_was_not_seen(fidelity: StandIn, rehearse: Rehearse):
    fidelity.wrong_login = RateLimitedError("Blocked")

    run = rehearse()

    assert run.labels("passed") == GATE_ORDER
    assert "invalid-credentials message wasn't seen" in run.text("#205")


# What must be there before a login


def test_without_credentials_every_required_check_fails(
    fidelity: StandIn, rehearse: Rehearse, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("FIDELITY_PASSWORD")

    run = rehearse()

    assert run.labels("failed") == GATE_ORDER
    for label in ("#203", "#204", "#146", "#205"):
        assert "no credentials" in run.text(label)
    assert (fidelity.passwords, fidelity.count("request_sms_code")) == ([], 0)
    assert run.exit_code == 1


def test_the_whole_gate_passes_with_a_session_file_already_there(
    fidelity: StandIn, rehearse: Rehearse
):
    fidelity.session_path.write_text("an earlier session", encoding="utf-8")

    run = rehearse()

    assert run.labels("passed") == GATE_ORDER
    assert run.exit_code == 0
    assert fidelity.passwords == [PASSWORD, gate.WRONG_PASSWORD]
    assert fidelity.count("load_session") == 0


def test_the_login_leaves_the_saved_device_in_place(fidelity: StandIn, rehearse: Rehearse):
    fidelity.session_path.write_text("an earlier session", encoding="utf-8")

    run = rehearse("203")

    assert run.labels("passed") == ["#203"]
    assert fidelity.passwords == [PASSWORD]
    assert fidelity.session_path.read_text(encoding="utf-8") == "an earlier session"


def test_without_a_terminal_neither_login_check_logs_in(
    fidelity: StandIn, rehearse: Rehearse, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(sys, "stdin", Terminal(answers=False))

    run = rehearse("203", "204")

    assert run.labels("failed") == ["#203", "#204"]
    assert "no terminal" in run.text("#203")
    assert fidelity.passwords == []


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (False, "no saved session that Fidelity accepts"),
        (SessionStateError("Cannot read"), "SessionStateError: Cannot read"),
    ],
)
def test_an_unusable_session_is_tried_once(
    answer: object, reason: str, fidelity: StandIn, rehearse: Rehearse
):
    fidelity.session_path.write_text("an ended session", encoding="utf-8")
    fidelity.script["load_session"] = [answer]

    run = rehearse("214", "138", "143", "217", "220", "146", "205")

    assert run.labels("failed") == [
        *REQUIRED[2:7],
        "#138 preview",
        "#217 preview",
        *WRONG_LOGIN,
    ]
    assert all(reason in text for _, _, text in run.lines)
    assert fidelity.count("load_session") == 1
    assert fidelity.passwords == []


# A part of the gate


def test_one_issue_uses_the_saved_session(fidelity: StandIn, rehearse: Rehearse):
    fidelity.session_path.write_text("a session", encoding="utf-8")

    run = rehearse("214")

    assert [(label, status) for label, status, _ in run.lines] == [("#214", "passed")]
    assert run.exit_code == 0
    assert fidelity.count("load_session") == 1
    assert fidelity.passwords == []
    assert run.output.splitlines()[-1].startswith(
        "Every required check that was chosen passed. Not chosen: #203, #204, #138,"
    )


def test_chosen_issues_run_in_the_gates_order_with_their_previews(
    fidelity: StandIn, rehearse: Rehearse
):
    fidelity.session_path.write_text("a session", encoding="utf-8")

    run = rehearse("205", "138", "214")

    assert run.labels("passed") == ["#214", "#138", "#138 preview", "#205"]


def test_the_preview_reads_the_price_decimals_itself(fidelity: StandIn, rehearse: Rehearse):
    fidelity.session_path.write_text("a session", encoding="utf-8")

    run = rehearse("139")

    assert run.labels("passed") == ["#139 preview"]
    prices = [
        str(cast(Order, order).limit_price)
        for name, order in fidelity.calls
        if name == "place_order"
    ]
    assert prices == ["187.123456789", "187.12", "None"]


@pytest.mark.parametrize("issues", [("146",), ("146", "205"), ("205",)])
def test_the_wrong_password_checks_share_one_login(
    issues: tuple[str, ...], fidelity: StandIn, rehearse: Rehearse
):
    fidelity.session_path.write_text("a session", encoding="utf-8")

    run = rehearse(*issues)

    assert run.labels("passed") == [f"#{issue}" for issue in issues]
    assert fidelity.passwords == [gate.WRONG_PASSWORD]


def test_the_login_checks_run_one_at_a_time(fidelity: StandIn, rehearse: Rehearse):
    run = rehearse("204")

    assert run.labels("passed") == ["#204"]
    assert (fidelity.passwords, fidelity.count("request_sms_code")) == ([PASSWORD], 1)


# Inputs


@pytest.mark.parametrize(
    ("variable", "failed"),
    [
        (ACCOUNT_VARIABLES[0], ["#138", "#143", "#217", "#220"]),
        (ACCOUNT_VARIABLES[1], PREVIEWS),
    ],
)
def test_an_account_that_is_not_listed_fails_its_checks(
    variable: str, failed: list[str], rehearse: Rehearse, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(variable, "X99887766")

    run = rehearse()

    assert run.labels("failed") == failed
    assert all("not among those" in run.text(label) for label in failed)
    assert "99887766" not in run.output


def test_an_account_is_found_in_the_form_it_is_printed_in(
    rehearse: Rehearse, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(ACCOUNT_VARIABLES[0], " z41-827365 ")

    assert rehearse().labels("passed") == GATE_ORDER


def test_an_unknown_issue_starts_nothing(fidelity: StandIn, rehearse: Rehearse):
    with pytest.raises(SystemExit) as stopped:
        rehearse("214", "999")

    assert stopped.value.code == 2
    assert (fidelity.clients, fidelity.calls) == (0, [])


def test_a_session_path_in_the_repository_is_refused(tmp_path: Path):
    link = tmp_path / "link"
    link.symlink_to(REPOSITORY / "tests")

    for refused in (REPOSITORY / "session.json", link / "session.json"):
        with pytest.raises(ValueError, match=r"only tests/integration/\.session/ is allowed"):
            runner.session_path(str(refused))
    with pytest.raises(ValueError, match="name a file"):
        runner.session_path(str(tmp_path))


def test_a_session_path_outside_or_in_the_ignored_folder_is_taken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    ignored = REPOSITORY / "tests" / "integration" / ".session"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # what expanduser() reads on Windows

    assert runner.session_path(str(ignored / "mine.json")) == ignored / "mine.json"
    assert runner.session_path("~/mine.json") == tmp_path.resolve() / "mine.json"
    default = runner.session_path(None)
    assert default.parent == ignored
    # Not the integration tests' file: a run replaces it only when --session names it.
    assert default.name != "fidelity_session.json"


def test_a_refused_session_path_starts_nothing(fidelity: StandIn, rehearse: Rehearse):
    with pytest.raises(SystemExit) as stopped:
        rehearse("--session", str(REPOSITORY / "session.json"))

    assert stopped.value.code == 2
    assert fidelity.clients == 0


# What a run prints and leaves


def known(*values: str) -> PrivateValues:
    private = PrivateValues()
    private.add(*values)
    return private


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (
            TradingError("No price: $12.50 for QUILL 88  Fund", context={"symbol": "NVQX"}),
            "TradingError: No price: $##.## for [private]",
        ),
        (
            LoginPageChangedError("Unknown: https://digital.fidelity.com/x. Log in"),
            "LoginPageChangedError: Unknown: [address] Log in",
        ),
        (
            OrderRejectedError(
                "Fidelity said: no",
                reason=OrderRejection.OTHER,
                fidelity_message="(011999) Account has nothing",
            ),
            "OrderRejectedError: other",
        ),
        (ValueError("could not read Quill 88 Fund"), "ValueError"),
        (CheckFailedError("2 of quill 88 fund"), "2 of [private]"),
    ],
)
def test_what_a_line_says_of_an_error(error: Exception, text: str):
    # The shorter value must not leave the rest of the longer one.
    assert error_text(error, known("Quill 88 Fund", "Quill", " ")) == text


def test_a_prepared_line_holds_no_private_value(capfd: pytest.CaptureFixture[str]):
    report = Report([], [])
    report.private.add("Quill Fund")

    report.say("the ticket holds quill  fund")

    assert capfd.readouterr().out == "the ticket holds [private]\n"


def test_whatever_is_typed_for_the_code_is_not_shown(fidelity: StandIn, rehearse: Rehearse):
    fidelity.typed = ["sunflower", CODE]
    fidelity.script["submit_2fa"] = [BrowserTimeoutError("No answer to sunflower")]

    assert "No answer to [private]" in rehearse().text("#204")


def test_an_unreadable_service_code_is_not_shown(fidelity: StandIn, rehearse: Rehearse):
    fidelity.on_order = lambda order: (
        SymbolNotFoundError("Unknown", context={"error_code": f"{BALANCE} left"})
        if is_unknown(order)
        else UNSET
    )

    assert "code: unreadable" in rehearse().text("#220")


def files_in(folder: Path) -> dict[Path, int]:
    return {path: path.stat().st_mtime_ns for path in folder.rglob("*") if path.is_file()}


def test_a_run_writes_nothing_but_the_session(
    fidelity: StandIn, rehearse: Rehearse, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTEST_ADDOPTS", f"--junitxml={tmp_path / 'report.xml'}")
    cache = files_in(REPOSITORY / ".pytest_cache")

    rehearse()

    assert list(files_in(tmp_path)) == [fidelity.session_path]
    assert files_in(REPOSITORY / ".pytest_cache") == cache


def test_an_interrupted_run_closes_the_client_and_fails(fidelity: StandIn, rehearse: Rehearse):
    fidelity.script["get_accounts"] = [KeyboardInterrupt()]

    run = rehearse()

    assert run.labels("passed") == ["#203", "#204"]
    assert run.labels("failed") == GATE_ORDER[2:]
    assert {run.text(label) for label in GATE_ORDER[2:]} == {"did not run"}
    assert run.exit_code == 1
    assert fidelity.count("close") == 1
    assert fidelity.passwords == [PASSWORD]


def test_a_browser_that_does_not_close_changes_no_result(fidelity: StandIn, rehearse: Rehearse):
    fidelity.close_error = BrowserError("Stuck")

    run = rehearse()

    assert run.labels("passed") == GATE_ORDER
    assert run.exit_code == 0
    assert "Closing the browser failed: BrowserError: Stuck" in run.output


def test_an_error_inside_pytest_prints_no_traceback(
    fidelity: StandIn, rehearse: Rehearse, monkeypatch: pytest.MonkeyPatch
):
    def fail(*_args: object) -> None:
        raise ValueError(fidelity.planted_text())

    monkeypatch.setattr(Report, "_record_end", fail)

    run = rehearse()

    assert run.labels("failed") == GATE_ORDER
    assert run.exit_code == 1


# Without the runner


class Outcomes:
    """Notes how each phase of each check ended."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, str]] = []

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.when != "teardown":
            self.seen.append((report.when, report.outcome))


def test_the_checks_do_not_start_without_the_runner(monkeypatch: pytest.MonkeyPatch):
    clients: list[object] = []

    def make(client: FidelityAsyncClient, **_options: object) -> None:
        clients.append(client)

    monkeypatch.setattr(FidelityAsyncClient, "__init__", make)
    outcomes = Outcomes()

    pytest.main(
        ["-p", "no:terminal", "-p", "no:cacheprovider", str(SUITE / "check_gate.py")],
        plugins=[outcomes],
    )

    assert outcomes.seen == [("setup", "failed")] * len(GATE_ORDER)
    assert clients == []


def test_the_terminal_is_read_while_the_event_loop_goes_on(monkeypatch: pytest.MonkeyPatch):
    loop_went_on = threading.Event()

    def typed(prompt: str) -> str:
        assert loop_went_on.wait(timeout=10)
        return f"{prompt}{CODE}"

    async def ask() -> str:
        answer = asyncio.ensure_future(runner.ask_on_terminal("code: "))
        await asyncio.sleep(0)
        loop_went_on.set()
        return await answer

    monkeypatch.setattr("builtins.input", typed)

    assert asyncio.run(ask()) == f"code: {CODE}"


def test_a_closed_terminal_gives_no_code(monkeypatch: pytest.MonkeyPatch):
    def closed(_prompt: str) -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", closed)

    with pytest.raises(EOFError):
        asyncio.run(runner.ask_on_terminal("code: "))


def test_the_command_starts_in_a_process_of_its_own():
    environment = {name: value for name, value in os.environ.items() if name != "PYTEST_ADDOPTS"}
    command = subprocess.run(
        [sys.executable, "-m", "tests.live_proof", "203", "146"],
        cwd=REPOSITORY,
        env=environment,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )

    # Without credentials nothing starts a browser.
    assert command.returncode == 1
    assert command.stderr == ""
    assert command.stdout.splitlines()[:2] == [
        "#203 failed: no credentials in the environment",
        "#146 failed: no credentials in the environment",
    ]
