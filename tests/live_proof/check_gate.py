"""The live checks, one per issue, in the gate's order.

pytest runs a module's functions in the order written, and this order matters: the first
two log in, and the last two spend the gate's second login on a wrong password, which
Fidelity may answer with a block.

Each check ends with one prepared text for its line, or raises. A plain `assert` would have
pytest print what it compares.
"""

import re
from collections.abc import AsyncGenerator, Callable, Iterable
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio

from pyfidelity import (
    Account,
    InvalidCredentialsError,
    LoginPageChangedError,
    Order,
    PositionType,
    RateLimitedError,
    SymbolNotFoundError,
    TicketMismatchError,
)
from tests.live_proof import library
from tests.live_proof.gate import DECIMALS, Gate, GatePlugin, amount, same_form
from tests.live_proof.report import PLUGIN_NAME, CheckFailedError, quoted

UNKNOWN_SYMBOL = "QZXJWVKQ"
CORE_MARK = "**"
CORE_SYMBOL = "FCASH**"
CASH_TYPE = "Cash"
CASH_FIGURES = ("totalAcctCashToWithdraw", "cashWithoutEquity", "totalCashWithMargin")
SHOWN_CODE = re.compile(r"[A-Za-z0-9_-]{1,8}")


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def gate(request: pytest.FixtureRequest) -> AsyncGenerator[Gate]:
    """The state every check of the run shares."""
    plugin = request.config.pluginmanager.get_plugin(PLUGIN_NAME)
    if not isinstance(plugin, GatePlugin):
        raise CheckFailedError("start the checks with: python -m tests.live_proof")
    gate = plugin.start_gate()
    try:
        yield gate
    finally:
        await gate.close()


# --- The login with the operator's password ---


@pytest.mark.asyncio(loop_scope="module")
async def test_203_a_pending_push_is_waited_on_and_a_text_is_sent_on_request(gate: Gate) -> None:
    await gate.wait_then_ask_for_text()
    gate.report.passes("the wait ended with the notification still pending; a text was asked for")


@pytest.mark.asyncio(loop_scope="module")
async def test_204_a_wrong_code_then_the_right_one_need_one_login(gate: Gate) -> None:
    await gate.reject_then_accept_code()
    gate.report.passes("the wrong code was rejected, and the right one then logged in")


# --- Accounts ---


@pytest.mark.asyncio(loop_scope="module")
async def test_214_the_account_facts_still_hold(gate: Gate) -> None:
    client = await gate.session()
    accounts = await gate.accounts()
    raw_accounts = await library.raw_accounts(client)
    for raw_account in raw_accounts:
        gate.learn_account(raw_account.number, raw_account.name)
    raw_positions = await library.raw_positions(client)
    for raw_position in raw_positions:
        gate.learn_account(raw_position.account_number, raw_position.account_name)

    problems = [
        *_download_problems(raw_positions),
        *_cash_problems(raw_accounts),
        *_position_problems(accounts, raw_positions),
        *_balance_time_problems(accounts),
    ]
    if problems:
        raise CheckFailedError("; ".join(problems))
    positions = sum(len(account.positions or []) for account in accounts)
    gate.report.passes(f"{len(accounts)} accounts and {positions} positions hold every fact")


def _download_problems(raw_positions: list[library.RawPosition]) -> list[str]:
    problems: list[str] = []
    types = {row.type_cell for row in raw_positions if row.type_cell}
    if CASH_TYPE not in types:
        problems.append("the download's Type column holds no Cash")
    if types - {CASH_TYPE}:
        problems.append("the download's Type column holds something other than Cash")
    marked = {row.symbol for row in raw_positions if CORE_MARK in row.symbol}
    if CORE_SYMBOL not in marked:
        problems.append(f"the download has no {CORE_SYMBOL}")
    if marked - {CORE_SYMBOL}:
        problems.append(f"a symbol other than {CORE_SYMBOL} is marked with {CORE_MARK}")
    return problems


def _cash_problems(raw_accounts: list[library.RawAccount]) -> list[str]:
    figures = [
        [account.balances[name] for name in CASH_FIGURES if account.balances.get(name) is not None]
        for account in raw_accounts
    ]
    problems: list[str] = []
    if not any(len(reported) == len(CASH_FIGURES) for reported in figures):
        problems.append(f"no account reports all of {', '.join(CASH_FIGURES)}")
    differing = sum(any(figure != reported[0] for figure in reported) for reported in figures)
    if differing:
        problems.append(f"{', '.join(CASH_FIGURES)} differ in {differing} accounts")
    return problems


def _position_problems(
    accounts: list[Account], raw_positions: list[library.RawPosition]
) -> list[str]:
    core = {
        (same_form(row.account_number), row.symbol.removesuffix(CORE_MARK).upper())
        for row in raw_positions
        if row.symbol.endswith(CORE_MARK)
    }
    positions = [position for account in accounts for position in account.positions or []]
    problems: list[str] = []
    if not positions:
        problems.append("no position was read")
    if any(p.position_type not in (PositionType.LONG, PositionType.CASH) for p in positions):
        problems.append("a position is neither LONG nor CASH")
    if any(
        p.position_type is not PositionType.CASH
        for p in positions
        if (same_form(p.account_number), p.symbol) in core
    ):
        problems.append("a core position isn't CASH")
    unread = sorted({field for p in positions for field in p.unparsed_fields})
    if unread:
        problems.append(f"unparsed_fields names {', '.join(unread)}")
    return problems


def _balance_time_problems(accounts: list[Account]) -> list[str]:
    now = datetime.now(UTC)
    times = [
        account.balances_as_of
        for account in accounts
        if account.total_value is not None or account.cash_available_to_withdraw is not None
    ]
    problems: list[str] = []
    if any(time is None for time in times):
        problems.append("balances_as_of is missing for an account with balances")
    if any(time is not None and time > now for time in times):
        problems.append("balances_as_of is in the future")
    if any(time is not None and now - time > timedelta(days=7) for time in times):
        problems.append("balances_as_of is more than a week old")
    return problems


# --- The ticket ---


@pytest.mark.asyncio(loop_scope="module")
async def test_138_only_the_exact_account_is_selected(gate: Gate) -> None:
    client = await gate.session()
    account = await gate.ticket_account()
    entered = await library.enter_ticket(client, gate.build_order(account))
    if entered.account_number != account:
        raise CheckFailedError("the ticket holds another account")
    try:
        await client.place_order(gate.build_order(account[1:]))
    except TicketMismatchError:
        gate.report.passes("the exact account was selected, and a shortened number was refused")
    else:
        raise CheckFailedError("an account number without its first character wasn't refused")


@pytest.mark.asyncio(loop_scope="module")
async def test_143_the_limit_price_follows_the_tickets_decimals(gate: Gate) -> None:
    account = await gate.ticket_account()
    base = await gate.base_price()
    decimals = await gate.price_decimals(account)
    await _check_precision(
        gate,
        "limit price",
        decimals,
        lambda places: gate.build_order(account, limit_price=amount(base, places)),
        lambda entered: entered.limit_price,
    )


@pytest.mark.asyncio(loop_scope="module")
async def test_217_the_quantity_follows_the_tickets_decimals(gate: Gate) -> None:
    account = await gate.ticket_account()

    def order_with(places: int) -> Order:
        return gate.build_order(account, quantity=amount(1, places))

    most = len(DECIMALS)
    decimals = await gate.decimals_named_in_refusal(order_with(most), "quantity", most)
    await _check_precision(gate, "quantity", decimals, order_with, lambda entered: entered.quantity)


async def _check_precision(
    gate: Gate,
    field: str,
    decimals: int,
    order_with: Callable[[int], Order],
    held: Callable[[library.EnteredOrder], Decimal | None],
) -> None:
    """Show that the ticket takes exactly as many decimals as its refusal named."""
    order = order_with(decimals)
    asked = order.quantity if order.limit_price is None else order.limit_price
    entered = await library.enter_ticket(await gate.session(), order)
    if held(entered) != asked:
        raise CheckFailedError(f"the ticket holds another {field} than the one with {decimals}")
    named = await gate.decimals_named_in_refusal(order_with(decimals + 1), field, decimals + 1)
    if named != decimals:
        raise CheckFailedError(f"one refusal of the {field} allows {decimals}, the next {named}")
    gate.report.passes(f"the ticket takes {decimals} decimals in the {field}, and no more")


@pytest.mark.asyncio(loop_scope="module")
async def test_220_an_invented_symbol_is_reported_as_unknown(gate: Gate) -> None:
    client = await gate.session()
    order = gate.build_order(await gate.ticket_account(), symbol=UNKNOWN_SYMBOL)
    started = gate.clock()
    try:
        await client.place_order(order)
    except SymbolNotFoundError as error:
        seconds = gate.clock() - started
        gate.report.passes(
            f"not found after {seconds:.0f} s; the quote service's {_service_answer(gate, error)}"
        )
    else:
        raise CheckFailedError("the invented symbol wasn't refused")


def _service_answer(gate: Gate, error: SymbolNotFoundError) -> str:
    code = str(error.context.get("error_code"))
    text = quoted(str(error.context.get("error_text")), gate.report.private)
    # A code is shown with its digits, so what doesn't look like one isn't shown.
    return f"code: {code if SHOWN_CODE.fullmatch(code) else 'unreadable'}, text: {text}"


# --- Previews, on an account that can trade ---


@pytest.mark.asyncio(loop_scope="module")
async def test_preview_138_the_preview_shows_the_exact_account(gate: Gate) -> None:
    await gate.preview_limit_order(await gate.preview_account())
    gate.report.passes("the preview shows the exact account")


@pytest.mark.asyncio(loop_scope="module")
async def test_preview_139_the_preview_agrees_with_the_order(gate: Gate) -> None:
    account = await gate.preview_account()
    await gate.preview_limit_order(account)
    await gate.preview_market_order(account)
    gate.report.passes(
        "every field compared agrees, for a limit and a market order; the quantity unit and"
        " the conditions are not compared"
    )


@pytest.mark.asyncio(loop_scope="module")
async def test_preview_216_the_previews_numbers_are_the_ones_entered(gate: Gate) -> None:
    account = await gate.preview_account()
    await gate.preview_limit_order(account)
    await gate.preview_market_order(account)
    gate.report.passes("the preview's numbers equal those entered; no thousands separator seen")


@pytest.mark.asyncio(loop_scope="module")
async def test_preview_217_the_preview_shows_a_fractional_quantity(gate: Gate) -> None:
    await gate.preview_market_order(await gate.preview_account())
    gate.report.passes("the preview shows the fractional quantity")


@pytest.mark.asyncio(loop_scope="module")
async def test_preview_221_the_settled_preview_shows_no_warning(gate: Gate) -> None:
    account = await gate.preview_account()
    await gate.preview_limit_order(account)
    await gate.preview_market_order(account)
    gate.report.passes("the settled previews pass the warning checks; no real fee notice seen")


# --- The login with a wrong password, last ---


@pytest.mark.asyncio(loop_scope="module")
async def test_146_a_login_on_the_open_client_reaches_fidelity(gate: Gate) -> None:
    error = await gate.wrong_password_login()
    _require_refusal(
        gate, error, (InvalidCredentialsError, RateLimitedError, LoginPageChangedError)
    )
    gate.report.passes("one login() call on the open client got Fidelity's answer")


@pytest.mark.asyncio(loop_scope="module")
async def test_205_a_wrong_password_gets_a_message_the_library_knows(gate: Gate) -> None:
    error = await gate.wrong_password_login()
    _require_refusal(gate, error, (InvalidCredentialsError, RateLimitedError))
    if gate.is_logged_in:
        raise CheckFailedError("the client is still logged in after the refused login")
    if isinstance(error, RateLimitedError):
        gate.report.passes(
            "the rate-limit message was shown, so the invalid-credentials message wasn't seen"
        )
    else:
        gate.report.passes("the invalid-credentials message was shown, not the rate limit")


def _require_refusal(
    gate: Gate, error: Exception | None, expected: Iterable[type[Exception]]
) -> None:
    if error is None:
        raise CheckFailedError("the login with a wrong password went through")
    if not isinstance(error, tuple(expected)):
        raise CheckFailedError(gate.failure("the login ended otherwise", error))
