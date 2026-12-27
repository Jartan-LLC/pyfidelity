"""The state the live checks share: one client, its two logins, and what several checks read.

The gate allows two logins, so each is made in one place and at most once a run: one with
the operator's password, one with a made-up one. Everything else uses the first one's
session or restores the saved one.
"""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from pathlib import Path

import pytest

from pyfidelity import (
    Account,
    AppNotificationRequiredError,
    BrowserError,
    BrowserTimeoutError,
    FidelityAsyncClient,
    Order,
    OrderAction,
    OrderOutcome,
    OrderType,
    TwoFactorCodeRejectedError,
    TwoFactorRequiredError,
    ValidationError,
)
from tests.integration.credentials import FidelityCredentials
from tests.live_proof.report import CheckFailedError, Report, error_text

WRONG_PASSWORD = "Made-up-Passw0rd"  # noqa: S105 -- made up, so that Fidelity refuses it
SYMBOL = "AAPL"

PUSH_WAIT_SECONDS = 20
LONGEST_PUSH_WAIT_SECONDS = 60
CODE_PROMPT = "#204: type the code Fidelity texted, then Enter: "

# Far more decimals than any ticket takes, none of them a zero that could be dropped.
DECIMALS = "123456789"
NAMED_DECIMALS = re.compile(r"at most (\d+) decimal places")

type AskCode = Callable[[str], Awaitable[str]]
type Clock = Callable[[], float]
type ClientFactory = Callable[..., FidelityAsyncClient]


@dataclass(frozen=True, kw_only=True)
class Inputs:
    """What the operator gave, and what they chose to run."""

    credentials: FidelityCredentials | None
    session_path: Path
    account: str | None
    trading_account: str | None
    headless: bool
    can_answer: bool
    """Whether there is a terminal to type the code on."""
    asks_for_code: bool
    """Whether #204 was chosen."""


class GatePlugin:
    """The pytest plugin by which a check knows that the runner started it."""

    def __init__(self, start_gate: "Callable[[], Gate]") -> None:
        self.start_gate = start_gate


class LoginStage(Enum):
    """How far the login with the operator's password has got."""

    NOT_STARTED = "not started"
    WANTS_SECOND_FACTOR = "wants a second factor"
    TEXT_ASKED_FOR = "text asked for"
    LOGGED_IN = "logged in"
    ENDED = "ended without a session"


def amount(whole: int, decimals: int) -> Decimal:
    """Return a number with exactly this many decimals, the last not zero: 150.12 for two."""
    return Decimal(f"{whole}.{DECIMALS[:decimals]}" if decimals else whole)


def same_form(account_number: str) -> str:
    """Return an account number without the dashes and spaces it may be written with."""
    return "".join(character for character in account_number if character.isalnum()).upper()


def with_last_digit_changed(code: str) -> str:
    """Return the code with its last digit one higher, a 9 becoming 0."""
    return f"{code[:-1]}{(int(code[-1]) + 1) % 10}"


class Gate:
    """One run of the gate's checks."""

    def __init__(
        self,
        inputs: Inputs,
        report: Report,
        *,
        make_client: ClientFactory,
        ask_code: AskCode,
        clock: Clock,
    ) -> None:
        self.inputs = inputs
        self.report = report
        self.clock = clock
        self._make_client = make_client
        self._ask_code = ask_code
        self._client: FidelityAsyncClient | None = None
        self._login_stage = LoginStage.NOT_STARTED
        self._second_factor: TwoFactorRequiredError | None = None
        self._why_no_more_login = ""
        self._why_no_session: str | None = None
        self._accounts: list[Account] | None = None
        self._base_price: int | None = None
        self._price_decimals: int | None = None
        self._previews: dict[str, Exception | None] = {}
        self._wrong_login_made = False
        self._wrong_login_error: Exception | None = None

    def failure(self, what: str, error: Exception) -> str:
        """Describe an error for a line."""
        return f"{what}: {error_text(error, self.report.private)}"

    def _open_client(self) -> FidelityAsyncClient:
        """Return the run's client, making it on first use. That starts no browser."""
        if self._client is None:
            self._client = self._make_client(
                headless=self.inputs.headless, session_file_path=self.inputs.session_path
            )
        return self._client

    async def close(self) -> None:
        """Close the client, if there is one. A failure is a line of its own."""
        if self._client is None:
            return
        try:
            await self._client.close()
        except Exception as error:
            self.report.say(self.failure("Closing the browser failed", error))

    # --- The login with the operator's password (#203, #204) ---

    def _end_login(self, stage: LoginStage, reason: str) -> CheckFailedError:
        """Note why neither login check can go on, and return the error that says so."""
        self._login_stage = stage
        self._why_no_more_login = reason
        return CheckFailedError(reason)

    def _missing_for_login(self) -> str | None:
        if self.inputs.credentials is None:
            return "no credentials in the environment"
        if self.inputs.asks_for_code and not self.inputs.can_answer:
            return "no terminal to type the code on"
        return None

    async def _log_in(self) -> None:
        """Log in, once a run, and return with Fidelity asking for a second factor.

        Raises:
            CheckFailedError: If the login can't be made or left nothing to answer, now or
                when an earlier check made it.
        """
        if self._login_stage is LoginStage.NOT_STARTED:
            await self._make_only_login()
        if self._login_stage in (LoginStage.LOGGED_IN, LoginStage.ENDED):
            raise CheckFailedError(self._why_no_more_login)

    async def _make_only_login(self) -> None:
        missing = self._missing_for_login()
        credentials = self.inputs.credentials
        if missing is not None or credentials is None:
            raise self._end_login(LoginStage.ENDED, missing or "")
        self.report.say("Logging in. Do NOT approve the notification on your phone.")
        try:
            await self._open_client().login(credentials.username, credentials.password)
        except TwoFactorRequiredError as asked:
            self._login_stage = LoginStage.WANTS_SECOND_FACTOR
            self._second_factor = asked
        except Exception as error:
            raise self._end_login(
                LoginStage.ENDED, self.failure("the login failed", error)
            ) from error
        else:
            raise self._end_login(
                LoginStage.LOGGED_IN, "the login asked for no second factor, so none was checked"
            )

    def _approved(self) -> CheckFailedError:
        return self._end_login(
            LoginStage.LOGGED_IN, "the notification was approved, so no code was asked for"
        )

    async def wait_then_ask_for_text(self) -> None:
        """Wait on the pending notification, then ask for a text on purpose (#203)."""
        await self._log_in()
        asked = self._second_factor
        if asked is not None and not isinstance(asked, AppNotificationRequiredError):
            raise CheckFailedError(self.failure("the login asked for something else", asked))
        problems = [*await self._wait_on_notification(), *await self._ask_for_text()]
        if problems:
            raise CheckFailedError("; ".join(problems))

    async def _wait_on_notification(self) -> list[str]:
        started = self.clock()
        try:
            await self._open_client().confirm_2fa(timeout_ms=PUSH_WAIT_SECONDS * 1000)
        except AppNotificationRequiredError:
            waited = self.clock() - started
            if PUSH_WAIT_SECONDS <= waited <= LONGEST_PUSH_WAIT_SECONDS:
                return []
            return [f"the wait of {PUSH_WAIT_SECONDS} s ended after {waited:.0f} s"]
        except (TwoFactorRequiredError, BrowserError) as error:
            return [self.failure("the wait didn't end with a pending notification", error)]
        except Exception as error:
            raise self._end_login(
                LoginStage.ENDED, self.failure("the wait ended the login", error)
            ) from error
        raise self._approved()

    async def _ask_for_text(self) -> list[str]:
        """Ask for a text, once a run, and return what went wrong if a code may still come."""
        client = self._open_client()
        self._login_stage = LoginStage.TEXT_ASKED_FOR
        try:
            if await client.request_sms_code():
                return []
        except (TwoFactorRequiredError, BrowserError) as error:
            return [self.failure("asking for a text failed", error)]
        except Exception as error:
            raise self._end_login(
                LoginStage.ENDED, self.failure("asking for a text ended the login", error)
            ) from error
        try:
            await client.confirm_2fa()
        except Exception as error:
            raise self._end_login(
                LoginStage.ENDED,
                self.failure("the notification was approved, but the login didn't finish", error),
            ) from error
        raise self._approved()

    async def reject_then_accept_code(self) -> None:
        """Submit the operator's code with one digit changed, then as it is (#204)."""
        await self._log_in()
        problems: list[str] = []
        if self._login_stage is LoginStage.WANTS_SECOND_FACTOR:
            problems += await self._ask_for_text()

        changed_was_sent = False
        for _ in range(2):
            code = await self._typed_code()
            if not (code.isascii() and code.isdigit()):
                continue
            if not changed_was_sent:
                changed_was_sent = True
                problems += await self._submit_changed(code)
            if await self._submit(code, problems):
                break
        else:
            raise self._end_login(LoginStage.ENDED, "no right code was typed, asked for twice")

        if not self._open_client().is_authenticated:
            raise self._end_login(LoginStage.ENDED, "the code was taken without a login")
        self._login_stage = LoginStage.LOGGED_IN
        if problems:
            raise CheckFailedError("; ".join(problems))

    async def _typed_code(self) -> str:
        try:
            code = (await self._ask_code(CODE_PROMPT)).strip()
        except Exception as error:
            raise self._end_login(
                LoginStage.ENDED, self.failure("the code couldn't be read", error)
            ) from error
        self.report.private.add(code)
        return code

    async def _submit_changed(self, code: str) -> list[str]:
        changed = with_last_digit_changed(code)
        self.report.private.add(changed)
        try:
            await self._open_client().submit_2fa(changed)
        except TwoFactorCodeRejectedError:
            return []
        except (TwoFactorRequiredError, BrowserError) as error:
            return [self.failure("the wrong code wasn't rejected", error)]
        except Exception as error:
            raise self._end_login(
                LoginStage.ENDED, self.failure("the wrong code ended the login", error)
            ) from error
        raise self._end_login(LoginStage.LOGGED_IN, "the code with one digit changed was accepted")

    async def _submit(self, code: str, problems: list[str]) -> bool:
        """Submit the code as typed; return whether Fidelity took it, False if it is wrong.

        A code that gets no answer may have been accepted, so it is submitted once more.
        """
        client = self._open_client()
        try:
            try:
                await client.submit_2fa(code)
            except BrowserTimeoutError as error:
                problems.append(self.failure("the right code got no answer", error))
                await client.submit_2fa(code)
        except TwoFactorCodeRejectedError:
            return False
        except Exception as error:
            raise self._end_login(
                LoginStage.ENDED, self.failure("the right code didn't log in", error)
            ) from error
        return True

    # --- The session every other check uses ---

    async def session(self) -> FidelityAsyncClient:
        """Return the logged-in client: this run's login, or else the saved session.

        Raises:
            CheckFailedError: If there is neither. The saved session is tried once a run.
        """
        client = self._open_client()
        if client.is_authenticated:
            return client
        if self._why_no_session is None:
            self._why_no_session = await self._restore(client)
            if client.is_authenticated:
                return client
        raise CheckFailedError(self._why_no_session)

    async def _restore(self, client: FidelityAsyncClient) -> str:
        """Restore the saved session, and return why there is none if it is missing later."""
        try:
            if await client.load_session():
                return "the session ended during the run"
        except Exception as error:
            return self.failure("the saved session couldn't be restored", error)
        return "there is no saved session that Fidelity accepts: run #203 and #204 first"

    # --- The deliberate failed login (#146, #205) ---

    async def wrong_password_login(self) -> Exception | None:
        """Log in with a wrong password on the open client, once a run.

        Returns:
            What the login raised, or None if it went through.
        """
        if not self._wrong_login_made:
            credentials = self.inputs.credentials
            if credentials is None:
                raise CheckFailedError("no credentials in the environment")
            client = await self.session()
            self._wrong_login_made = True
            try:
                await client.login(credentials.username, WRONG_PASSWORD)
            except Exception as error:
                self._wrong_login_error = error
        return self._wrong_login_error

    @property
    def is_logged_in(self) -> bool:
        """Whether the run's client is logged in now."""
        return self._client is not None and self._client.is_authenticated

    # --- Accounts ---

    async def accounts(self) -> list[Account]:
        """Return the accounts with their positions, read once a run."""
        if self._accounts is None:
            client = await self.session()
            accounts = await client.get_accounts()
            for account in accounts:
                self.learn_account(account.account_number, account.account_name)
                for position in account.positions or []:
                    self.learn_account(position.account_number, position.account_name)
            self._accounts = accounts
        return self._accounts

    def learn_account(self, number: str, name: str) -> None:
        """Keep an account's number and name out of every later line."""
        self.report.private.add(number, same_form(number), name)

    async def ticket_account(self) -> str:
        """Return the account the ticket checks use."""
        if self.inputs.account is not None:
            return await self._listed(self.inputs.account)
        for account in await self.accounts():
            if account.positions is not None:
                return same_form(account.account_number)
        raise CheckFailedError("no account has positions that were read")

    async def preview_account(self) -> str:
        """Return the account that can trade. Without one, the preview check doesn't run."""
        if self.inputs.trading_account is None:
            pytest.skip("no account that can trade was given")
        return await self._listed(self.inputs.trading_account)

    async def _listed(self, given: str) -> str:
        if same_form(given) not in {
            same_form(account.account_number) for account in await self.accounts()
        }:
            raise CheckFailedError("the account given is not among those get_accounts() lists")
        return same_form(given)

    # --- Orders ---

    def build_order(
        self,
        account_number: str,
        *,
        symbol: str = SYMBOL,
        quantity: Decimal | None = None,
        limit_price: Decimal | None = None,
    ) -> Order:
        """Build a buy order that stops at the preview: a limit order if it has a price.

        Every order of the suite is built here.
        """
        return Order(
            account_number=account_number,
            symbol=symbol,
            quantity=Decimal(1) if quantity is None else quantity,
            action=OrderAction.BUY,
            order_type=OrderType.MARKET if limit_price is None else OrderType.LIMIT,
            limit_price=limit_price,
            dry=True,
        )

    async def base_price(self) -> int:
        """Return the stock's price in whole dollars, read once a run.

        A price far from the market could be refused for that alone.
        """
        if self._base_price is None:
            price = int(await (await self.session()).get_current_price(SYMBOL))
            if price < 1:
                raise CheckFailedError("the stock is quoted under $1")
            self._base_price = price
        return self._base_price

    async def decimals_named_in_refusal(self, order: Order, field: str, decimals: int) -> int:
        """Place an order whose `field` has too many decimals; return how many are allowed.

        Raises:
            CheckFailedError: If the order isn't refused, or the refusal doesn't name a
                smaller number of decimals.
        """
        what = f"a {field} with {decimals} decimals"
        client = await self.session()
        try:
            await client.place_order(order)
        except ValidationError as refusal:
            named = NAMED_DECIMALS.search(refusal.message)
            if named is None:
                raise CheckFailedError(
                    self.failure(f"the refusal of {what} names no number of decimals", refusal)
                ) from refusal
            if int(named[1]) >= decimals:
                raise CheckFailedError(f"the refusal of {what} allows as many") from refusal
            return int(named[1])
        raise CheckFailedError(f"{what} wasn't refused")

    async def price_decimals(self, account_number: str) -> int:
        """Return how many decimals the ticket takes in a limit price, read once a run."""
        if self._price_decimals is None:
            price = amount(await self.base_price(), len(DECIMALS))
            self._price_decimals = await self.decimals_named_in_refusal(
                self.build_order(account_number, limit_price=price), "limit price", len(DECIMALS)
            )
        return self._price_decimals

    # --- Previews, each made once a run and read by several checks ---

    async def preview_limit_order(self, account_number: str) -> None:
        """Preview one share at a price with all the decimals the ticket takes."""

        async def build() -> Order:
            decimals = await self.price_decimals(account_number)
            price = amount(await self.base_price(), decimals)
            return self.build_order(account_number, limit_price=price)

        await self._preview("limit", build)

    async def preview_market_order(self, account_number: str) -> None:
        """Preview a market order for one and a half shares."""

        async def build() -> Order:
            return self.build_order(account_number, quantity=Decimal("1.5"))

        await self._preview("market", build)

    async def _preview(self, kind: str, build: Callable[[], Awaitable[Order]]) -> None:
        """Preview an order, or raise again what its only preview raised."""
        if kind not in self._previews:
            client = await self.session()
            self._previews[kind] = None
            try:
                result = await client.place_order(await build())
                if result.outcome is not OrderOutcome.PREVIEWED:
                    raise CheckFailedError(f"the {kind} order ended otherwise than previewed")
            except Exception as error:
                self._previews[kind] = error
        error = self._previews[kind]
        if error is not None:
            raise error
