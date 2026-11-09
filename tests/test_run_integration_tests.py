"""Unit tests for run_integration_tests.py's pytest command line.

A failed login's traceback must not carry the password: frame arguments
(`--tb=long`, `--tb=auto`) and locals (`--showlocals`) would put it into the
output and the JUnit XML.
"""

from argparse import Namespace

import pytest

from run_integration_tests import build_pytest_args

pytestmark = pytest.mark.unit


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


@pytest.mark.parametrize(("verbose", "tb"), [(True, "--tb=native"), (False, "--tb=short")])
def test_traceback_style_never_prints_frame_arguments_or_locals(verbose: bool, tb: str) -> None:
    cmd = build_pytest_args(runner_args(verbose))

    assert [arg for arg in cmd if arg.startswith("--tb")] == [tb]
    assert "--showlocals" not in cmd
    assert "-l" not in cmd
