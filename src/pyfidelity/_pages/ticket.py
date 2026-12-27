"""The trade ticket up to its preview: its URLs, account list, quote and order fields.

Fidelity serves one of two tickets. A name starting with OLD_ is for the one with
dropdowns; the other has segmented controls.
"""

from pyfidelity._pages.session import BASE_URL

TRADE_URL = f"{BASE_URL}/ftgw/digital/trade-equity/index/orderEntry"
# Endpoints the trade ticket calls
TRADE_CONTAINER_URL = f"{BASE_URL}/ftgw/digital/trade-equity/container"
TRADE_QUOTE_URL = f"{BASE_URL}/ftgw/digital/trade-equity/getquote"

ACCOUNT_DROPDOWN = "#eq-ticket-account-label"
ACCOUNT_OPTIONS = '[role="option"] >> visible=true'

SYMBOL_INPUT = "#eq-ticket-dest-symbol"
SYMBOL_AUTOSUGGEST = "#symbol-listbox-autosuggest"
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

OLD_ACTION_DROPDOWN = ".eq-ticket-action-label"
OLD_ACTION_BUY = '[role="option"]:has-text("Buy")'
OLD_ACTION_SELL = '[role="option"]:has-text("Sell")'
OLD_QUANTITY_CONTAINER = "#eqt-mts-stock-quatity"
OLD_ORDER_TYPE_DROPDOWN = "#dest-dropdownlist-button-ordertype"
OLD_LIMIT_ORDER_OPTION = '[role="option"]:has-text("Limit")'
OLD_MARKET_ORDER_OPTION = '[role="option"]:has-text("Market")'
OLD_LIMIT_PRICE_TEXT = "Limit price"
OLD_LIMIT_PRICE_INPUT = "#eqt-mts-limit-price"


def symbol_suggestion(symbol: str) -> str:
    """Return the selector of the suggestion for exactly `symbol`, given in any case."""
    return f'.eq-ticket__type-ahead--result:has(.eq-ticket__type-ahead--symbol:text-is("{symbol.upper()}"))'
