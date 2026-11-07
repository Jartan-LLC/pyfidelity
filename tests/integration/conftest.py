"""Pytest configuration and fixtures for integration tests."""

from decimal import Decimal
from pathlib import Path
from typing import AsyncGenerator

import pytest
import pytest_asyncio

from pyfidelity import AuthenticationError, FidelityAsyncClient
from pyfidelity.utils.logging import get_logger

logger = get_logger(__name__)

SESSION_PATH = Path(__file__).parent / ".session" / "fidelity_session.json"


def pytest_addoption(parser):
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


def pytest_configure(config):
    """Configure pytest markers."""
    config.addinivalue_line(
        "markers", "integration: Integration tests requiring real credentials"
    )
    config.addinivalue_line("markers", "auth: Authentication-related integration tests")
    config.addinivalue_line("markers", "accounts: Account operations integration tests")
    config.addinivalue_line("markers", "trading: Trading operations integration tests")


async def clear_session() -> None:
    """Clear the shared session file."""

    async with FidelityAsyncClient(
        headless=True, session_file_path=SESSION_PATH
    ) as client:
        await client.clear_session()

    assert not SESSION_PATH.exists(), "Failed to clear shared session file"


async def _create_authenticated_client(headless: bool = True) -> FidelityAsyncClient:
    """
    Restores an authenticated async client using session restoration.

    Args:
        headless: Whether to run browser in headless mode

    Returns:
        FidelityAsyncClient: Fully authenticated client

    Raises:
        AuthenticationError: If session restoration fails
        SessionValidationError: If restored session is invalid
    """

    client = await FidelityAsyncClient.open(
        headless=headless, session_file_path=SESSION_PATH
    )

    if await client.load_session():
        return client
    else:
        await client.close()
        raise AuthenticationError("Failed to restore async session from session file")


@pytest_asyncio.fixture(
    scope="function"
)  # Scope must be function to avoid Playwright context issues
async def client(request) -> AsyncGenerator[FidelityAsyncClient, None]:
    """
    Function-scoped client fixture that provides an authenticated FidelityAsyncClient.
    Yields:
        FidelityAsyncClient: Authenticated client for testing
    """
    headless_str = request.config.getoption("--headless")
    headless = headless_str.lower() == "true"

    client = await _create_authenticated_client(headless=headless)
    yield client
    await client.close()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def test_account_number(request) -> str:
    """Get the first available account number for testing.

    Returns:
        str: Account number of the first available account
    Raises:
        pytest.skip: If no accounts are available for testing
    """
    headless_str = request.config.getoption("--headless")
    headless = headless_str.lower() == "true"

    try:
        client = await _create_authenticated_client(headless=headless)
        accounts = await client.get_simple_accounts()
        if not accounts:
            pytest.skip("No accounts available for testing")
        return accounts[0].account_number
    finally:
        if "client" in locals():
            await client.close()


@pytest.fixture(scope="session")
def test_ticker(request) -> str:
    """Get the test ticker symbol from command line options.

    Returns:
        str: Stock ticker symbol for testing
    Raises:
        pytest.skip: If no test ticker is provided
    """
    ticker = request.config.getoption("--test-ticker")
    if not ticker:
        pytest.skip("No test ticker provided. Use --test-ticker option.")
    return ticker.upper()


@pytest.fixture(scope="session")
def dry_mode(request) -> bool:
    """Get the dry mode setting from command line options.

    Returns:
        bool: True for dry mode, False for live trading
    """
    dry_str = request.config.getoption("--dry")
    return dry_str.lower() == "true"


@pytest.fixture(scope="session")
def headless_mode(request) -> bool:
    """Get the headless mode setting from command line options.

    Returns:
        bool: True for headless mode, False to show browser UI
    """
    headless_str = request.config.getoption("--headless")
    return headless_str.lower() == "true"


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def test_ticker_price(request) -> Decimal:
    """Get the current price for the test ticker symbol.

    This fixture validates the ticker symbol by fetching its current price
    and provides the price for use in limit order tests.

    Args:
        test_ticker: The ticker symbol from test_ticker fixture

    Returns:
        Decimal: Current price of the test ticker

    Raises:
        pytest.skip: If unable to get price for the ticker
    """

    ticker = request.config.getoption("--test-ticker")
    if not ticker:
        pytest.skip("No test ticker provided. Use --test-ticker option.")

    headless_str = request.config.getoption("--headless")
    headless = headless_str.lower() == "true"

    try:
        client = await _create_authenticated_client(headless=headless)
        price = await client.get_current_price(ticker.upper())
        return price
    finally:
        if "client" in locals():
            await client.close()


@pytest.fixture(scope="session")
def penny_stock_ticker(request):
    """Get the optional penny stock ticker symbol from command line options.

    Returns:
        str or None: Penny stock ticker symbol for testing, or None if not provided
    """
    ticker = request.config.getoption("--penny-stock-ticker")
    if not ticker:
        pytest.skip(
            "No penny stock test ticker provided. Use --penny-stock-ticker option."
        )
    return ticker.upper() if ticker else None


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def penny_stock_price(request):
    """Get the current price for the penny stock ticker symbol.

    This fixture validates the penny stock ticker symbol by fetching its current price
    and provides the price for use in penny stock tests.

    Returns:
        Decimal or None: Current price of the penny stock ticker, or None if not provided

    Raises:
        pytest.skip: If unable to get price for the penny stock ticker
    """

    ticker = request.config.getoption("--penny-stock-ticker")
    if not ticker:
        pytest.skip(
            "No penny stock test ticker provided. Use --penny-stock-ticker option."
        )

    headless_str = request.config.getoption("--headless")
    headless = headless_str.lower() == "true"

    try:
        client = await _create_authenticated_client(headless=headless)
        price = await client.get_current_price(ticker.upper())
        return price
    finally:
        if "client" in locals():
            await client.close()
