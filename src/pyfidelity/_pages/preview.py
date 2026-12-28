"""The order preview: its buttons, warnings and errors, and the confirmation after it."""

PREVIEW_BUTTON = 'button:has-text("Preview order")'
PLACE_ORDER_BUTTON = 'button:has-text("Place order")'
# What is clicked: the first match in the page may be hidden.
VISIBLE_PLACE_ORDER_BUTTON = f"{PLACE_ORDER_BUTTON} >> visible=true"

PREVIEW = "preview >> visible=true"

# The preview's fields, each by the whole text of its label
ACCOUNT_LABEL = "Account"
SYMBOL_LABEL = "Symbol"
ACTION_LABEL = "Action"
QUANTITY_LABEL = "Quantity"
ORDER_TYPE_LABEL = "Order type"
LIMIT_PRICE_LABEL = "Limit price"
TIME_IN_FORCE_LABEL = "Time in force"

# What the fields show
BUY = "Buy"
SELL = "Sell"
MARKET = "Market"
LIMIT = "Limit"
NO_VALUE = "--"

FOREIGN_SETTLEMENT_FEE = ':has-text("foreign settlement fee")'

ACCOUNT_RESTRICTED_ERROR = ':has-text("The account specified in this order is restricted.")'
INSUFFICIENT_FUNDS_ERROR = ':has-text("The Estimated Order Value for this order exceeds your")'
# "was not found in cash in account" is Fidelity's earlier wording, kept for
# accounts that may still show it.
POSITION_NOT_OWNED_ERROR = (
    ':has-text("was not found in cash in account"), :has-text("shares to sell. Please verify")'
)
CONFLICTING_ORDER_ERROR = ':has-text("Due to an existing, conflicting order")'

_ERROR_DIALOG = '[data-testid="preview-error-modal"] [role="dialog"]'
ERROR_DIALOG = f"{_ERROR_DIALOG} >> visible=true"
ERROR_MESSAGE = f"{ERROR_DIALOG} >> .pvd-inline-alert__content"

PLACE_ORDER_OR_ERROR = f"{PLACE_ORDER_BUTTON}, {ERROR_DIALOG}"

SUCCESS_MESSAGE = 'text="Order received" >> visible=true'
# Where the confirmation number is looked for, and how its label starts
CONFIRMATION_PAGE = "body"
CONFIRMATION_LABEL_START = "Confirmation"


def in_error_dialog(message: str) -> str:
    """Return the selector of the error dialog that shows, if it holds `message`.

    Args:
        message: The selector of a warning or an error of this module.
    """
    return f"{_ERROR_DIALOG}:is({message}) >> visible=true"
