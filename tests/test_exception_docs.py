"""The error guide's table, checked against the exported exceptions and the raise sites.

docs/exceptions.md tells callers which class to catch in one table. The checks here
compare it with the classes pyfidelity exports and the ones its source raises, so a class
can't gain or lose a raise site, a typed attribute or its row alone.
"""

import ast
import inspect
import re
from collections.abc import Collection, Iterable, Iterator, Mapping
from pathlib import Path

import pytest

import pyfidelity
import pyfidelity.exceptions
from pyfidelity.exceptions import (
    AccountPageChangedError,
    FidelityAPIError,
    OrderRejectedError,
    SessionExpiredError,
    SymbolNotFoundError,
    TicketMismatchError,
)

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parent.parent
PACKAGE = Path(pyfidelity.__file__).parent
ERROR_GUIDE = ROOT / "docs" / "exceptions.md"

# Exported classes nothing raises yet, each with the issue that will raise it. The change
# that raises one removes its entry and adds its row to the table.
WAITING_FOR_A_RAISE_SITE: dict[str, str] = {
    "LoginPageChangedError": "#205",
    "TwoFactorCodeRejectedError": "#204",
    "SymbolNotFoundError": "#220",
    "OrderMayBePlacedError": "#140",
}

type ErrorClasses = Mapping[str, type[FidelityAPIError]]


def error_classes(namespace: Mapping[str, object]) -> dict[str, type[FidelityAPIError]]:
    return {
        name: value
        for name, value in namespace.items()
        if inspect.isclass(value) and issubclass(value, FidelityAPIError)
    }


EXPORTED = error_classes({name: getattr(pyfidelity, name) for name in pyfidelity.__all__})

# Calls that take a class without raising it.
CALLS_THAT_ONLY_NAME_A_CLASS = {"isinstance", "issubclass", "cast", "suppress"}


def _name(node: ast.expr | None) -> str | None:
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name
        case _:
            return None


def raised_classes(source: str, classes: ErrorClasses) -> set[str]:
    """The classes `source` raises: it builds one, or a subclass, or hands it to a helper."""
    named: set[str | None] = set()
    for node in ast.walk(ast.parse(source)):
        match node:
            case ast.Call() if _name(node.func) not in CALLS_THAT_ONLY_NAME_A_CLASS:
                values = [node.func, *node.args, *(keyword.value for keyword in node.keywords)]
                named.update(_name(value) for value in values)
            case ast.Raise():
                named.add(_name(node.exc))
            case _:
                pass
    built = [cls for name, cls in classes.items() if name in named]
    return {name for name, cls in classes.items() if any(issubclass(b, cls) for b in built)}


TABLE_HEADER = "| What happened | Class to catch | What to do | Typed attributes |"


def table_rows(page: str) -> dict[str, set[str]]:
    """The typed attributes each row of the page's table names, by the row's class."""
    lines = page.splitlines()
    rows: dict[str, set[str]] = {}
    for line in lines[lines.index(TABLE_HEADER) + 2 :]:
        if not line.startswith("|"):
            break
        _happened, class_cell, _action, attributes = line.strip("|").split("|")
        if not class_cell.strip():  # a block's label
            continue
        (name,) = re.findall(r"`(\w+)`", class_cell)
        assert name not in rows, f"{name} has two rows"
        rows[name] = set(re.findall(r"`(\w+)`", attributes))
    return rows


def typed_attributes(error_class: type[FidelityAPIError]) -> set[str]:
    """The attributes the class has beyond those of every pyfidelity exception."""
    return vars(error_class("It failed")).keys() - vars(FidelityAPIError("It failed")).keys()


def drift(
    exported: ErrorClasses,
    raised: Collection[str],
    rows: Mapping[str, set[str]],
    waiting: Collection[str],
) -> list[str]:
    """Each way the table, the exports, the raise sites and the waiting list disagree."""
    problems: list[str] = []
    for name in exported:
        if name in waiting:
            if name in raised:
                problems.append(f"{name} is raised: give it a row and end its wait")
            elif name in rows:
                problems.append(f"{name} has a row, but waits for a raise site")
        elif name in raised:
            if name not in rows:
                problems.append(f"{name} is raised, but has no row")
        elif name in rows:
            problems.append(f"{name} has a row, but nothing raises it")
        else:
            problems.append(f"{name} is exported, but nothing raises it and it isn't waiting")
    problems += [f"{name} waits, but isn't exported" for name in waiting if name not in exported]
    for name, attributes in rows.items():
        if name not in exported:
            problems.append(f"{name} has a row, but isn't an exported exception")
            continue
        error = exported[name]("It failed")
        problems += [f"{name} has no attribute {a}" for a in attributes if not hasattr(error, a)]
        missing = typed_attributes(exported[name]) - attributes
        problems += [f"{name}'s row doesn't name {attribute}" for attribute in missing]
    return problems


def test_the_error_guide_matches_the_code():
    raised = {
        name
        for module in PACKAGE.rglob("*.py")
        for name in raised_classes(module.read_text(encoding="utf-8"), EXPORTED)
    }
    rows = table_rows(ERROR_GUIDE.read_text(encoding="utf-8"))

    assert drift(EXPORTED, raised, rows, WAITING_FOR_A_RAISE_SITE) == []


SAMPLE_CLASSES: ErrorClasses = {
    "OrderRejectedError": OrderRejectedError,
    "TicketMismatchError": TicketMismatchError,
    "SymbolNotFoundError": SymbolNotFoundError,
}
SAMPLE_RAISED = {"OrderRejectedError", "TicketMismatchError"}
SAMPLE_ROWS = {
    "OrderRejectedError": {"reason", "fidelity_message"},
    "TicketMismatchError": set[str](),
}
SAMPLE_WAITING = {"SymbolNotFoundError"}


@pytest.mark.parametrize(
    ("raised", "rows", "waiting", "problem"),
    [
        pytest.param(
            SAMPLE_RAISED,
            {"TicketMismatchError": set[str]()},
            SAMPLE_WAITING,
            "OrderRejectedError is raised, but has no row",
            id="removed-row",
        ),
        pytest.param(
            SAMPLE_RAISED,
            SAMPLE_ROWS | {"NetworkError": set[str]()},
            SAMPLE_WAITING,
            "NetworkError has a row, but isn't an exported exception",
            id="unknown-class",
        ),
        pytest.param(
            SAMPLE_RAISED,
            SAMPLE_ROWS | {"TicketMismatchError": {"ticket"}},
            SAMPLE_WAITING,
            "TicketMismatchError has no attribute ticket",
            id="unknown-attribute",
        ),
        pytest.param(
            SAMPLE_RAISED,
            SAMPLE_ROWS | {"OrderRejectedError": {"reason"}},
            SAMPLE_WAITING,
            "OrderRejectedError's row doesn't name fidelity_message",
            id="missing-attribute",
        ),
        pytest.param(
            {"OrderRejectedError"},
            SAMPLE_ROWS,
            SAMPLE_WAITING,
            "TicketMismatchError has a row, but nothing raises it",
            id="row-without-a-raise-site",
        ),
        pytest.param(
            SAMPLE_RAISED,
            SAMPLE_ROWS,
            set[str](),
            "SymbolNotFoundError is exported, but nothing raises it and it isn't waiting",
            id="unraised-and-not-waiting",
        ),
        pytest.param(
            SAMPLE_RAISED | {"SymbolNotFoundError"},
            SAMPLE_ROWS,
            SAMPLE_WAITING,
            "SymbolNotFoundError is raised: give it a row and end its wait",
            id="waiting-but-raised",
        ),
        pytest.param(
            SAMPLE_RAISED,
            SAMPLE_ROWS | {"SymbolNotFoundError": {"symbol"}},
            SAMPLE_WAITING,
            "SymbolNotFoundError has a row, but waits for a raise site",
            id="waiting-with-a-row",
        ),
    ],
)
def test_the_comparison_reports_each_drift(
    raised: set[str], rows: dict[str, set[str]], waiting: set[str], problem: str
):
    assert drift(SAMPLE_CLASSES, SAMPLE_RAISED, SAMPLE_ROWS, SAMPLE_WAITING) == []

    assert drift(SAMPLE_CLASSES, raised, rows, waiting) == [problem]


def test_an_empty_waiting_list_is_valid_once_every_class_is_raised():
    rows = SAMPLE_ROWS | {"SymbolNotFoundError": {"symbol"}}

    assert drift(SAMPLE_CLASSES, set(SAMPLE_CLASSES), rows, ()) == []


@pytest.mark.parametrize(
    ("statement", "raised"),
    [
        ("raise SessionExpiredError('It ended')", {"SessionExpiredError", "AuthenticationError"}),
        ("raise SessionExpiredError", {"SessionExpiredError", "AuthenticationError"}),
        ("return exceptions.AccountError('Unreadable')", {"AccountError"}),
        ("check(response, error_class=AccountError)", {"AccountError"}),
        ("check(response, AccountError)", {"AccountError"}),
        (
            "raise AccountPageChangedError('No list')",
            {"AccountPageChangedError", "AccountError", "PageChangedError"},
        ),
    ],
)
def test_the_scan_counts_a_class_that_is_built_or_handed_on(statement: str, raised: set[str]):
    source = f"def read(response):\n    {statement}\n"

    assert raised_classes(source, EXPORTED) == raised | {"FidelityAPIError"}


@pytest.mark.parametrize(
    "source",
    [
        "from pyfidelity.exceptions import AccountError",
        "def read() -> AccountError | None:\n    error: AccountError | None = None\n    return error",
        "try:\n    read()\nexcept AccountError as e:\n    log(e)\n    raise",
        "found = isinstance(error, AccountError)",
        "with suppress(AccountError):\n    read()",
        'def read():\n    """Raise AccountError(...) when it fails."""',
    ],
    ids=["import", "annotation", "except", "isinstance", "suppress", "docstring"],
)
def test_the_scan_ignores_a_class_that_is_only_named(source: str):
    assert raised_classes(source, EXPORTED) == set()


def test_every_exception_is_exported():
    defined = {
        name
        for name, cls in error_classes(vars(pyfidelity.exceptions)).items()
        if cls.__module__ == pyfidelity.exceptions.__name__
    }

    assert {SessionExpiredError.__name__, AccountPageChangedError.__name__} <= defined
    assert defined | {"OrderRejection"} <= set(pyfidelity.__all__)


CODE_BLOCK = re.compile(r"^[ ]*```.*?^[ ]*```", re.DOTALL | re.MULTILINE)
CONTEXT_READ = re.compile(r"\.context\b")


def code_blocks(page: str) -> list[str]:
    return CODE_BLOCK.findall(page)


def docstrings(source: str) -> Iterator[str]:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            yield ast.get_docstring(node) or ""


def reads_context(texts: Iterable[str]) -> bool:
    return any(CONTEXT_READ.search(text) for text in texts)


@pytest.mark.parametrize(
    "page", [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))], ids=lambda page: page.name
)
def test_no_recipe_reads_an_exceptions_context(page: Path):
    assert not reads_context(code_blocks(page.read_text(encoding="utf-8")))


@pytest.mark.parametrize(
    "module", sorted(PACKAGE.rglob("*.py")), ids=lambda path: str(path.relative_to(PACKAGE))
)
def test_no_docstring_reads_an_exceptions_context(module: Path):
    assert not reads_context(docstrings(module.read_text(encoding="utf-8")))


def test_a_recipe_that_reads_context_is_reported():
    recipe = 'except AccountError as e:\n    if e.context.get("field"):\n        raise\n'

    assert reads_context(code_blocks(f"# Page\n\n1. Do:\n\n   ```python\n{recipe}   ```\n"))
    assert reads_context(docstrings(f'def read():\n    """Read.\n\n    {recipe}"""\n'))
    assert not reads_context(code_blocks("The exception's `e.context` is for logs.\n"))
