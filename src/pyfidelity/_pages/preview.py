"""The order preview: its buttons, warnings and errors, and the confirmation after it."""

PREVIEW_BUTTON = 'button:has-text("Preview order")'
PLACE_ORDER_BUTTON = 'button:has-text("Place order")'

FOREIGN_SETTLEMENT_FEE = ':has-text("foreign settlement fee")'

ACCOUNT_RESTRICTED_ERROR = ':has-text("The account specified in this order is restricted.")'
INSUFFICIENT_FUNDS_ERROR = ':has-text("The Estimated Order Value for this order exceeds your")'
# "was not found in cash in account" is Fidelity's earlier wording, kept for
# accounts that may still show it.
POSITION_NOT_OWNED_ERROR = (
    ':has-text("was not found in cash in account"), :has-text("shares to sell. Please verify")'
)
CONFLICTING_ORDER_ERROR = ':has-text("Due to an existing, conflicting order")'

ERROR_DIALOG = '[data-testid="preview-error-modal"] [role="dialog"]'
ERROR_MESSAGE = '[data-testid="preview-error-modal"] .pvd-inline-alert__content'

SUCCESS_MESSAGE = 'text="Order received"'
