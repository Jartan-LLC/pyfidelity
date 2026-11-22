"""Pytest configuration shared by every collected test.

At the repo root, not in `tests/integration/`, because pytest reads command-line
options only from the conftest files it loads before parsing the command line: the
root one always, `tests/integration/conftest.py` only when a path on the command line
leads to it. Here, `pytest -m integration --auth-method …` accepts the options.
"""

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    """Add custom command line options."""
    parser.addoption(
        "--auth-method",
        action="store",
        default="auto",
        choices=["username-password", "session-restore", "totp-2fa", "auto"],
        help="Authentication method to use for testing",
    )
    parser.addoption(
        "--test-ticker",
        action="store",
        help="Stock ticker symbol to use for trading tests",
    )
    parser.addoption(
        "--dry",
        action="store",
        default="true",
        choices=["true", "false"],
        help="Whether to run trading tests in dry mode (default: true)",
    )
    parser.addoption(
        "--account-number",
        action="store",
        help=(
            "Account the trading tests place their orders in; required with --dry=false. "
            "Without it, a dry run uses the first account listed, which can be any account"
        ),
    )
    parser.addoption(
        "--penny-stock-ticker",
        action="store",
        help="Optional penny stock ticker symbol for penny stock handling tests",
    )
    parser.addoption(
        "--headless",
        action="store",
        default="true",
        choices=["true", "false"],
        help="Whether to run browser in headless mode (default: true)",
    )
