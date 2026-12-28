"""What a caller of pyfidelity can import and use (#151, #183, #219).

The public surface is written out in tests/public_api/, one file per area. A test compares
the files with the code, so no public change goes unseen in a review.
docs/development/api_convention.md says how to change them.
"""

import ast
import dataclasses
import difflib
import functools
import importlib
import importlib.util
import inspect
import re
import sys
import textwrap
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from enum import Enum
from pathlib import Path
from types import ModuleType
from typing import Any, NamedTuple

import pytest

import pyfidelity
import pyfidelity.exceptions
import pyfidelity.models
from pyfidelity import FidelityAPIError, FidelityAsyncClient, Order

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parent.parent
PACKAGE = Path(pyfidelity.__file__).parent
SNAPSHOT = Path(__file__).parent / "public_api"

# Which part of the snapshot, and so which file, holds each exported name and each public
# member of the client. The exceptions and the validators are found by rule.
PARTS: dict[str, set[str]] = {
    "package_exports": {name for name in pyfidelity.__all__ if name.startswith("validate_")},
    "client_session": {
        "FidelityAsyncClient",
        "FidelityAsyncClient.__aenter__",
        "FidelityAsyncClient.__aexit__",
        "FidelityAsyncClient.__init__",
        "FidelityAsyncClient.clear_session",
        "FidelityAsyncClient.close",
        "FidelityAsyncClient.confirm_2fa",
        "FidelityAsyncClient.is_authenticated",
        "FidelityAsyncClient.load_session",
        "FidelityAsyncClient.login",
        "FidelityAsyncClient.request_sms_code",
        "FidelityAsyncClient.save_session",
        "FidelityAsyncClient.session_file_path",
        "FidelityAsyncClient.submit_2fa",
        "FidelityAsyncClient.username",
        "FidelityAsyncClient.validate_session",
    },
    "client_accounts": {
        "FidelityAsyncClient.get_account_numbers",
        "FidelityAsyncClient.get_accounts",
        "FidelityAsyncClient.get_positions",
        "FidelityAsyncClient.get_simple_accounts",
    },
    "client_orders": {
        "FidelityAsyncClient.get_current_price",
        "FidelityAsyncClient.place_order",
    },
    "order": {"Order", "OrderAction", "OrderOutcome", "OrderResult", "OrderType"},
    "account_position": {"Account", "Position", "PositionType"},
    "exceptions": {
        "OrderRejection",
        *(
            name
            for name in pyfidelity.__all__
            if inspect.isclass(value := getattr(pyfidelity, name))
            and issubclass(value, FidelityAPIError)
        ),
    },
}

# The underscored names a caller uses all the same, by calling the class or `async with`.
PUBLIC_DUNDERS = {"__init__", "__aenter__", "__aexit__"}


# --- Rendering the surface ---
#
# Annotations come from the source and defaults from the running object: the text then
# follows a changed constant, and doesn't depend on how a Python version prints a type.


FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


@dataclasses.dataclass(frozen=True)
class AsWritten:
    """An annotation inspect.Signature prints as the source has it."""

    text: str

    def __repr__(self) -> str:
        return self.text


@functools.cache
def syntax_tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def top_level[Node: ast.stmt](value: Any, kind: type[Node]) -> Node:
    """The statement that defines a class or function at the top of its module."""
    path = Path(inspect.getfile(value))
    for node in syntax_tree(path).body:
        if isinstance(node, kind) and getattr(node, "name", None) == value.__name__:
            return node
    raise AssertionError(f"{value.__name__} isn't defined at the top of {path.name}")


def method_nodes(cls: type) -> dict[str, FunctionNode]:
    """A class's methods by name; for a property with a setter, its getter."""
    methods: dict[str, FunctionNode] = {}
    for node in top_level(cls, ast.ClassDef).body:
        if isinstance(node, FunctionNode):
            methods.setdefault(node.name, node)
    return methods


def signature(node: FunctionNode, function: Callable[..., Any]) -> str:
    arguments = node.args
    written = {
        argument.arg: AsWritten(ast.unparse(argument.annotation))
        for argument in (
            *arguments.posonlyargs,
            *arguments.args,
            *arguments.kwonlyargs,
            *filter(None, (arguments.vararg, arguments.kwarg)),
        )
        if argument.annotation
    }
    running = inspect.signature(function)
    parameters = [
        p.replace(annotation=written.get(p.name, p.empty)) for p in running.parameters.values()
    ]
    returns = AsWritten(ast.unparse(node.returns)) if node.returns else running.empty
    return str(running.replace(parameters=parameters, return_annotation=returns))


def attribute_type(cls: type, name: str) -> str:
    """The type a class's body, or its __init__, gives an attribute."""
    node = top_level(cls, ast.ClassDef)
    for statement in node.body:
        match statement:
            case ast.AnnAssign(target=ast.Name(id=target)) if target == name:
                return ast.unparse(statement.annotation)
            case ast.FunctionDef(name="__init__"):
                parameters = [*statement.args.args, *statement.args.kwonlyargs]
                types = {p.arg: p.annotation for p in parameters if p.annotation}
                for inner in ast.walk(statement):
                    match inner:
                        case ast.AnnAssign(target=ast.Attribute(attr=target)) if target == name:
                            return ast.unparse(inner.annotation)
                        case ast.Assign(
                            targets=[ast.Attribute(attr=target)], value=ast.Name(id=source)
                        ) if target == name and source in types:
                            return ast.unparse(types[source])
                        case _:
                            pass
            case _:
                pass
    raise AssertionError(f"{node.name}.{name} has no type the snapshot can show: annotate it")


def own_classes(cls: type, exported: Iterable[object]) -> list[type]:
    """`cls` and the bases that have no lines of their own, so show only through it."""
    package = cls.__module__.partition(".")[0]
    return [
        base
        for base in cls.__mro__
        if base is cls or (base.__module__.partition(".")[0] == package and base not in exported)
    ]


def built_attributes(value: object) -> set[str]:
    return {name for name in vars(value) if not name.startswith("_")}


def public_members(cls: type, exported: Iterable[object]) -> dict[str, type]:
    """The public names in the bodies of a class and of its unexported bases."""
    members: dict[str, type] = {}
    for owner in own_classes(cls, exported):
        written = method_nodes(owner)
        for name in vars(owner):
            # A dataclass generates its __init__; the lines of its fields show that.
            if not name.startswith("_") or (name in PUBLIC_DUNDERS and name in written):
                members.setdefault(name, owner)
    return members


def member_line(cls: type, name: str, owner: type) -> str:
    member: Any = vars(owner)[name]
    wrapper = member.__class__.__name__
    label = f"{cls.__name__}.{name}"
    kind = ""
    settable = ""
    if wrapper in {"classmethod", "staticmethod"}:
        kind = f"{wrapper} "
        member = member.__func__
    elif isinstance(member, property):
        kind = "property "
        settable = " [settable]" if member.fset else ""
        member = member.fget
    if not inspect.isfunction(member):
        return f"{label}: {attribute_type(owner, name)} = {member!r}"
    if inspect.iscoroutinefunction(member):
        kind += "async "
    return f"{kind}{label}{signature(method_nodes(owner)[name], member)}{settable}"


def field_line(cls: type, field: dataclasses.Field[Any]) -> str:
    owner = next(base for base in cls.__mro__ if field.name in inspect.get_annotations(base))
    line = f"{cls.__name__}.{field.name}: {attribute_type(owner, field.name)}"
    if field.default is not dataclasses.MISSING:
        line += f" = {field.default!r}"
    elif field.default_factory is not dataclasses.MISSING:
        line += f" = <a new {field.default_factory()!r}>"
    if field.kw_only:
        line += " [keyword-only]"
    if not field.init:
        line += " [not in the constructor]"
    return line


def class_header(cls: type) -> str:
    node = top_level(cls, ast.ClassDef)
    decorators = "".join(f"@{ast.unparse(decorator)} " for decorator in node.decorator_list)
    bases = ", ".join(ast.unparse(base) for base in node.bases)
    return f"{decorators}class {cls.__name__}" + (f"({bases})" if bases else "")


def enum_lines(cls: type) -> dict[str, str]:
    if not issubclass(cls, Enum):
        return {}
    return {n: f"{cls.__name__}.{n} = {member.value!r}" for n, member in cls.__members__.items()}


def field_lines(cls: type) -> dict[str, str]:
    if not dataclasses.is_dataclass(cls):
        return {}
    return {field.name: field_line(cls, field) for field in dataclasses.fields(cls)}


def typed_attribute_lines(cls: type, exported: Iterable[object]) -> dict[str, str]:
    """What an exception holds beyond what the exported exceptions it extends hold."""
    if not issubclass(cls, BaseException):
        return {}
    inherited = {
        name
        for base in cls.__bases__
        if base in exported
        for name in built_attributes(base("It failed"))
    }
    return {
        name: f"{cls.__name__}.{name}: {attribute_type(cls, name)}"
        for name in sorted(built_attributes(cls("It failed")) - inherited)
    }


def class_lines(cls: type, exported: Iterable[object]) -> list[str]:
    """A class, then its enum members, fields or typed attributes, then its other members."""
    values = enum_lines(cls) | field_lines(cls) | typed_attribute_lines(cls, exported)
    members = public_members(cls, exported)
    return [
        class_header(cls),
        *values.values(),
        *(member_line(cls, n, members[n]) for n in sorted(members.keys() - values.keys())),
    ]


def export_line(module: ModuleType, name: str) -> str:
    value = getattr(module, name)
    line = f"{module.__name__}.{name}"
    if not inspect.isfunction(value):
        return line
    return f"{line}{signature(top_level(value, ast.FunctionDef), value)}"


def render(modules: Sequence[ModuleType], parts: Mapping[str, set[str]]) -> dict[str, list[str]]:
    """Each part's lines. The first part also lists what each module exports."""
    exports = {name: getattr(module, name) for module in modules for name in module.__all__}
    exported = list(exports.values())
    split_classes = {claim.partition(".")[0] for c in parts.values() for claim in c if "." in claim}

    def lines(claim: str) -> list[str]:
        name, _, member = claim.partition(".")
        value = exports[name]
        if member:
            return [member_line(value, member, public_members(value, exported)[member])]
        if name in split_classes:
            return [class_header(value)]
        return class_lines(value, exported) if inspect.isclass(value) else []

    rendered = {
        part: [line for claim in sorted(claims) for line in lines(claim)]
        for part, claims in parts.items()
    }
    first = next(iter(parts))
    rendered[first] = [
        *(export_line(module, name) for module in modules for name in sorted(module.__all__)),
        *rendered[first],
    ]
    return rendered


def mismatch(file: Path, lines: Sequence[str]) -> str:
    """How a snapshot file differs from the code's lines, or "" when it doesn't."""
    recorded = file.read_text(encoding="utf-8").splitlines()
    difference = "\n".join(
        difflib.unified_diff(recorded, lines, str(file), "the code", lineterm="", n=0)
    )
    if not difference:
        return ""
    return (
        f"The public API no longer matches {file}:\n{difference}\n"
        "If you mean this change, edit the file by hand: delete the lines marked -, and copy in "
        "the lines marked +. docs/development/api_convention.md says what else it needs."
    )


# --- The snapshot ---


@pytest.mark.parametrize("part", PARTS)
def test_the_surface_matches_the_snapshot(part: str):
    lines = render([pyfidelity, pyfidelity.models], PARTS)[part]

    difference = mismatch(SNAPSHOT / f"{part}.txt", lines)
    assert not difference, difference


def test_every_snapshot_file_is_a_part():
    assert {file.stem for file in SNAPSHOT.iterdir()} == set(PARTS)


SAMPLE = '''
from dataclasses import dataclass, field
from enum import Enum

__all__ = ["Colour", "Painter", "SpillError", "Wall", "mix"]

COATS = 1


class Colour(Enum):
    RED = "red"
    BLUE = "blue"


@dataclass
class Wall:
    colour: Colour
    coats: int = COATS
    cracks: list[str] = field(default_factory=list)

    def area(self) -> int:
        return 1


class _Worker:
    def rest(self) -> None:
        """Rest."""


class Painter(_Worker):
    async def paint(self, wall: Wall, *, coats: int = COATS) -> bool:
        return True

    @classmethod
    def hire(cls) -> "Painter":
        return cls()

    @property
    def busy(self) -> bool:
        return False


class SpillError(Exception):
    def __init__(self, message: str, *, litres: int | None = None):
        super().__init__(message)
        self.litres = litres


def mix(first: Colour, second: Colour = Colour.RED) -> Colour:
    return first
'''

SAMPLE_PARTS = {
    "exports": {"mix"},
    "painter": {"Painter", "Painter.busy", "Painter.hire", "Painter.paint", "Painter.rest"},
    "rest": {"Colour", "SpillError", "Wall"},
}


@pytest.fixture
def load_sample(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[str], ModuleType]:
    versions = iter(range(100))

    def load(source: str) -> ModuleType:
        name = f"sample{next(versions)}"
        file = tmp_path / f"{name}.py"
        file.write_text(source, encoding="utf-8")
        spec = importlib.util.spec_from_file_location(name, file)
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
        # Lines name the module, which must read alike for each version of it.
        module.__name__ = "sample"
        return module

    return load


def sample_lines(module: ModuleType, parts: Mapping[str, set[str]] = SAMPLE_PARTS) -> list[str]:
    return [line for lines in render([module], parts).values() for line in lines]


def test_the_lines_of_a_sample(load_sample: Callable[[str], ModuleType]):
    assert render([load_sample(SAMPLE)], SAMPLE_PARTS) == {
        "exports": [
            "sample.Colour",
            "sample.Painter",
            "sample.SpillError",
            "sample.Wall",
            "sample.mix(first: Colour, second: Colour = <Colour.RED: 'red'>) -> Colour",
        ],
        "painter": [
            "class Painter(_Worker)",
            "property Painter.busy(self) -> bool",
            "classmethod Painter.hire(cls) -> 'Painter'",
            "async Painter.paint(self, wall: Wall, *, coats: int = 1) -> bool",
            "Painter.rest(self) -> None",
        ],
        "rest": [
            "class Colour(Enum)",
            "Colour.RED = 'red'",
            "Colour.BLUE = 'blue'",
            "class SpillError(Exception)",
            "SpillError.litres: int | None",
            "SpillError.__init__(self, message: str, *, litres: int | None = None)",
            "@dataclass class Wall",
            "Wall.colour: Colour",
            "Wall.coats: int = 1",
            "Wall.cracks: list[str] = <a new []>",
            "Wall.area(self) -> int",
        ],
    }


class Change(NamedTuple):
    """An edit of the sample, and the lines it takes from the snapshot and adds to it.

    Run backwards, an addition is a removal.
    """

    old: str
    new: str
    lost: list[str]
    gained: list[str]


CHANGES: dict[str, Change] = {
    "name added": Change(
        '"Wall", "mix"]',
        '"Wall", "COATS", "mix"]',
        [],
        ["sample.COATS"],
    ),
    "method added": Change(
        "    def area(self)",
        "    def paint(self) -> None: ...\n    def area(self)",
        [],
        ["Wall.paint(self) -> None"],
    ),
    "field added": Change(
        "    coats: int = COATS\n",
        "    coats: int = COATS\n    dry: bool = True\n",
        [],
        ["Wall.dry: bool = True"],
    ),
    "enum member added": Change(
        '    BLUE = "blue"\n',
        '    BLUE = "blue"\n    GREEN = "green"\n',
        [],
        ["Colour.GREEN = 'green'"],
    ),
    "typed attribute added": Change(
        "        self.litres = litres\n",
        "        self.litres = litres\n        self.wet: bool = True\n",
        [],
        ["SpillError.wet: bool"],
    ),
    "field's annotation": Change(
        "    coats: int = COATS\n",
        "    coats: int | None = COATS\n",
        ["Wall.coats: int = 1"],
        ["Wall.coats: int | None = 1"],
    ),
    "parameter's annotation": Change(
        "wall: Wall, *",
        "wall: Wall | None, *",
        ["async Painter.paint(self, wall: Wall, *, coats: int = 1) -> bool"],
        ["async Painter.paint(self, wall: Wall | None, *, coats: int = 1) -> bool"],
    ),
    "return annotation": Change(
        "def rest(self) -> None",
        "def rest(self) -> bool",
        ["Painter.rest(self) -> None"],
        ["Painter.rest(self) -> bool"],
    ),
    "field's default": Change(
        "    coats: int = COATS\n",
        "    coats: int = 2\n",
        ["Wall.coats: int = 1"],
        ["Wall.coats: int = 2"],
    ),
    "field's factory gone": Change(
        " = field(default_factory=list)",
        " = field(kw_only=True)",
        ["Wall.cracks: list[str] = <a new []>"],
        ["Wall.cracks: list[str] [keyword-only]"],
    ),
    "constant behind a default": Change(
        "COATS = 1\n",
        "COATS = 3\n",
        [
            "async Painter.paint(self, wall: Wall, *, coats: int = 1) -> bool",
            "Wall.coats: int = 1",
        ],
        [
            "async Painter.paint(self, wall: Wall, *, coats: int = 3) -> bool",
            "Wall.coats: int = 3",
        ],
    ),
    "keyword-only option": Change(
        "wall: Wall, *, coats",
        "wall: Wall, coats",
        ["async Painter.paint(self, wall: Wall, *, coats: int = 1) -> bool"],
        ["async Painter.paint(self, wall: Wall, coats: int = 1) -> bool"],
    ),
    "keyword-only field": Change(
        "    coats: int = COATS\n",
        "    coats: int = field(default=COATS, kw_only=True)\n",
        ["Wall.coats: int = 1"],
        ["Wall.coats: int = 1 [keyword-only]"],
    ),
    "field left out of the constructor": Change(
        "    coats: int = COATS\n",
        "    coats: int = field(default=COATS, init=False)\n",
        ["Wall.coats: int = 1"],
        ["Wall.coats: int = 1 [not in the constructor]"],
    ),
    "enum value": Change(
        'BLUE = "blue"',
        'BLUE = "navy"',
        ["Colour.BLUE = 'blue'"],
        ["Colour.BLUE = 'navy'"],
    ),
    "base": Change(
        "class SpillError(Exception)",
        "class SpillError(ValueError)",
        ["class SpillError(Exception)"],
        ["class SpillError(ValueError)"],
    ),
    "async dropped": Change(
        "async def paint",
        "def paint",
        ["async Painter.paint(self, wall: Wall, *, coats: int = 1) -> bool"],
        ["Painter.paint(self, wall: Wall, *, coats: int = 1) -> bool"],
    ),
    "property made settable": Change(
        "        return False\n",
        "        return False\n\n    @busy.setter\n    def busy(self, value: bool) -> None: ...\n",
        ["property Painter.busy(self) -> bool"],
        ["property Painter.busy(self) -> bool [settable]"],
    ),
    "validator": Change(
        "second: Colour = Colour.RED",
        "second: Colour",
        ["sample.mix(first: Colour, second: Colour = <Colour.RED: 'red'>) -> Colour"],
        ["sample.mix(first: Colour, second: Colour) -> Colour"],
    ),
    "a method's body, which no caller sees": Change("return True", "return bool(wall)", [], []),
}


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_the_snapshot_reports_each_change(
    change: Change, load_sample: Callable[[str], ModuleType], tmp_path: Path
):
    assert SAMPLE.count(change.old) == 1
    before = sample_lines(load_sample(SAMPLE))
    after = sample_lines(load_sample(SAMPLE.replace(change.old, change.new)))

    def reported(recorded: list[str], lines: list[str]) -> tuple[list[str], list[str]]:
        file = tmp_path / "sample.txt"
        file.write_text("\n".join(recorded) + "\n", encoding="utf-8")
        report = mismatch(file, lines).splitlines()[3:]  # after the text and the file names
        return (
            [line[1:] for line in report if line.startswith("-")],
            [line[1:] for line in report if line.startswith("+")],
        )

    assert reported(before, after) == (change.lost, change.gained)
    assert reported(after, before) == (change.gained, change.lost)


def test_a_mismatch_names_the_file_shows_the_lines_and_changes_nothing(tmp_path: Path):
    file = tmp_path / "order.txt"
    file.write_text("Order.dry: bool = True\n", encoding="utf-8")

    report = mismatch(file, ["Order.dry: bool = False"])

    assert str(file) in report
    assert "\n-Order.dry: bool = True\n+Order.dry: bool = False\n" in report
    assert "edit the file by hand" in report
    assert file.read_text(encoding="utf-8") == "Order.dry: bool = True\n"
    assert mismatch(file, ["Order.dry: bool = True"]) == ""


def test_an_attribute_without_a_type_fails(load_sample: Callable[[str], ModuleType]):
    untyped = SAMPLE.replace("self.litres = litres", "self.litres = litres or 0")

    with pytest.raises(AssertionError, match=r"SpillError\.litres has no type"):
        sample_lines(load_sample(untyped))


def client_names(client: FidelityAsyncClient, exported: Iterable[object]) -> set[str]:
    cls = type(client)
    names = public_members(cls, exported).keys() | built_attributes(client)
    return {f"FidelityAsyncClient.{name}" for name in names}


def claim_problems(public: Iterable[str], parts: Mapping[str, set[str]]) -> list[str]:
    """Each public name that isn't in exactly one part, and each claim on no public name."""
    names = set(public)
    problems = [f"{claim} isn't public" for part in parts.values() for claim in part - names]
    for name in sorted(names):
        holders = [part for part, claims in parts.items() if name in claims]
        if len(holders) != 1:
            problems.append(f"{name} is in {holders or 'no part'}")
    return problems


def test_every_public_name_is_in_exactly_one_part():
    exports = {*pyfidelity.__all__, *pyfidelity.models.__all__}
    exported = [getattr(pyfidelity, name) for name in exports]

    public = exports | client_names(FidelityAsyncClient(), exported)
    assert claim_problems(public, PARTS) == []


def test_a_name_outside_the_parts_is_reported():
    parts = {"order": {"Order", "OrderType"}, "exceptions": {"OrderType"}}

    assert claim_problems(["Order", "OrderType", "Quote"], parts) == [
        "OrderType is in ['order', 'exceptions']",
        "Quote is in no part",
    ]
    assert claim_problems(["OrderType"], {"order": {"Order", "OrderType"}}) == [
        "Order isn't public"
    ]


def test_a_new_member_of_the_client_counts_as_public(monkeypatch: pytest.MonkeyPatch):
    client = FidelityAsyncClient()
    known = client_names(client, [])

    monkeypatch.setattr(FidelityAsyncClient, "logout", FidelityAsyncClient.close, raising=False)
    vars(client)["browser"] = client._browser

    assert client_names(client, []) - known == {
        "FidelityAsyncClient.logout",
        "FidelityAsyncClient.browser",
    }


# --- What is gone ---


@pytest.mark.parametrize(
    ("module", "name"),
    [
        ("pyfidelity", "SessionData"),
        ("pyfidelity", "get_logger"),
        ("pyfidelity", "validate_date_string"),
        ("pyfidelity", "validate_email"),
        ("pyfidelity", "validate_order_action"),
        ("pyfidelity", "validate_order_type"),
        ("pyfidelity", "validate_percentage"),
        ("pyfidelity", "validate_phone_number"),
        ("pyfidelity", "validate_positive_number"),
        ("pyfidelity", "validate_range"),
        ("pyfidelity._utils.validators", "validate_order_action"),
        ("pyfidelity._utils.validators", "validate_order_type"),
        ("pyfidelity.models", "SessionData"),
        ("pyfidelity.exceptions", "mask_account"),
        ("pyfidelity.exceptions", "url_without_query"),
    ],
)
def test_a_removed_name_cannot_be_imported(module: str, name: str):
    with pytest.raises(ImportError, match=f"cannot import name '{name}'"):
        exec(f"from {module} import {name}", {})  # noqa: S102 -- the statement a caller writes


def test_every_public_name_defined_in_exceptions_is_exported():
    tree = ast.parse((PACKAGE / "exceptions.py").read_text(encoding="utf-8"))
    defined: set[str] = set()
    for node in tree.body:
        match node:
            case ast.ClassDef(name=name) | ast.FunctionDef(name=name):
                defined.add(name)
            case ast.Assign(targets=[ast.Name(id=name)]) | ast.AnnAssign(target=ast.Name(id=name)):
                defined.add(name)
            case _:
                pass

    public = {name for name in defined if not name.startswith("_")}
    assert "FidelityAPIError" in public
    assert public <= set(pyfidelity.__all__)
    assert sorted(pyfidelity.exceptions.__all__) == sorted(public)


@pytest.mark.parametrize("name", ["browser", "auth", "accounts", "trading"])
def test_a_client_has_no_public_module(name: str):
    assert not hasattr(FidelityAsyncClient(), name)


# --- The client's arguments ---


@pytest.mark.parametrize(
    ("given", "path"),
    [
        ("session.json", Path("session.json")),
        (Path("session.json"), Path("session.json")),
        ("", None),
        (None, None),
    ],
)
def test_the_session_file_path_is_a_path_or_none(given: str | Path | None, path: Path | None):
    assert FidelityAsyncClient(session_file_path=given).session_file_path == path


def test_the_session_file_path_cannot_be_swapped():
    client = FidelityAsyncClient(session_file_path="session.json")

    with pytest.raises(AttributeError):
        client.session_file_path = Path("other.json")  # pyright: ignore[reportAttributeAccessIssue]

    assert client.session_file_path == Path("session.json")


def calls_with_an_option() -> Iterator[tuple[str, Callable[..., object]]]:
    """The constructor and each public method of a client that has a default."""
    client = FidelityAsyncClient()
    calls: dict[str, Callable[..., object]] = {"FidelityAsyncClient": FidelityAsyncClient}
    calls |= {
        name: getattr(client, name)
        for name, member in vars(FidelityAsyncClient).items()
        if not name.startswith("_") and not isinstance(member, property)
    }
    for name, call in calls.items():
        parameters = inspect.signature(call).parameters.values()
        if any(p.default is not p.empty for p in parameters):
            yield name, call


CALLS_WITH_AN_OPTION = dict(calls_with_an_option())


def test_the_calls_with_an_option_are_found():
    assert CALLS_WITH_AN_OPTION.keys() >= {
        "FidelityAsyncClient",
        "login",
        "confirm_2fa",
        "submit_2fa",
    }


@pytest.mark.parametrize("call", CALLS_WITH_AN_OPTION.values(), ids=CALLS_WITH_AN_OPTION)
def test_an_option_cannot_be_passed_by_position(call: Callable[..., object]):
    required = [p for p in inspect.signature(call).parameters.values() if p.default is p.empty]

    with pytest.raises(TypeError, match="positional argument"):
        call(*("x" for _ in required), True)


def test_open_is_gone():
    """It only built the client, so the constructor is the one way to create it (#146)."""
    assert not hasattr(FidelityAsyncClient, "open")
    assert "FidelityAsyncClient.open(" not in (SNAPSHOT / "client_session.txt").read_text("utf-8")


# --- The docs ---


def test_the_reference_page_lists_each_exported_name_once():
    page = (ROOT / "docs" / "reference.md").read_text(encoding="utf-8")

    documented = re.findall(r"^\.\. auto\w+:: (\S+)$", page, re.MULTILINE)
    assert sorted(documented) == sorted(f"pyfidelity.{name}" for name in pyfidelity.__all__)


PUBLIC_MODULES = {"pyfidelity", "pyfidelity.models", "pyfidelity.exceptions"}
PYTHON_BLOCK = re.compile(r"^[ ]*```python\n(.*?)^[ ]*```", re.DOTALL | re.MULTILINE)


def private_imports(page: str) -> list[str]:
    """What a page's Python examples import from pyfidelity that isn't public."""
    imported: list[str] = []
    for block in PYTHON_BLOCK.findall(page):
        for node in ast.walk(ast.parse(textwrap.dedent(block))):
            match node:
                case ast.Import(names=names):
                    imported += [name.name for name in names]
                case ast.ImportFrom(module=str(module), names=names):
                    imported += [f"{module}.{n.name}" for n in names if n.name.startswith("_")]
                    imported.append(module)
                case _:
                    pass
    return [
        name
        for name in imported
        if name.partition(".")[0] == "pyfidelity" and name not in PUBLIC_MODULES
    ]


@pytest.mark.parametrize(
    "page", [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))], ids=lambda page: page.name
)
def test_the_docs_import_only_public_modules(page: Path):
    assert private_imports(page.read_text(encoding="utf-8")) == []


def test_an_example_that_imports_a_private_module_is_reported():
    page = (
        "```python\nfrom pyfidelity import Order, _redaction\nimport pyfidelity.exceptions\n```\n"
        "1. Then:\n\n   ```python\n   from pyfidelity._utils.logging import get_logger\n   ```\n"
    )

    assert private_imports(page) == ["pyfidelity._redaction", "pyfidelity._utils.logging"]


TYPED_ORDER_FIELDS = {"quantity", "action", "order_type", "limit_price"}
REQUIRED_ORDER_FIELDS = {
    field.name for field in dataclasses.fields(Order) if field.default is dataclasses.MISSING
}


def is_literal(node: ast.expr) -> bool:
    """Say whether an argument is a plain value other than None, such as 10, -1 or "buy"."""
    if isinstance(node, ast.JoinedStr):
        return True
    try:
        return ast.literal_eval(node) is not None
    except ValueError:
        return False


def order_example_problems(block: str) -> list[str] | None:
    """What is wrong with the orders a Python example builds; None if it builds none."""
    if not re.search(r"\bOrder\(", block):
        return None
    try:
        tree = ast.parse(textwrap.dedent(block))
    except SyntaxError as error:
        return [f"it doesn't parse: {error.msg}"]
    problems: list[str] = []
    for node in ast.walk(tree):
        match node:
            case ast.Call(func=ast.Name(id="Order") | ast.Attribute(attr="Order"), keywords=given):
                missing = REQUIRED_ORDER_FIELDS - {keyword.arg for keyword in given}
                problems += [f"{name} is missing" for name in sorted(missing)]
                problems += [
                    f"{keyword.arg}={ast.unparse(keyword.value)}"
                    for keyword in given
                    if keyword.arg in TYPED_ORDER_FIELDS and is_literal(keyword.value)
                ]
            case _:
                pass
    return problems


def test_the_docs_build_orders_with_the_types_order_takes():
    pages = [
        ROOT / "README.md",
        *sorted((ROOT / "docs").glob("*.md")),
        *sorted((ROOT / "docs" / "development").glob("*.md")),
    ]
    found = [
        (page.name, problems)
        for page in pages
        for block in PYTHON_BLOCK.findall(page.read_text(encoding="utf-8"))
        if (problems := order_example_problems(block)) is not None
    ]

    assert found
    assert [(page, problems) for page, problems in found if problems] == []


GOOD_ORDER = """await client.place_order(
    Order(
        account_number="Z12345678",
        symbol="AAPL",
        quantity=Decimal(10),
        action=OrderAction.BUY,
        order_type=OrderType.MARKET,
        limit_price=None,
    )
)
"""


@pytest.mark.parametrize(
    ("block", "problems"),
    [
        (GOOD_ORDER, []),
        ("client.get_accounts()\n", None),
        (GOOD_ORDER.replace("Decimal(10)", "10"), ["quantity=10"]),
        (GOOD_ORDER.replace("Decimal(10)", "-1.5"), ["quantity=-1.5"]),
        (GOOD_ORDER.replace("OrderAction.BUY", '"buy"'), ["action='buy'"]),
        (GOOD_ORDER.replace("OrderType.MARKET", 'f"{kind}"'), ["order_type=f'{kind}'"]),
        (GOOD_ORDER.replace("limit_price=None", "limit_price=150.0"), ["limit_price=150.0"]),
        (
            GOOD_ORDER.replace("        order_type=OrderType.MARKET,\n", ""),
            ["order_type is missing"],
        ),
        (
            GOOD_ORDER.replace("Order(", "pyfidelity.Order(").replace("Decimal(10)", "10"),
            ["quantity=10"],
        ),
        ("Order(symbol=\n", ["it doesn't parse: '(' was never closed"]),
    ],
)
def test_an_order_example_with_a_wrong_type_is_reported(block: str, problems: list[str] | None):
    assert order_example_problems(block) == problems


# --- The private modules ---


# The modules, not the packages that held them: a checkout that ran the old code keeps
# core/__pycache__, which still makes pyfidelity.core importable as an empty namespace.
@pytest.mark.parametrize(
    "module",
    [
        "pyfidelity.core._page_fetch",
        "pyfidelity.core.accounts",
        "pyfidelity.core.auth",
        "pyfidelity.core.browser",
        "pyfidelity.core.trading",
        "pyfidelity.models.session",
        "pyfidelity.utils._json_values",
        "pyfidelity.utils.exception_handlers",
        "pyfidelity.utils.logging",
        "pyfidelity.utils.validators",
    ],
)
def test_a_module_that_became_private_is_gone_from_its_old_path(module: str):
    with pytest.raises(ImportError) as error:
        importlib.import_module(module)

    # Its own absence, not a failed import inside a module that is still there.
    assert error.value.name in {module, module.rpartition(".")[0]}


@pytest.mark.parametrize("package", ["_core", "_utils"])
def test_a_private_package_imports_nothing(package: str):
    source = (PACKAGE / package / "__init__.py").read_text(encoding="utf-8")

    imports = [n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Import | ast.ImportFrom)]
    assert imports == []
