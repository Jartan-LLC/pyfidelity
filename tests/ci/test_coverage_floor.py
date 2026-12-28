"""Tests for the coverage floor that ``make test`` applies, and for how CI runs it.

The first tests run the repository's own ``Makefile`` and ``pyproject.toml`` on a small
package that stands in for ``pyfidelity``, so they check the real target in seconds.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]

# One of four statements and one of two branches are missed: 4/6, or 66.67%. Statements
# alone would give 75%, which passes the floor that branch coverage fails.
MODULE = """\
def sign(number):
    if number < 0:
        return "negative"
    return "not negative"
"""
TEST = """\
from pyfidelity import sign


def test_sign():
    assert sign(1) == "not negative"
"""
TOTAL = "66.67"


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """A checkout with the repository's make target and settings around the small package."""
    for name in ("Makefile", "pyproject.toml"):
        shutil.copy(ROOT / name, tmp_path / name)
    package = tmp_path / "src" / "pyfidelity"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(MODULE, encoding="utf-8")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_sign.py").write_text(TEST, encoding="utf-8")
    (tmp_path / ".venv").symlink_to(sys.prefix, target_is_directory=True)
    return tmp_path


def make_test(checkout: Path, *variables: str) -> subprocess.CompletedProcess[str]:
    # A clean environment, or the variables of the `make test` running this test would
    # reach the inner one through MAKEFLAGS. PYTHONPATH puts the small package ahead of
    # the installed pyfidelity.
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(checkout),
        "PYTHONPATH": str(checkout / "src"),
    }
    return subprocess.run(  # noqa: S603 -- fixed command, test-owned arguments
        ["make", "test", *variables],  # noqa: S607 -- the make a developer and CI run
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=checkout,
    )


def test_a_total_above_the_floor_passes(checkout: Path) -> None:
    result = make_test(checkout, "COVERAGE_FLOOR=66")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout
    assert f"Total coverage: {TOTAL}%" in result.stdout


def test_a_total_that_only_rounds_up_to_the_floor_fails(checkout: Path) -> None:
    result = make_test(checkout, "COVERAGE_FLOOR=67")

    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "1 passed" in output
    assert f"total of {TOTAL} is less than fail-under=67.00" in output


def test_empty_coverage_args_run_the_suite_without_coverage(checkout: Path) -> None:
    result = make_test(checkout, "COVERAGE_ARGS=", "COVERAGE_FLOOR=100")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout
    # The table's last row and the summary line; the word itself is in the path pytest prints.
    assert "TOTAL" not in result.stdout
    assert "Total coverage" not in result.stdout


def test_ci_applies_the_floor_only_on_the_leg_with_camoufox() -> None:
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    job: dict[str, Any] = yaml.safe_load(workflow)["jobs"]["test"]
    matrix = job["strategy"]["matrix"]
    legs: dict[str, dict[str, Any]] = {version: {} for version in matrix["python-version"]}
    for extra in matrix["include"]:
        legs[extra["python-version"]].update(extra)

    assert [leg.get("camoufox", False) for leg in legs.values()].count(True) == 1
    for leg in legs.values():
        assert leg.get("no-coverage", False) is not leg.get("camoufox", False)

    suite_runs = [
        step["run"] for step in job["steps"] if re.search(r"\b(pytest|make)\b", step.get("run", ""))
    ]
    assert suite_runs == ["make test ${{ matrix.no-coverage && 'COVERAGE_ARGS=' || '' }}"]
    # The Makefile holds the only floor.
    assert not re.search(r"COVERAGE_FLOOR|fail.under|--cov", workflow)
