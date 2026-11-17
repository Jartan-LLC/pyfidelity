"""Pytest configuration shared by every collected test.

At the repo root, not in `tests/integration/`, because pytest reads command-line
options only from the conftest files it loads before parsing the command line: the
root one always, `tests/integration/conftest.py` only when a path on the command line
leads to it. Here, `pytest --run-integration --auth-method …` accepts the options.
"""

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    """Add custom command line options."""
    parser.addoption(
        "--run-integration",
        action="store_true",
        help="Run the integration tests, which log in to a real Fidelity account",
    )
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


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Deselect the integration tests unless the run passes `--run-integration`.

    A default `-m 'not integration'` can't keep them out: pytest keeps only the last
    `-m`, so a run's own `-m trading` would replace it and select them.
    """
    if config.getoption("--run-integration"):
        return
    integration = [item for item in items if item.get_closest_marker("integration")]
    if integration:
        config.hook.pytest_deselected(items=integration)
        items[:] = [item for item in items if not item.get_closest_marker("integration")]
