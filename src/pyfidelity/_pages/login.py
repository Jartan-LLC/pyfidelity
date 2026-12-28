"""The login page, its errors and the 2FA pages."""

from pyfidelity._pages.session import BASE_URL

LOGIN_URL = f"{BASE_URL}/prgw/digital/login/full-page"

USERNAME_INPUT = "#dom-username-input"
PASSWORD_INPUT = "#dom-pswd-input"  # noqa: S105 -- a selector, not a password
LOGIN_BUTTON = 'button:has-text("Log in")'

INVALID_CREDENTIALS = 'p:has-text("You\'ve entered an incorrect username or password")'
RATE_LIMIT_ERROR = 'h1:has-text("Sorry, we can\'t complete this action right now.")'

TWO_FACTOR_WIDGET = "#dom-widget div"
CONTINUE_BUTTON = 'button:has-text("Continue")'
SUBMIT_BUTTON = 'button:has-text("Submit")'
# "Remember this device" on the current 2FA page: a pvd checkbox whose
# native input sits in its shadow root under a separate label that
# receives clicks, so target the label (is_checked() reads its input).
# The second label is the older UI's.
SAVE_DEVICE_CHECKBOX = (
    'label[for="dom-trust-device-checkbox"], label:has-text("Don\'t ask me again")'
)
TOTP_CODE_INPUT = 'input[placeholder="XXXXX"]'
TOTP_CODE_PROMPT = 'text="Enter the code from your"'
SEND_NOTIFICATION_BUTTON = 'button:has-text("Send notification")'
NOTIFICATION_SENT_HEADER = 'h1:has-text("We sent a notification to")'
TIMEOUT_HEADER = 'h1:has-text("Too much time has passed")'
TRY_ANOTHER_WAY_LINK = 'a:has-text("Try another way")'
TEXT_ME_BUTTON = 'button:has-text("Text me the code")'
SMS_CODE_INPUT = 'input[placeholder="XXXXXX"]'
