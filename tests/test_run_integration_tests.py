"""Unit tests for run_integration_tests.py's argument checks and pytest command line,
and for which runs select the integration tests.

A failed login's traceback must not carry the password: frame arguments
(`--tb=long`, `--tb=auto`) and locals (`--showlocals`) would put it into the
output and the JUnit XML. A live run must name the account it trades in.

The selection tests check which runs collect the integration tests: the runner's
command line selects all of them, a run without `--run-integration` selects none,
whatever its `-m`, and `--run-integration` with an `-m` adds the integration tests that
`-m` selects.

They run pytest with `--collect-only` only: collecting imports the integration tests
but runs none, so nothing contacts Fidelity.
"""

import subprocess
import sys
from argparse import Namespace
from pathlib import Path
from typing import Any

import pytest

from run_integration_tests import argument_error, build_pytest_args

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]


def runner_args(verbose: bool = False, **overrides: Any) -> Namespace:
    fields: dict[str, Any] = {
        "test_types": ["accounts", "trading"],
        "auth_method": "auto",
        "test_ticker": "AAPL",
        "account_number": None,
        "penny_stock_ticker": None,
        "dry": True,
        "headless": True,
        "verbose": verbose,
    }
    return Namespace(**(fields | overrides))


def collect(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    # From the repo root, so pytest loads the root conftest.py and pyproject.toml's addopts.
    return subprocess.run(  # noqa: S603 -- fixed interpreter, test-owned arguments
        [*cmd, "--collect-only", "-q"], capture_output=True, text=True, check=False, cwd=ROOT
    )


def node_ids(result: subprocess.CompletedProcess[str]) -> set[str]:
    return {line for line in result.stdout.splitlines() if "::" in line}


@pytest.mark.parametrize(("verbose", "tb"), [(True, "--tb=native"), (False, "--tb=short")])
def test_traceback_style_never_prints_frame_arguments_or_locals(verbose: bool, tb: str) -> None:
    cmd = build_pytest_args(runner_args(verbose))

    assert [arg for arg in cmd if arg.startswith("--tb")] == [tb]
    assert "--showlocals" not in cmd
    assert "-l" not in cmd


@pytest.mark.parametrize(
    "args",
    [[], ["-m", "trading"], ["-m", "integration"], ["-m", ""], ["tests/integration"]],
    ids=["bare", "m-trading", "m-integration", "m-empty", "integration-directory"],
)
def test_a_run_without_run_integration_collects_no_integration_test(args: list[str]) -> None:
    result = collect([sys.executable, "-m", "pytest", *args])

    assert result.returncode in {pytest.ExitCode.OK, pytest.ExitCode.NO_TESTS_COLLECTED}, (
        result.stdout + result.stderr
    )
    assert not {id_ for id_ in node_ids(result) if id_.startswith("tests/integration/")}


@pytest.mark.parametrize(
    ("args", "hinted"),
    [(["-m", "integration"], True), ([], False), (["-k", "nonexistentxyz"], False)],
    ids=["m-integration", "bare", "k-matches-nothing"],
)
def test_only_a_run_left_empty_by_the_deselection_points_to_run_integration(
    args: list[str], hinted: bool
) -> None:
    result = collect([sys.executable, "-m", "pytest", *args])

    assert ("--run-integration runs them" in result.stdout) is hinted, result.stdout


def test_run_integration_adds_the_integration_tests_its_m_selects() -> None:
    every_integration = node_ids(
        collect([sys.executable, "-m", "pytest", "tests/integration", "--run-integration"])
    )
    unit_trading = node_ids(collect([sys.executable, "-m", "pytest", "-m", "trading"]))

    result = collect([sys.executable, "-m", "pytest", "--run-integration", "-m", "trading"])

    assert result.returncode == pytest.ExitCode.OK, result.stdout + result.stderr
    integration = {id_ for id_ in node_ids(result) if id_.startswith("tests/integration/")}
    assert unit_trading
    assert node_ids(result) - integration == unit_trading
    assert integration
    assert integration < every_integration


def test_the_runner_selects_every_integration_test() -> None:
    # --junitxml would write pytest-results.xml into the checkout; -v would cancel -q.
    args = runner_args(verbose=False)
    cmd = [
        arg for arg in build_pytest_args(args) if arg != "-v" and not arg.startswith("--junitxml")
    ]

    # Every integration test, including any in a file get_test_files() doesn't list.
    unfiltered = collect([sys.executable, "-m", "pytest", "tests/integration", "--run-integration"])

    result = collect(cmd)

    assert result.returncode == pytest.ExitCode.OK, result.stdout + result.stderr
    assert node_ids(result) == node_ids(unfiltered)


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({}, None),
        ({"account_number": "Z12345678"}, None),
        ({"dry": False, "account_number": "Z12345678"}, None),
        ({"dry": False}, "--account-number is required with --no-dry"),
        ({"dry": False, "account_number": ""}, "--account-number is required with --no-dry"),
        ({"dry": False, "test_types": ["accounts"]}, None),
        ({"test_ticker": None}, "--test-ticker is required"),
        ({"test_ticker": None, "dry": False}, "--test-ticker is required"),
    ],
)
def test_a_live_run_must_name_its_account(overrides: dict[str, Any], error: str | None) -> None:
    """--no-dry with trading tests needs --account-number; a dry run does not."""
    message = argument_error(runner_args(**overrides))

    if error is None:
        assert message is None
    else:
        assert message is not None
        assert message.startswith(error)


@pytest.mark.parametrize(
    ("overrides", "passed"),
    [
        ({"account_number": "Z12345678"}, ["--account-number=Z12345678"]),
        ({}, []),
        ({"account_number": "Z12345678", "test_types": ["accounts"]}, []),
    ],
)
def test_the_account_reaches_pytest_with_the_trading_tests(
    overrides: dict[str, Any], passed: list[str]
) -> None:
    cmd = build_pytest_args(runner_args(**overrides))

    assert [arg for arg in cmd if arg.startswith("--account-number")] == passed
