"""Unit tests for run_integration_tests.py's argument checks and pytest command line.

A failed login's traceback must not carry the password: frame arguments
(`--tb=long`, `--tb=auto`) and locals (`--showlocals`) would put it into the
output and the JUnit XML. A live run must name the account it trades in.
"""

from argparse import Namespace
from typing import Any

import pytest

from run_integration_tests import argument_error, build_pytest_args

pytestmark = pytest.mark.unit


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


@pytest.mark.parametrize(("verbose", "tb"), [(True, "--tb=native"), (False, "--tb=short")])
def test_traceback_style_never_prints_frame_arguments_or_locals(verbose: bool, tb: str) -> None:
    cmd = build_pytest_args(runner_args(verbose))

    assert [arg for arg in cmd if arg.startswith("--tb")] == [tb]
    assert "--showlocals" not in cmd
    assert "-l" not in cmd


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
