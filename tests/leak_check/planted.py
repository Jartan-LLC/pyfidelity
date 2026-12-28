"""The private values the leak check plants, the forms they are searched in, and the pages,
responses and files that hold them.

All are made up, and unlike any other text the library handles. No call or `raise` in the
check may write one out: a traceback prints source lines, so the line would be a false leak.
"""

import html
import json
import re
from enum import StrEnum
from functools import cache
from urllib.parse import quote, quote_plus, unquote

from pyfidelity._core.accounts import POSITION_CSV_COLUMNS
from pyfidelity._redaction import mask_account


class Kind(StrEnum):
    """What a planted value is."""

    ACCOUNT = "account number"
    AMOUNT = "amount"
    NAME = "holder name or nickname"
    LOGIN = "username or password"
    CODE = "2FA code"
    SESSION = "session content"


ACCOUNT = "Z40719371"
MASKED_ACCOUNT = mask_account(ACCOUNT)
_LAST_FOUR = ACCOUNT[-4:]

BALANCE = "48213.77"
CASH = "6950.31"
POSITION_VALUE = "7384.62"
HOLDER_NAME = 'Quillon "Quill" Vexley'
NICKNAME = "Marrowby & Sons' fund"
USERNAME = "plinthrow_user"
PASSWORD = 'Brindlewax&9 "q'  # noqa: S105 -- made up
# Longer than Fidelity's six digits, which could turn up in a time's microseconds.
CODE = "80461752"
COOKIE = "Tessolark8/+7=="
FINGERPRINT = "Wimblecraft/5.0 (planted)"
TOKEN = "Grendlemoor4/+9="  # noqa: S105 -- made up


def _grouped(amount: str) -> str:
    whole, _, cents = amount.partition(".")
    return f"{int(whole):,}.{cents}"


# Each value as Fidelity may write it, and its core: a run of letters and digits that no
# encoding changes, for an encoding that _encoded() lacks.
WRITTEN: dict[Kind, tuple[str, ...]] = {
    Kind.ACCOUNT: (ACCOUNT, ACCOUNT[1:], f"{ACCOUNT[:3]}-{ACCOUNT[3:]}"),
    Kind.AMOUNT: tuple(
        written
        for amount in (BALANCE, CASH, POSITION_VALUE)
        for written in (amount, _grouped(amount), f"${_grouped(amount)}")
    ),
    Kind.NAME: (HOLDER_NAME, "Vexley", NICKNAME, "Marrowby"),
    Kind.LOGIN: (USERNAME, "plinthrow", PASSWORD, "Brindlewax"),
    Kind.CODE: (CODE,),
    Kind.SESSION: (COOKIE, "Tessolark", FINGERPRINT, "Wimblecraft", TOKEN, "Grendlemoor"),
}


def _encoded(value: str) -> set[str]:
    return {
        value,
        quote(value),
        quote(value, safe=""),
        quote_plus(value),
        json.dumps(value)[1:-1],
        html.escape(value),
        html.escape(value, quote=False),
        repr(value)[1:-1],
    }


_FORMS = {
    kind: tuple({form.casefold() for value in values for form in _encoded(value)})
    for kind, values in WRITTEN.items()
}

# The last four digits as a word of their own, unless masked with exactly three asterisks.
_BARE_LAST_FOUR = re.compile(rf"(?<!(?<!\*)\*\*\*)(?<![\w.]){_LAST_FOUR}(?!\w|\.\d)")
# A traceback's line number can equal the four digits.
_FRAME_LINE_NUMBER = re.compile(r'^(\s*(?:\|\s*)?File ".*", line )\d+', re.MULTILINE)


@cache
def kinds_in(text: str) -> frozenset[Kind]:
    """The kinds of planted value `text` holds, in any form but the masked account."""
    lowered = text.casefold()
    found = {kind for kind, forms in _FORMS.items() if any(form in lowered for form in forms)}
    without_line_numbers = _FRAME_LINE_NUMBER.sub(r"\1", text)
    if any(
        _BARE_LAST_FOUR.search(t) for t in (without_line_numbers, unquote(without_line_numbers))
    ):
        found.add(Kind.ACCOUNT)
    return frozenset(found)


# --- What holds them ---

# Added to every address the browser is on, and to every response's.
QUERY = f"acct={ACCOUNT}&user={quote(USERNAME)}&name={quote(HOLDER_NAME)}"


def with_query(url: str) -> str:
    return f"{url}{'&' if '?' in url else '?'}{QUERY}"


TRANSFER_PAGE = (
    f'<html><head><meta name="csrf-token" content="{TOKEN}"></head>'
    f"<body>{html.escape(HOLDER_NAME)} {ACCOUNT} ${_grouped(BALANCE)}</body></html>"
)
TRANSFER_PAGE_WITHOUT_TOKEN = TRANSFER_PAGE.replace("csrf-token", "other")
TICKET_CONTAINER = f"<script>x = {{CSURF_TOKEN: '{TOKEN}', acct: '{ACCOUNT}'}}</script>"
NOT_JSON = f"<p>{html.escape(HOLDER_NAME)}, {ACCOUNT}: ${_grouped(BALANCE)}</p>"


def account_response(
    *, total: str = BALANCE, detail: str | None = None, details: str | None = None
) -> str:
    """The transfer page's account response, with one account. Each argument is JSON.

    Args:
        total: The account's total value.
        detail: Its balanceDetail, instead of one with both balances.
        details: The whole account list, instead of that account's.
    """
    balances = f'{{"totalAcctVal": {total}, "totalAcctCashToWithdraw": {CASH}, "asOfDateTime": 1798300000}}'
    account = (
        f'{{"acctNum": "{ACCOUNT}", "acctName": {json.dumps(HOLDER_NAME)}, '
        f'"acctNickName": {json.dumps(NICKNAME)}, "balanceDetail": {detail or balances}}}'
    )
    return f'{{"brokerageAcctDetails": {details or f"[{account}]"}}}'


UNREADABLE_BALANCE = json.dumps(f"about ${_grouped(BALANCE)}")


def quote_response(**fields: object) -> str:
    """The quote service's response for NOK.

    A quote names no account, so only a field pyfidelity doesn't read holds one here. The
    error's text and the last price are part of the errors pyfidelity raises.
    """
    quote_fields: dict[str, object] = {
        "STATUS": {"ERROR_CODE": "0"},
        "SYMBOL": "NOK",
        "QUOTE_DATA": {"LAST_PRICE": "9.99"},
        "REQUESTED_BY": f"{USERNAME} {ACCOUNT}",
    }
    return json.dumps(quote_fields | fields)


UNKNOWN_SYMBOL = quote_response(STATUS={"ERROR_CODE": "17", "ERROR_TEXT": "made-up text"})


def _csv_cell(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'


CSV_HEADER = ",".join(_csv_cell(column) for column in POSITION_CSV_COLUMNS)
_ROW = {
    "Account Number": ACCOUNT,
    "Account Name": HOLDER_NAME,
    "Symbol": "NOK",
    "Description": NICKNAME,
    "Quantity": "3",
    "Current Value": f"${_grouped(POSITION_VALUE)}",
    # Unreadable, so it goes to unparsed_fields.
    "Cost Basis Total": f"about {_grouped(CASH)}",
    "Type": "Cash",
}
CSV_ROW = ",".join(_csv_cell(_ROW.get(column, "")) for column in POSITION_CSV_COLUMNS)
POSITIONS_FILE = f"{CSV_HEADER}\n{CSV_ROW}\n".encode()

# As Fidelity's dialog is known to be worded: with an account and an amount, and no name.
ERROR_DIALOG = (
    '<div data-testid="preview-error-modal"><div role="dialog">'
    '<div class="pvd-inline-alert__content">'
    f"(011999) Account {ACCOUNT} has only ${_grouped(CASH)} available to trade"
    "</div></div></div>"
)


# --- Playwright's own errors ---

# A page whose elements Playwright quotes when an operation on them fails.
QUOTED_PAGE = f"""<html><head><meta name="csrf-token" content="{TOKEN}"></head><body>
<button id="covered">Go</button>
<div style="position: fixed; inset: 0">{html.escape(HOLDER_NAME)} {ACCOUNT} ${_grouped(BALANCE)}</div>
<input id="username" disabled value="{USERNAME}">
<input id="code" disabled value="{CODE}">
</body></html>"""

_COVERING = f"<div>{HOLDER_NAME} {ACCOUNT} ${_grouped(BALANCE)}</div> intercepts pointer events"

# What Playwright's error says when an operation fails on a page like that.
# test_playwright_still_quotes_the_page compares them with the real browser's.
NAVIGATION_ERROR = (
    "Page.goto: NS_ERROR_UNKNOWN_HOST\nCall log:\n"
    f'  - navigating to "{with_query("https://pyfidelity.invalid/")}", waiting until "load"\n'
)
CLICK_ERROR = (
    "Page.click: Timeout 500ms exceeded.\nCall log:\n"
    '  - waiting for locator("#covered")\n'
    '    - locator resolved to <button id="covered">Go</button>\n'
    f"  - attempting click action\n    - {_COVERING}\n"
)
FILL_ERROR = (
    "Page.fill: Timeout 500ms exceeded.\nCall log:\n"
    '  - waiting for locator("#username")\n'
    f'    - locator resolved to <input id="username" disabled value="{USERNAME}"/>\n'
    f'    - fill("{PASSWORD}")\n  - attempting fill action\n'
)
WAIT_ERROR = (
    "Page.wait_for_selector: Timeout 500ms exceeded.\nCall log:\n"
    '  - waiting for locator("#code") to be hidden\n'
    f'    - locator resolved to visible <input id="code" disabled value="{CODE}"/>\n'
)
SCRIPT_ERROR = f"Page.evaluate: {QUOTED_PAGE}\n@debugger eval code line 311 > eval:1:12\n"
