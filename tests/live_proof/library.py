"""Every use the live proof suite makes of a private pyfidelity name.

Ticket entry ends before the preview, so it shows what the ticket holds on an account that
can't trade. The raw reads show what the models hide on purpose.
"""

import csv
from typing import NamedTuple

from pyfidelity import FidelityAsyncClient, Order
from pyfidelity._core import _page_fetch
from pyfidelity._core._ticket_entry import EnteredOrder, enter_order
from pyfidelity._pages import session, ticket

OPERATION = "live_proof"


class RawAccount(NamedTuple):
    """An account as Fidelity's account response lists it."""

    number: str
    name: str
    balances: dict[str, object]


class RawPosition(NamedTuple):
    """The cells of a positions download's row that the models don't show as they are."""

    account_number: str
    account_name: str
    symbol: str
    type_cell: str


async def enter_ticket(client: FidelityAsyncClient, order: Order) -> EnteredOrder:
    """Fill a trade ticket opened as place_order() opens it, and return what it holds."""
    browser = client._browser
    trading = client._trading
    checked = trading._validate_order_request(order)
    with _page_fetch.reports_expired_session(browser, operation=OPERATION):
        for address in (session.SUMMARY_URL, ticket.TRADE_URL):
            await browser.goto(address)
            _page_fetch.check_signed_in(browser.url, operation=OPERATION)
        return await enter_order(browser, checked, trading._quote_error)


async def raw_accounts(client: FidelityAsyncClient) -> list[RawAccount]:
    """Return every account with its balance details as Fidelity names them."""
    listing = await client._accounts._fetch_transfer_accounts(OPERATION)
    return [
        RawAccount(
            account.number,
            account.name,
            account.balance_detail if isinstance(account.balance_detail, dict) else {},
        )
        for account in listing.accounts
    ]


async def raw_positions(client: FidelityAsyncClient) -> list[RawPosition]:
    """Return the rows of a new positions download, a cell that isn't there as ""."""
    download = await client._accounts.download_positions_csv()
    rows: list[RawPosition] = []
    for row in csv.DictReader(download.text.splitlines(), restkey="", restval=""):
        # Fidelity has changed the casing of its column names before.
        cells = {name.lower(): cell.strip() for name, cell in row.items() if name}
        rows.append(
            RawPosition(
                account_number=cells.get("account number", ""),
                account_name=cells.get("account name", ""),
                symbol=cells.get("symbol", ""),
                type_cell=cells.get("type", ""),
            )
        )
    return rows
