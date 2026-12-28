"""Find the repository files the tests name, for `test_changes.py`.

That test checks that a change to any of these files runs the Python jobs, so a test that comes
to read a file ``ci/changes.py`` skips fails there.
"""

import ast
from pathlib import Path


def files_the_tests_name(root: Path) -> list[str]:
    """Return the repository files the tests under ``root / "tests"`` name, relative to ``root``.

    A test names a file by a path that starts at ``Path(__file__)`` or at a module-level name
    bound to such a path, goes up by ``.parent`` or ``.parents[N]``, with or without
    ``.resolve()``, and then down by string literals, each after a ``/``.

    These escape the scan: a name imported from another module or bound inside a function, a
    part held in a variable, a folder searched with ``glob()``, and a file that a script under
    test reads.

    Args:
        root: The repository's root.

    Returns:
        The files that exist, sorted, without folders and without a test's own path.
    """
    root = root.resolve()
    files: set[str] = set()
    for test in (root / "tests").rglob("*.py"):
        tree = ast.parse(test.read_text(encoding="utf-8"))
        names = _module_level_paths(tree, test)
        for node in ast.walk(tree):
            path = _path(node, test, names)
            if path is None or path == test:
                continue
            if path.is_relative_to(root) and path.is_file():
                files.add(path.relative_to(root).as_posix())
    return sorted(files)


def _module_level_paths(tree: ast.Module, test: Path) -> dict[str, Path]:
    """Return the paths ``test``'s module-level names are bound to, by name."""
    names: dict[str, Path] = {}
    for statement in tree.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
            ):
                if (path := _path(value, test, names)) is not None:
                    names[name] = path
            case _:
                pass
    return names


def _path(node: ast.AST, test: Path, names: dict[str, Path]) -> Path | None:
    """Return the path ``node`` builds from ``test``'s ``__file__``, or None if it builds none."""
    path: Path | None = None
    match node:
        case ast.Name(id=name):
            path = names.get(name)
        case ast.Call(func=ast.Name(id="Path"), args=[ast.Name(id="__file__")]):
            path = test
        case ast.Call(func=ast.Attribute(value=inner, attr="resolve"), args=[]):
            path = _path(inner, test, names)
        case ast.Attribute(value=inner, attr="parent") if base := _path(inner, test, names):
            path = base.parent
        case ast.Subscript(
            value=ast.Attribute(value=inner, attr="parents"), slice=ast.Constant(value=int(depth))
        ) if base := _path(inner, test, names):
            path = base.parents[depth]
        case ast.BinOp(left=inner, op=ast.Div(), right=ast.Constant(value=str(part))) if (
            base := _path(inner, test, names)
        ):
            path = base / part
        case _:
            pass
    return path
