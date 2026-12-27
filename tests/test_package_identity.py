"""What the package says about itself, in Python and in its metadata."""

import tomllib
from pathlib import Path

import pytest

import pyfidelity

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"

pytestmark = pytest.mark.unit


def test_the_docstring_opens_with_the_metadata_description() -> None:
    description = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]["description"]

    assert pyfidelity.__doc__ is not None
    assert pyfidelity.__doc__.splitlines()[0] == description


def test_the_package_names_no_author_beside_the_metadata() -> None:
    assert not hasattr(pyfidelity, "__author__")
