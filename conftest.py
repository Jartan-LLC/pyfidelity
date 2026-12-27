"""Pytest configuration shared by every collected test.

At the repo root, not in `tests/integration/`, because pytest reads command-line
options only from the conftest files it loads before parsing the command line: the
root one always, `tests/integration/conftest.py` only when a path on the command line
leads to it. Here, `pytest --run-integration --auth-method …` accepts the options.
"""

import pytest

DESELECTED_INTEGRATION = pytest.StashKey[int]()


def pytest_addoption(parser: pytest.Parser) -> None:
    """Add custom command line options."""
    parser.addoption(
        "--run-integration",
        action="store_true",
        help="Also run the integration tests, which log in to a real Fidelity account",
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
        help="Optional ticker of a stock under $1.00, for the test that a market order for it is refused",
    )
    parser.addoption(
        "--headless",
        action="store",
        default="true",
        choices=["true", "false"],
        help="Whether to run browser in headless mode (default: true)",
    )


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Deselect the integration tests unless the run passes `--run-integration`.

    A default `-m 'not integration'` can't keep them out: pytest keeps only the last
    `-m`, so a run's own `-m trading` would replace it and select them.

    `trylast` runs this after pytest's own `-m` and `-k` deselection, so the count
    stashed for the hint holds only the integration tests the run selected.
    """
    if config.getoption("--run-integration"):
        return
    kept: list[pytest.Item] = []
    integration: list[pytest.Item] = []
    for item in items:
        if item.get_closest_marker("integration"):
            integration.append(item)
        else:
            kept.append(item)
    if integration:
        config.hook.pytest_deselected(items=integration)
        items[:] = kept
    config.stash[DESELECTED_INTEGRATION] = len(integration)


def pytest_report_collectionfinish(config: pytest.Config, items: list[pytest.Item]) -> list[str]:
    """Point to `--run-integration` when its absence left the run with no test.

    A run such as `pytest -m integration` would otherwise end with only "no tests
    collected".
    """
    deselected = config.stash.get(DESELECTED_INTEGRATION, 0)
    if items or not deselected:
        return []
    return [
        f"integration tests deselected: {deselected}; --run-integration runs them,"
        " logging in to a real Fidelity account"
    ]
