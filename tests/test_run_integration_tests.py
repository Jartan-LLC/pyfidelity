"""Unit tests for the pytest command lines that select or leave out the integration tests.

A failed login's traceback must not carry the password: frame arguments
(`--tb=long`, `--tb=auto`) and locals (`--showlocals`) would put it into the
output and the JUnit XML.

The selection tests run pytest with `--collect-only` only: collecting imports the
integration tests but runs none, so nothing contacts Fidelity.
"""

import subprocess
import sys
from argparse import Namespace
from pathlib import Path

import pytest

from run_integration_tests import build_pytest_args, get_test_files

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]


def runner_args(verbose: bool) -> Namespace:
    return Namespace(
        test_types=["accounts", "trading"],
        auth_method="auto",
        test_ticker="AAPL",
        penny_stock_ticker=None,
        dry=True,
        headless=True,
        verbose=verbose,
    )


def collect(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    # From the repo root, so pytest reads pyproject.toml's addopts.
    return subprocess.run(  # noqa: S603 -- fixed interpreter, test-owned arguments
        [*cmd, "--collect-only", "-q"], capture_output=True, text=True, check=False, cwd=ROOT
    )


@pytest.mark.parametrize(("verbose", "tb"), [(True, "--tb=native"), (False, "--tb=short")])
def test_traceback_style_never_prints_frame_arguments_or_locals(verbose: bool, tb: str) -> None:
    cmd = build_pytest_args(runner_args(verbose))

    assert [arg for arg in cmd if arg.startswith("--tb")] == [tb]
    assert "--showlocals" not in cmd
    assert "-l" not in cmd


def test_naming_the_integration_directory_without_m_collects_nothing() -> None:
    result = collect([sys.executable, "-m", "pytest", "tests/integration"])

    assert result.returncode == pytest.ExitCode.NO_TESTS_COLLECTED, result.stdout + result.stderr
    assert "::" not in result.stdout


def test_the_runner_selects_every_integration_test() -> None:
    # --junitxml would write pytest-results.xml into the checkout; -v would cancel -q.
    args = runner_args(verbose=False)
    cmd = [
        arg for arg in build_pytest_args(args) if arg != "-v" and not arg.startswith("--junitxml")
    ]

    result = collect(cmd)

    assert result.returncode == pytest.ExitCode.OK, result.stdout + result.stderr
    for test_file in get_test_files(args.test_types):
        assert f"{test_file}::" in result.stdout
    assert "deselected" not in result.stdout
