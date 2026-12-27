"""The trade ticket up to its preview: its URLs, account list, quote and order fields.

Fidelity serves one of two tickets. The names starting with OLD_ are for the one with
dropdowns. The ACTION_, ORDER_TYPE_ and LIMIT_PRICE_ names and QUANTITY_CONTAINER are for the
one with segmented controls. All others are for both.
"""

import re

from pyfidelity._pages.session import BASE_URL

TRADE_URL = f"{BASE_URL}/ftgw/digital/trade-equity/index/orderEntry"
# Endpoints the trade ticket calls
TRADE_CONTAINER_URL = f"{BASE_URL}/ftgw/digital/trade-equity/container"
TRADE_QUOTE_URL = f"{BASE_URL}/ftgw/digital/trade-equity/getquote"

ACCOUNT_DROPDOWN = "#eq-ticket-account-label"
ACCOUNT_OPTIONS = '[role="option"] >> visible=true'
SELECTED_ACCOUNT = '[data-testid="selected-account"]'

SYMBOL_INPUT = "#eq-ticket-dest-symbol"
# The account options have the --result class too, but no symbol inside.
SUGGESTED_SYMBOLS = ".eq-ticket__type-ahead--result .eq-ticket__type-ahead--symbol >> visible=true"
# Names whatever symbol was entered, an unknown one included
SYMBOL_STATUS = "#symbolSearch"
SYMBOL_NOT_FOUND = '.eq-ticket__quote--error-container:has-text("Symbol Not Found")'
QUOTE_PANEL = "#quote-panel"
LAST_PRICE = "//span[@class='last-price']"

ACTION_BUY = 'label[for="buy-segment"]'
ACTION_SELL = 'label[for="sell-segment"]'
QUANTITY_CONTAINER = ".eqt-quantity__container"
QUANTITY_INPUT = "#eqt-shared-quantity"
ORDER_TYPE_MARKET = 'label[for="market-yes-segment"]'
ORDER_TYPE_LIMIT = 'label[for="market-no-segment"]'
LIMIT_PRICE_CONTAINER = "#limit-price"
LIMIT_PRICE_INPUT = "#eqt-ordsel-limit-price-field"
DECIMALS_MESSAGE = "text=/decimal places? or fewer/ >> visible=true"

OLD_ACTION_DROPDOWN = ".eq-ticket-action-label"
OLD_ACTION_OPTIONS = '[role="listbox"][aria-label="Action"] [role="option"] >> visible=true'
OLD_SELECTED_ACTION = "#selected-dropdown-itemaction"
OLD_QUANTITY_CONTAINER = "#eqt-mts-stock-quatity"
OLD_ORDER_TYPE_DROPDOWN = "#dest-dropdownlist-button-ordertype"
OLD_ORDER_TYPE_OPTIONS = '[role="listbox"][aria-label="Order type"] [role="option"] >> visible=true'
OLD_SELECTED_ORDER_TYPE = "#selected-dropdown-itemordertype"
OLD_LIMIT_PRICE_LABEL = 'label[for="eqt-mts-limit-price"]'
OLD_LIMIT_PRICE_INPUT = "#eqt-mts-limit-price"

TIME_IN_FORCE_DROPDOWN = "#dest-dropdownlist-button-timeinforce"
TIME_IN_FORCE_OPTIONS = (
    '[role="listbox"][aria-label="Time in force"] [role="option"] >> visible=true'
)
SELECTED_TIME_IN_FORCE = "#selected-dropdown-itemtimeinforce"
DAY = "Day"

_IN_PARENTHESES = re.compile(r"\(([^()]*)\)")
_SELECTED_SYMBOL = re.compile(r"(\S+) is selected\b")
_DECIMALS = re.compile(r"(\d+) decimal places? or fewer")


def symbol_suggestion(symbol: str) -> str:
    """Return the selector of the suggestion for exactly `symbol`, given in any case."""
    return f'.eq-ticket__type-ahead--result:has(.eq-ticket__type-ahead--symbol:text-is("{symbol.upper()}"))'


def nth_match(selector: str, index: int) -> str:
    """Return the selector of one of `selector`'s matches, counted from 0."""
    return f"{selector} >> nth={index}"


def account_number_in(text: str) -> str | None:
    """Return the account number in an account's text, which its last parentheses hold.

    >>> account_number_in("Savings 11112222 (Z00-000000)")
    'Z00000000'

    Returns:
        The number without dashes and spaces, or None if the text has no parentheses.
    """
    numbers = _IN_PARENTHESES.findall(text)
    return numbers[-1].replace("-", "").replace(" ", "").upper() if numbers else None


def selected_symbol_in(text: str) -> str | None:
    """Return the symbol that SYMBOL_STATUS's text says is selected.

    >>> selected_symbol_in("NOK is selected. Press arrow down")
    'NOK'

    Returns:
        The symbol in upper case, or None if the text says none is selected.
    """
    selected = _SELECTED_SYMBOL.match(text)
    return selected[1].upper() if selected else None


def decimals_in(text: str) -> int | None:
    """Return how many decimals DECIMALS_MESSAGE's text allows.

    >>> decimals_in("Enter a price with 2 decimal places or fewer")
    2

    Returns:
        The number, or None if the text names none.
    """
    allowed = _DECIMALS.search(text)
    return int(allowed[1]) if allowed else None
