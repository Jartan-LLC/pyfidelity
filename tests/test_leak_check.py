"""The leak check: no log record and no exception of any public call holds a private value.

It plants synthetic account numbers, amounts, names, credentials, 2FA codes and session
content wherever a page, a response, a file or an argument can carry them, brings every public
call to success and to each failure, and searches every record and exception that comes out.

A new public call, or a new class in a Raises section or the error guide, needs a case: see
tests/leak_check/cases.py. The cases that run in Camoufox, such as place_order()'s, and the
real-page tests skip when it isn't fetched (`python -m camoufox fetch`).
"""

import asyncio
import builtins
import html
import inspect
import json
import logging
import pkgutil
import re
from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.parse import quote, quote_plus

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page, Route
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

import pyfidelity
from pyfidelity import (
    AccountError,
    AccountPageChangedError,
    BrowserError,
    BrowserTimeoutError,
    FidelityAPIError,
    FidelityAsyncClient,
    Order,
    TradingError,
)
from pyfidelity._core._ticket_entry import _TicketPage
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._pages import accounts
from tests.leak_check import planted
from tests.leak_check.cases import (
    CASES,
    LOAD,
    PLACE,
    POSITIONS,
    SIMPLE,
    VALIDATE,
    Case,
    Fault,
    LeakCheck,
    Stage,
    missing_cases,
)
from tests.leak_check.fakes import FAILURES, Operations, SharedBrowser
from tests.leak_check.inspector import (
    Finding,
    Record,
    captured_records,
    search_raised,
    search_returned,
)
from tests.leak_check.planted import Kind, kinds_in
from tests.test_exception_docs import ERROR_GUIDE, EXPORTED, table_rows

pytestmark = pytest.mark.unit

SNAPSHOT = Path(__file__).with_name("public_api")


@pytest.fixture(scope="module")
def check() -> Generator[LeakCheck]:
    leak_check = LeakCheck()
    try:
        yield leak_check
    finally:
        leak_check.close()


def case_named(name: str) -> Case:
    (case,) = [case for case in CASES if str(case) == name]
    return case


# --- The check ---


@pytest.mark.parametrize("case", CASES, ids=str)
def test_nothing_private_comes_out(check: LeakCheck, case: Case):
    assert check.result(case).failures() == []


# --- What must have a case ---


def raises_section(doc: str) -> str:
    """The Raises section of a docstring, or ""."""
    section = re.search(r"^Raises:\n((?:    .*\n?|\n)+)", doc, re.MULTILINE)
    return section[1] if section else ""


def named_class(name: str) -> type[BaseException]:
    """The exception class of pyfidelity's or Python's that a Raises section names."""
    if "." in name:
        found = pkgutil.resolve_name(name)
    else:
        found = getattr(pyfidelity, name, None) or getattr(builtins, name, None)
    assert inspect.isclass(found), f"{name} is no class"
    assert issubclass(found, BaseException), f"{name} is no exception"
    return found


def classes_named(doc: str) -> frozenset[type[BaseException]]:
    """The classes a docstring's Raises section names, in its entries and in their texts."""
    section = raises_section(doc)
    names = re.findall(r"^    ([^\s:]+):", section, re.MULTILINE)
    names += re.findall(r"\b(?:\w+\.)*\w+Error\b", section)
    return frozenset(map(named_class, names))


def doc_of(call: str) -> str:
    """The docstring that holds a call's Raises section: for a constructor, its class's."""
    found: Any = pyfidelity
    for name in call.removeprefix("pyfidelity.").removesuffix(".__init__").split("."):
        found = getattr(found, name)
    return inspect.getdoc(found) or ""


def calls_in(snapshot: dict[str, str]) -> set[str]:
    """The public functions, methods and constructors that callers call, by snapshot file."""
    calls: set[str] = set()
    for file, text in snapshot.items():
        for line in text.splitlines():
            if call := re.match(r"(?:async )?([\w.]+)\(", line):
                calls.add(call[1])
            elif line.endswith(" class Order"):  # a dataclass, whose __init__ has no line
                calls.add("Order.__init__")
        if file == "exceptions":  # pyfidelity builds them, callers don't
            calls = {call for call in calls if not call.endswith("Error.__init__")}
    return calls


def snapshot() -> dict[str, str]:
    return {file.stem: file.read_text(encoding="utf-8") for file in SNAPSHOT.glob("*.txt")}


def public_calls() -> dict[str, frozenset[type[BaseException]]]:
    return {call: classes_named(doc_of(call)) for call in sorted(calls_in(snapshot()))}


def error_guide() -> dict[str, type[BaseException]]:
    return {name: EXPORTED[name] for name in table_rows(ERROR_GUIDE.read_text(encoding="utf-8"))}


def test_every_call_and_class_has_a_case():
    assert missing_cases(public_calls(), error_guide(), CASES) == []
    assert len({str(case) for case in CASES}) == len(CASES)


def test_the_calls_are_read_from_every_part_of_the_snapshot():
    calls = calls_in(snapshot())

    assert {FidelityAsyncClient.__name__, Order.__name__, "pyfidelity"} == {
        call.partition(".")[0] for call in calls
    }
    assert "FidelityAsyncClient.username" not in calls
    assert calls_in({"client_accounts": "async FidelityAsyncClient.get_news(self) -> str"}) == {
        "FidelityAsyncClient.get_news"
    }


def test_a_call_or_class_without_a_case_is_named():
    calls, guide = public_calls(), error_guide()

    new_call = calls | {"FidelityAsyncClient.get_news": frozenset[type[BaseException]]()}
    assert missing_cases(new_call, guide, CASES) == [
        "FidelityAsyncClient.get_news has no success case"
    ]
    new_class = calls | {SIMPLE: calls[SIMPLE] | {TradingError}}
    assert missing_cases(new_class, guide, CASES) == [
        f"{SIMPLE} has no case that raises TradingError"
    ]
    assert missing_cases(calls, guide | {"NewError": KeyError}, CASES) == [
        "no case raises NewError, which the error guide lists"
    ]


def test_a_removed_case_is_named():
    calls, guide = public_calls(), error_guide()

    def without(*names: str) -> list[str]:
        return missing_cases(calls, guide, tuple(c for c in CASES if str(c) not in names))

    assert without("Order.to_safe_dict: masks the account") == [
        "Order.to_safe_dict has no success case"
    ]
    assert without(f"{PLACE}: the symbol is unknown") == [
        f"{PLACE} has no case that raises SymbolNotFoundError",
        "no case raises SymbolNotFoundError, which the error guide lists",
    ]
    assert without(f"{SIMPLE}: the last evaluate fails") == [
        f"{SIMPLE} has no case whose last evaluate fails (call)"
    ]
    assert without(
        f"{PLACE}: cancelled during the Place Order click",
        f"{PLACE}: cancelled while it waits for the confirmation",
    ) == [f"{PLACE} has no case that raises CancelledError"]
    assert without("FidelityAsyncClient.__init__: refuses a timeout") == [
        "FidelityAsyncClient.__init__ has no case that raises ValidationError"
    ]


def test_an_empty_list_fails():
    calls, guide = public_calls(), error_guide()

    assert "the list of public calls is empty" in missing_cases({}, guide, CASES)
    assert "the list of error guide's rows is empty" in missing_cases(calls, {}, CASES)
    assert "the list of cases is empty" in missing_cases(calls, guide, ())
    without_sections = dict.fromkeys(calls, frozenset[type[BaseException]]())
    assert "the list of Raises sections is empty" in missing_cases(without_sections, guide, CASES)


def test_the_classes_are_read_from_the_raises_section():
    doc = (
        "Do it.\n\nRaises:\n    KeyError: If so; ValueError when\n        not.\n"
        "    asyncio.CancelledError: If cancelled.\n\nNote:\n    TypeError: No.\n"
    )

    assert classes_named(doc) == {KeyError, ValueError, asyncio.CancelledError}
    assert classes_named("Do it.") == set()
    with pytest.raises(AssertionError, match="NoSuchError is no class"):
        classes_named("Do it.\n\nRaises:\n    NoSuchError: Never.\n")


# --- The values ---

ENCODERS: dict[str, Callable[[str], str]] = {
    "plain": str,
    "in a URL's path": quote,
    "in a URL's query": quote_plus,
    "in JSON": json.dumps,
    "in HTML": html.escape,
    "in a repr": repr,
}
VALUES: dict[Kind, tuple[str, ...]] = {
    Kind.ACCOUNT: ("Z40719371", "40719371", "Z40-719371", "9371"),
    Kind.AMOUNT: ("48213.77", "48,213.77", "$48,213.77", "6950.31", "$6,950.31", "$7,384.62"),
    Kind.NAME: (planted.HOLDER_NAME, planted.NICKNAME),
    Kind.LOGIN: (planted.USERNAME, planted.PASSWORD),
    Kind.CODE: (planted.CODE,),
    Kind.SESSION: (planted.COOKIE, planted.FINGERPRINT, planted.TOKEN),
}
IN_ANY_LETTER_CASE = (Kind.NAME, Kind.LOGIN)


@pytest.mark.parametrize("encode", ENCODERS.values(), ids=list(ENCODERS))
@pytest.mark.parametrize(
    ("kind", "value"), [(kind, value) for kind, values in VALUES.items() for value in values]
)
def test_a_value_is_found_in_every_form(kind: Kind, value: str, encode: Callable[[str], str]):
    text = encode(f"<it is {value} here>")

    assert kinds_in(text) == {kind}
    if kind in IN_ANY_LETTER_CASE:
        assert kinds_in(text.upper()) == kinds_in(text.lower()) == {kind}


@pytest.mark.parametrize("encode", ENCODERS.values(), ids=list(ENCODERS))
def test_no_form_relies_on_the_core_of_its_value(encode: Callable[[str], str]):
    # A core is found in most encodings, which would hide that a form was lost.
    for kind, values in planted.WRITTEN.items():
        for value in values:
            encoded = encode(f"<{value}>").partition(encode("<").strip("\"'"))[2]
            whole = encoded.rpartition(encode(">").strip("\"'"))[0]
            assert whole.casefold() in planted._FORMS[kind]


def test_every_kind_has_a_form_tested():
    assert VALUES.keys() == set(Kind) == planted.WRITTEN.keys()


def test_a_name_in_a_csv_cell_is_found():
    assert planted.HOLDER_NAME not in planted.CSV_ROW
    assert kinds_in(planted.CSV_ROW) == {Kind.ACCOUNT, Kind.AMOUNT, Kind.NAME}


@pytest.mark.parametrize(
    "text",
    [
        planted.MASKED_ACCOUNT,
        f"Account {planted.MASKED_ACCOUNT}.",
        repr({"account_suffix": planted.MASKED_ACCOUNT}),
        quote(planted.MASKED_ACCOUNT),
        '  File "/src/some.py", line 9371, in place_order\n    return 1\n',
        "it took 0.9371 s, 9371.25 in all, for 193719 and 93715",
    ],
)
def test_only_the_masked_account_passes(text: str):
    assert kinds_in(text) == set()


@pytest.mark.parametrize(
    "text",
    [
        "Account 9371",
        "Account 9371.",
        "**9371",
        "****9371",
        "account=9371&x=1",
        "account%3D9371",
        "***40719371",
        'line 9371 of the file, not of a "File"',
    ],
)
def test_another_form_of_the_account_does_not_pass(text: str):
    assert kinds_in(text) == {Kind.ACCOUNT}


# --- The search of a record ---

ELSEWHERE = logging.getLogger("elsewhere.leak_check")


def kinds_by_place(findings: frozenset[Finding]) -> dict[str, set[Kind]]:
    places: dict[str, set[Kind]] = {}
    for finding in findings:
        places.setdefault(finding.place, set()).add(finding.kind)
    return places


def places_of(record: Record) -> set[str]:
    return set(kinds_by_place(record.findings))


@contextmanager
def one_record() -> Generator[list[Record]]:
    with captured_records() as records:
        yield records
    assert len(records) == 1


@pytest.mark.parametrize(
    ("log", "places"),
    [
        pytest.param(
            lambda: ELSEWHERE.debug(f"It is {planted.CODE}"),
            {"message a text built before logging"},
            id="message",
        ),
        pytest.param(
            lambda: ELSEWHERE.debug("It is %s", planted.CODE),
            {'message "It is %s"', 'argument of "It is %s"'},
            id="argument",
        ),
        pytest.param(
            lambda: ELSEWHERE.debug("It is %(length)d long", {"length": 1, "it": planted.CODE}),
            {'argument of "It is %(length)d long"'},
            id="argument-not-printed",
        ),
        pytest.param(
            lambda: ELSEWHERE.debug("It", extra={"code": planted.CODE}), {"extra"}, id="extra"
        ),
        pytest.param(
            lambda: ELSEWHERE.debug("It", extra={"context": {"a": [{"b": (planted.CODE,)}]}}),
            {"extra"},
            id="nested-extra",
        ),
    ],
)
def test_a_value_is_found_in_each_part_of_a_record(log: Callable[[], None], places: set[str]):
    with one_record() as records:
        log()

    assert places_of(records[0]) == places


def test_a_value_is_found_in_each_part_of_a_traceback():
    def fail() -> None:
        try:
            raise PlaywrightError(planted.CODE)
        except PlaywrightError as e:
            raise AccountError(f"It is {planted.CASH}") from e

    with one_record() as records:
        try:
            fail()
        except AccountError:
            ELSEWHERE.exception("It failed")

    assert kinds_by_place(records[0].findings) == {
        "traceback: text of a Playwright error": {Kind.CODE},
        "traceback: text of a AccountError": {Kind.AMOUNT},
    }


def test_a_value_is_found_in_the_rest_of_a_traceback():
    with one_record() as records:
        try:
            # The traceback indents the second line, so the text isn't in it as it stands.
            raise ExceptionGroup("Two", [AccountError(f"It is\n{planted.CODE}")])
        except ExceptionGroup:
            ELSEWHERE.exception("It failed")

    assert kinds_by_place(records[0].findings) == {"traceback": {Kind.CODE}}


@pytest.mark.parametrize("attributes", [{"propagate": False}, {"disabled": True}], ids=str)
def test_a_logger_that_reaches_no_handler_is_searched(
    monkeypatch: pytest.MonkeyPatch, attributes: dict[str, bool]
):
    for name, value in attributes.items():
        monkeypatch.setattr(ELSEWHERE, name, value)
    monkeypatch.setattr(ELSEWHERE, "level", logging.CRITICAL)

    with one_record() as records:
        ELSEWHERE.debug("It is %s", planted.CODE)

    assert places_of(records[0])


def test_a_record_is_searched_when_it_is_logged():
    error = PlaywrightError(planted.CODE)

    with one_record() as records:
        try:
            raise error
        except PlaywrightError:
            ELSEWHERE.exception("It failed")
        error.args = ("cleaned",)
        error._message = "cleaned"  # pyright: ignore[reportAttributeAccessIssue] -- Playwright's own text

    assert kinds_in(str(error)) == set()
    assert places_of(records[0]) == {"traceback: text of a Playwright error"}


# --- The search of an exception ---


class SlottedError(Exception):
    __slots__ = ("kept",)

    def __init__(self, kept: object):
        super().__init__("It failed")
        self.kept = kept


class QuietError(Exception):
    """Shows its argument in `args` alone."""

    def __str__(self) -> str:
        return ""

    def __repr__(self) -> str:
        return ""


class UnreadableError(Exception):
    def __init__(self, kept: object):
        super().__init__("It failed")
        self.kept = kept

    def __repr__(self) -> str:
        raise RuntimeError("no repr")

    @property
    def broken(self) -> object:
        raise RuntimeError("no value")


class OnlyIn(Exception):  # noqa: N818 -- it stands for the part it shows
    def __init__(self, part: str):
        super().__init__("It failed")
        self.part = part

    def __str__(self) -> str:
        return planted.CODE if self.part == "str" else ""

    def __repr__(self) -> str:
        return planted.CODE if self.part == "repr" else ""


def with_note() -> Exception:
    error = ValueError("It failed")
    error.add_note(f"It is {planted.CODE}")
    return error


def undecodable() -> Exception:
    error = UnicodeDecodeError("utf-8", planted.CODE.encode() + b"\xff", 8, 9, "no")
    error.args = ()
    return error


@pytest.mark.parametrize(
    ("error", "places"),
    [
        (OnlyIn("str"), {"raised OnlyIn: str()"}),
        (OnlyIn("repr"), {"raised OnlyIn: repr()"}),
        (QuietError(planted.CODE), {"raised QuietError: args"}),
        (with_note(), {"raised ValueError: __notes__"}),
        (BrowserError("It", context={"a": planted.CODE}), {"raised BrowserError: context"}),
        (SlottedError(planted.CODE), {"raised SlottedError: kept"}),
        (SlottedError({"a": [(planted.CODE,)]}), {"raised SlottedError: kept"}),
        (SlottedError({planted.CODE: 1}), {"raised SlottedError: kept"}),
        (SlottedError(Path(planted.CODE)), {"raised SlottedError: kept"}),
        (UnreadableError(planted.CODE), {"raised UnreadableError: kept"}),
        (undecodable(), {"raised UnicodeDecodeError: object"}),
    ],
    ids=lambda value: type(value).__name__ if isinstance(value, Exception) else "",
)
def test_a_value_is_found_in_each_part_of_an_exception(error: Exception, places: set[str]):
    assert kinds_by_place(search_raised(error)) == {place: {Kind.CODE} for place in places}


def linked_by_cause(inner: Exception) -> Exception:
    outer = ValueError("It failed")
    outer.__cause__ = inner
    return outer


def linked_by_context(inner: Exception) -> Exception:
    outer = ValueError("It failed")
    outer.__context__ = inner
    return outer


def linked_by_suppressed_context(inner: Exception) -> Exception:
    outer = linked_by_context(inner)
    outer.__suppress_context__ = True
    return outer


def linked_twice(inner: Exception) -> Exception:
    return linked_by_cause(linked_by_context(inner))


def grouped(inner: Exception) -> Exception:
    return ExceptionGroup("Two", [KeyError(), inner])


@pytest.mark.parametrize(
    "link",
    [
        linked_by_cause,
        linked_by_context,
        linked_by_suppressed_context,
        grouped,
        linked_twice,
        SlottedError,
    ],
    ids=["cause", "context", "suppressed-context", "group", "two-links", "attribute"],
)
def test_a_value_is_found_in_every_linked_exception(link: Callable[[Exception], Exception]):
    findings = search_raised(link(QuietError(planted.CODE)))

    assert kinds_by_place(findings) == {"raised QuietError: args": {Kind.CODE}}


def test_a_loop_of_links_ends():
    first, second = ValueError("first"), QuietError(planted.CODE)
    first.__context__, second.__context__ = second, first

    assert kinds_by_place(search_raised(first)) == {"raised QuietError: args": {Kind.CODE}}


def test_only_the_exceptions_in_a_returned_value_are_searched():
    account = pyfidelity.Account(
        account_number=planted.ACCOUNT,
        account_name=planted.HOLDER_NAME,
        total_value=None,
        cash_available_to_withdraw=None,
        balance_errors={"total_value": AccountError("It", context={"a": planted.CODE})},
    )

    assert kinds_by_place(search_returned([account])) == {
        "returned AccountError: context": {Kind.CODE}
    }
    assert search_returned(planted.ACCOUNT) == set()


# --- The check can fail ---

READS_ACCOUNTS = f"{SIMPLE}: lists the accounts"


def leaks(case: Case, *found: str) -> list[str]:
    return [f"{case}: leaks a {finding}" for finding in found]


def without_source(failures: list[str]) -> list[str]:
    return sorted(re.sub(r" \[.*\]$", "", failure) for failure in failures)


def test_a_leaking_record_in_library_code_fails_its_case(check: LeakCheck):
    case = case_named(READS_ACCOUNTS)
    library_logger = logging.getLogger("pyfidelity._core.accounts")

    def leaking(_account: object) -> None:
        library_logger.debug("The balance is %s", planted.BALANCE)

    with patch("pyfidelity._core.accounts._balances_as_of", leaking):
        failures = check.run(case).failures()

    assert check.run(case).failures() == []
    assert without_source(failures) == leaks(
        case,
        'amount in argument of "The balance is %s"',
        'amount in message "The balance is %s"',
    )


def test_a_leaking_exception_in_library_code_fails_its_case(check: LeakCheck):
    case = case_named(f"{SIMPLE}: the response isn't JSON")

    def leaking(*_: object, **__: object) -> None:
        raise AccountError(f"It is {planted.BALANCE}")

    with patch("pyfidelity._core._page_fetch.read_json", leaking):
        failures = check.run(case).failures()

    assert check.run(case).failures() == []
    assert without_source(failures) == leaks(
        case,
        "amount in raised AccountError: args",
        "amount in raised AccountError: message",
        "amount in raised AccountError: repr()",
        "amount in raised AccountError: str()",
        "amount in traceback: text of a AccountError",
    )


def test_a_leaking_exception_in_a_result_fails_its_case(check: LeakCheck):
    case = case_named(f"{SIMPLE}: returns the error of a balance that isn't an amount")

    def leaking(*_: object, **__: object) -> AccountPageChangedError:
        return AccountPageChangedError("It failed", context={"found": planted.BALANCE})

    with patch("pyfidelity._core.accounts._unreadable_balance", leaking):
        failures = check.run(case).failures()

    assert check.run(case).failures() == []
    assert without_source(failures) == leaks(
        case, "amount in returned AccountPageChangedError: context"
    )


UNDECODABLE_POSITIONS = f"{POSITIONS}: the file isn't UTF-8"


def without_cleaning() -> Any:
    """Make the boundary decorators let foreign exceptions out as they are."""
    return patch("pyfidelity._utils.exception_handlers._clean")


def fails_on_a_page(case: Case) -> bool:
    """Whether a step fails once a page is loaded, and the library doesn't keep quiet on it."""
    quiet = case.call == PLACE and case.raises is None  # the look for the confirmation number
    return bool(case.fault and not case.fault.cancels and case.fault.kind != "start") and not quiet


@pytest.mark.parametrize("case", [c for c in CASES if fails_on_a_page(c)], ids=str)
def test_an_uncleaned_error_of_a_failing_step_fails_its_case(check: LeakCheck, case: Case):
    with without_cleaning():
        failures = check.run(case).failures()

    assert any("in traceback: text of a Playwright error" in failure for failure in failures)
    # A call that goes on after the failure has only logged it.
    assert case.raises is None or any(
        "in raised Playwright error: str()" in failure for failure in failures
    )


def test_an_uncleaned_decode_error_fails_its_case(check: LeakCheck):
    with without_cleaning():
        failures = check.run(case_named(UNDECODABLE_POSITIONS)).failures()

    assert any("in raised UnicodeDecodeError: object" in failure for failure in failures)


def problems_of(check: LeakCheck, name: str, **changes: Any) -> list[str]:
    return check.run(replace(case_named(name), **changes)).problems


def never_holds(_stage: Stage, _value: object) -> bool:
    return False


STILL_LOGGED_IN = f"{VALIDATE}: still logged in"


def test_a_case_that_saw_nothing_fails(check: LeakCheck):
    assert problems_of(check, STILL_LOGGED_IN) == []
    assert problems_of(check, STILL_LOGGED_IN, looked_at=("positions file",)) == [
        "the library never used the positions file"
    ]
    assert problems_of(check, STILL_LOGGED_IN, looked_at=()) == ["names nothing that it planted"]


def test_a_case_whose_own_record_is_not_captured_fails(check: LeakCheck):
    @contextmanager
    def deaf() -> Generator[list[Record]]:
        yield []

    with patch("tests.leak_check.cases.captured_records", deaf):
        problems = problems_of(check, STILL_LOGGED_IN)

    assert problems == ["the capture missed the record that the case logged itself"]


def test_a_case_with_another_outcome_fails(check: LeakCheck):
    not_a_file = f"{LOAD}: the file isn't JSON"

    assert problems_of(check, STILL_LOGGED_IN, raises=BrowserError) == [
        "raised nothing, not BrowserError"
    ]
    assert problems_of(check, STILL_LOGGED_IN, holds=never_holds) == [
        "gave another result than the case expects"
    ]
    # The base class is another one too.
    assert problems_of(check, not_a_file, raises=FidelityAPIError) == [
        "raised SessionStateError, not FidelityAPIError"
    ]
    assert problems_of(check, not_a_file, raises=None) == ["raised SessionStateError, not nothing"]
    assert problems_of(check, not_a_file, cause=UnicodeDecodeError) == [
        "has the cause JSONDecodeError, not UnicodeDecodeError"
    ]


def test_a_step_that_is_not_declared_or_never_comes_fails(check: LeakCheck):
    case = case_named(STILL_LOGGED_IN)
    assert case.uses

    assert problems_of(check, STILL_LOGGED_IN, uses=case.uses - {("call", "wait")}) == [
        "uses navigate (call), read (call), wait (call), but declares navigate (call), read (call)"
    ]
    assert problems_of(check, STILL_LOGGED_IN, fault=Fault(case, "download", "first")) == [
        "the step that should go wrong never came"
    ]


def test_an_operation_the_check_does_not_know_fails(check: LeakCheck):
    async def on_a_fake(stage: Stage) -> None:
        await stage.client._browser.get_page_content()

    async def on_a_page(stage: Stage) -> None:
        page = stage.client._browser.page
        assert page
        await page.title()

    lacking = problems_of(check, STILL_LOGGED_IN, run=on_a_fake, looked_at=(), proof="x")
    assert "used FakePage.content, which the fake lacks" in lacking
    live = f"{PLACE}: previews a dry order"
    unknown = problems_of(check, live, run=on_a_page, looked_at=(), proof="x", holds=None)
    assert unknown == ["used title(), which has no kind of operation"]


def test_the_last_read_is_found_however_often_the_library_polled():
    def run(operations: Operations, *, polls: int) -> None:
        for name in ("click", *["is_visible"] * polls, "evaluate_all", *["is_visible"] * 2):
            operations.before(name, ())

    successful = Operations()
    run(successful, polls=3)
    for polls in (1, 3, 5):
        failing = Operations(failing=successful.last["call", "read"])

        with pytest.raises(PlaywrightError):
            run(failing, polls=polls)

        assert failing.uses["call", "read"] == polls + 2


def test_a_ticket_that_polls_more_fails_at_its_last_read_too(check: LeakCheck):
    base = check.result(case_named(f"{PLACE}: places a live order")).operations
    until = _TicketPage.until

    async def polling_more(page: _TicketPage, read: Callable[[], Any], wait_ms: float) -> Any:
        for _ in range(3):
            await read()
        return await until(page, read, wait_ms)

    with patch.object(_TicketPage, "until", polling_more):
        result = check.run(case_named(f"{PLACE}: the last read fails"))

    assert result.failures() == []
    assert result.operations.uses["call", "read"] > base.uses["call", "read"]


def test_a_failed_start_that_quotes_the_session_file_fails(check: LeakCheck):
    refused = case_named(f"{LOAD}: Playwright refuses a cookie of the file")

    async def quoting(*_: object, **__: object) -> None:
        raise PlaywrightError(f"Browser.new_context: {planted.COOKIE}")

    with patch.object(SharedBrowser, "new_context", quoting):
        # The fake's label is set where the cookie is handed over, which this replaces.
        failures = check.run(replace(refused, looked_at=(), proof="x")).failures()
    with patch.dict(FAILURES, start=PlaywrightError(f"Launch: {planted.COOKIE}")):
        launch_failures = check.run(case_named(f"{LOAD}: the first start fails")).failures()

    for found in (failures, launch_failures):
        assert any(f"{Kind.SESSION} in raised Playwright error: str()" in f for f in found)
        assert any(f"{Kind.SESSION} in traceback: text of a Playwright" in f for f in found)


def test_a_cancelled_order_without_its_warning_fails(check: LeakCheck):
    name = f"{PLACE}: cancelled during the Place Order click"

    with patch("pyfidelity._core.trading.logger"):
        assert problems_of(check, name) == [
            "didn't log one WARNING with the order's safe dictionary"
        ]


def test_an_error_that_nobody_read_is_found(check: LeakCheck):
    async def fail_late() -> None:
        await asyncio.sleep(0.05)
        raise ValueError(planted.CODE)

    started: list[str] = []

    async def start_and_forget(_stage: Stage) -> None:
        task = asyncio.create_task(fail_late())
        started.append(task.get_name())
        # Only the garbage collector frees it, as it does a task in a real loop of references.
        held: list[object] = [task]
        held.append(held)

    leaving_a_task = Case("x", "leaves a task", start_and_forget, proof="x")
    leaving_none = Case("x", "leaves none", lambda _: None, proof="x")

    result = check.run(leaving_a_task)

    assert started
    assert result.problems == []
    assert "traceback: text of a ValueError" in {finding.place for finding in result.findings}
    assert check.run(leaving_none).failures() == []


def test_a_task_that_never_ends_fails(check: LeakCheck):
    tasks: list[asyncio.Task[None]] = []

    async def start(_stage: Stage) -> None:
        tasks.append(asyncio.create_task(asyncio.sleep(3600)))

    with patch("tests.leak_check.cases._LEFTOVER_TASKS_SECONDS", 0.05):
        problems = check.run(Case("x", "leaves a task", start, proof="x")).problems

    tasks[0].cancel()
    assert problems == ["a task it started is still running"]


# --- Playwright's own errors ---


FAILING_STEPS: dict[str, Callable[[AsyncBrowserManager], Awaitable[None]]] = {
    "click": lambda browser: browser.click("#covered"),
    "fill": lambda browser: browser.fill("#username", planted.PASSWORD),
}


@pytest.mark.parametrize("step", FAILING_STEPS)
def test_a_failed_step_on_a_real_page_lets_nothing_out(check: LeakCheck, step: str):
    kept = f"Page.{step}: Timeout 500ms exceeded."
    browser = check.camoufox()
    page = browser.page
    assert page is not None
    check.wait_for(page.set_content(planted.QUOTED_PAGE))

    with captured_records() as records, pytest.raises(BrowserTimeoutError) as excinfo:
        check.wait_for(FAILING_STEPS[step](browser))

    assert [record.findings for record in records if record.level == logging.ERROR] == [frozenset()]
    assert all(not record.findings for record in records)
    assert search_raised(excinfo.value) == frozenset()
    cause = excinfo.value.__cause__
    assert isinstance(cause, PlaywrightTimeoutError)
    assert (str(cause), cause.message) == (kept, kept)


def test_an_undecodable_positions_file_lets_nothing_out(check: LeakCheck):
    causes: list[BaseException | None] = []

    async def get_positions(stage: Stage) -> None:
        try:
            await stage.client.get_positions()
        except AccountError as e:
            causes.append(e.__cause__)
            raise

    result = check.run(replace(case_named(UNDECODABLE_POSITIONS), run=get_positions))

    assert result.failures() == []
    (cause,) = causes
    assert isinstance(cause, UnicodeDecodeError)
    # The byte that can't be decoded is the file's last.
    end = len(planted.POSITIONS_FILE)
    assert (cause.reason, cause.start, cause.end) == ("invalid start byte", end, end + 1)


def test_a_failed_look_for_the_download_buttons_logs_its_class(check: LeakCheck):
    is_visible = AsyncBrowserManager.is_visible
    looks: list[str] = []

    async def failing(browser: AsyncBrowserManager, selector: str) -> bool:
        if selector == accounts.AVAILABLE_ACTIONS_BUTTON:
            looks.append(selector)
            raise BrowserError(f"It failed for {planted.USERNAME}")
        return await is_visible(browser, selector)

    with patch.object(AsyncBrowserManager, "is_visible", failing):
        failures = check.run(case_named(f"{POSITIONS}: lists the positions")).failures()

    assert looks
    assert failures == []


async def refuse(route: Route) -> None:
    await route.abort()


QUOTED: dict[str, tuple[str, Callable[[Page], Any]]] = {
    "click": (planted.CLICK_ERROR, lambda page: page.click("#covered", timeout=500)),
    "fill": (
        planted.FILL_ERROR,
        lambda page: page.fill("#username", planted.PASSWORD, timeout=500),
    ),
    "wait": (
        planted.WAIT_ERROR,
        lambda page: page.wait_for_selector("#code", state="hidden", timeout=500),
    ),
    "navigation": (
        planted.NAVIGATION_ERROR,
        lambda page: page.goto(planted.with_query("https://pyfidelity.invalid/")),
    ),
    "script": (
        planted.SCRIPT_ERROR,
        lambda page: page.evaluate(
            "() => { throw new Error(document.documentElement.outerHTML); }"
        ),
    ),
}


@pytest.mark.parametrize("what", QUOTED)
def test_playwright_still_quotes_the_page(check: LeakCheck, what: str):
    injected, fail = QUOTED[what]
    browser = check.camoufox().browser
    assert browser is not None

    async def error_text() -> str:
        context = await browser.new_context()
        try:
            await context.route("**/*", refuse)
            page = await context.new_page()
            await page.set_content(planted.QUOTED_PAGE)
            with pytest.raises(PlaywrightError) as excinfo:
                await fail(page)
            return str(excinfo.value)
        finally:
            await context.close()

    text = check.wait_for(error_text())

    outdated = f"Playwright's text changed: update the injected {what} error in planted.py"
    assert kinds_in(injected), what
    assert kinds_in(text) >= kinds_in(injected), outdated
    claimed = [v for values in planted.WRITTEN.values() for v in values if v in injected]
    assert [value for value in claimed if value not in text] == [], outdated


def test_the_injected_texts_cover_every_kind():
    assert frozenset[Kind]().union(*(kinds_in(text) for text, _ in QUOTED.values())) == set(Kind)
