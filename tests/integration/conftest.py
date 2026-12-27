"""Pytest configuration and fixtures for integration tests."""

from collections.abc import AsyncGenerator
from decimal import Decimal
from pathlib import Path

import pytest
import pytest_asyncio

from pyfidelity import AuthenticationError, FidelityAsyncClient
from pyfidelity.exceptions import mask_account
from pyfidelity.utils.logging import get_logger

logger = get_logger(__name__)

SESSION_PATH = Path(__file__).parent / ".session" / "fidelity_session.json"


def pytest_configure(config: pytest.Config) -> None:
    """Configure pytest markers."""
    config.addinivalue_line("markers", "integration: Integration tests requiring real credentials")
    config.addinivalue_line("markers", "auth: Authentication-related integration tests")
    config.addinivalue_line("markers", "accounts: Account operations integration tests")
    config.addinivalue_line("markers", "trading: Trading operations integration tests")


async def clear_session() -> None:
    """Clear the shared session file."""

    async with FidelityAsyncClient(headless=True, session_file_path=SESSION_PATH) as client:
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
        SessionStateError: If there is no saved session
        SessionExpiredError: If Fidelity ended the saved session
        AuthenticationError: If session restoration fails in another way
    """

    client = await FidelityAsyncClient.open(headless=headless, session_file_path=SESSION_PATH)

    if await client.load_session():
        return client
    await client.close()
    raise AuthenticationError("Failed to restore async session from session file")


@pytest_asyncio.fixture(
    scope="function"
)  # Scope must be function to avoid Playwright context issues
async def client(request: pytest.FixtureRequest) -> AsyncGenerator[FidelityAsyncClient]:
    """
    Function-scoped client fixture that provides an authenticated FidelityAsyncClient.
    Yields:
        FidelityAsyncClient: Authenticated client for testing
    """
    headless = request.config.getoption("--headless") == "true"

    client = await _create_authenticated_client(headless=headless)
    yield client
    await client.close()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def test_account_number(request: pytest.FixtureRequest) -> str:
    """Get the account the trading tests place their orders in.

    The --account-number option, once get_simple_accounts() lists it. Without the
    option, a dry run takes the first account listed: pyfidelity guarantees no order,
    so that can be any of them, which only a live order would make matter.

    Returns:
        str: The account number.

    Raises:
        pytest.fail: If --dry=false is given without --account-number, or the
            account given is not listed.
        pytest.skip: If no accounts are available for testing
    """
    chosen = request.config.getoption("--account-number")
    if not chosen and request.config.getoption("--dry") == "false":
        pytest.fail(
            "--account-number is required with --dry=false: live orders need an account you chose"
        )
    headless = request.config.getoption("--headless") == "true"

    client: FidelityAsyncClient | None = None
    try:
        client = await _create_authenticated_client(headless=headless)
        accounts = await client.get_simple_accounts()
        if not accounts:
            pytest.skip("No accounts available for testing")
        if not chosen:
            return accounts[0].account_number
        chosen = chosen.strip().upper()
        if chosen not in {account.account_number for account in accounts}:
            pytest.fail(
                f"--account-number {mask_account(chosen)} is not among the {len(accounts)} "
                "accounts get_simple_accounts() lists"
            )
        return chosen
    finally:
        if client is not None:
            await client.close()


@pytest.fixture(scope="session")
def test_ticker(request: pytest.FixtureRequest) -> str:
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
def dry_mode(request: pytest.FixtureRequest) -> bool:
    """Get the dry mode setting from command line options.

    Returns:
        bool: True for dry mode, False for live trading
    """
    return request.config.getoption("--dry") == "true"


@pytest.fixture(scope="session")
def headless_mode(request: pytest.FixtureRequest) -> bool:
    """Get the headless mode setting from command line options.

    Returns:
        bool: True for headless mode, False to show browser UI
    """
    return request.config.getoption("--headless") == "true"


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def test_ticker_price(request: pytest.FixtureRequest) -> Decimal:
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

    headless = request.config.getoption("--headless") == "true"

    client: FidelityAsyncClient | None = None
    try:
        client = await _create_authenticated_client(headless=headless)
        return await client.get_current_price(ticker.upper())
    finally:
        if client is not None:
            await client.close()


@pytest.fixture(scope="session")
def penny_stock_ticker(request: pytest.FixtureRequest) -> str:
    """Get the optional penny stock ticker symbol from command line options.

    Returns:
        str: Ticker of a stock under $1.00, whose market order must be refused
    """
    ticker = request.config.getoption("--penny-stock-ticker")
    if not ticker:
        pytest.skip("No penny stock test ticker provided. Use --penny-stock-ticker option.")
    return ticker.upper()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def penny_stock_price(request: pytest.FixtureRequest) -> Decimal:
    """Get the current price for the penny stock ticker symbol.

    This fixture validates the penny stock ticker symbol by fetching its current price
    and provides the price, which the refused market order test checks is under $1.00.

    Returns:
        Decimal: Current price of the penny stock ticker

    Raises:
        pytest.skip: If unable to get price for the penny stock ticker
    """

    ticker = request.config.getoption("--penny-stock-ticker")
    if not ticker:
        pytest.skip("No penny stock test ticker provided. Use --penny-stock-ticker option.")

    headless = request.config.getoption("--headless") == "true"

    client: FidelityAsyncClient | None = None
    try:
        client = await _create_authenticated_client(headless=headless)
        return await client.get_current_price(ticker.upper())
    finally:
        if client is not None:
            await client.close()
