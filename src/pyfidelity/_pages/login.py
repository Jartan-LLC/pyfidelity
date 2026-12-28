"""The login page, its errors and the 2FA pages."""

from pyfidelity._pages.session import BASE_URL

LOGIN_URL = f"{BASE_URL}/prgw/digital/login/full-page"

USERNAME_INPUT = "#dom-username-input"
PASSWORD_INPUT = "#dom-pswd-input"  # noqa: S105 -- a selector, not a password
LOGIN_BUTTON = 'button:has-text("Log in")'

# An entry that tells a page apart ends in ":visible": is_visible() looks at the first
# match alone, which may be a hidden copy.

# Fidelity writes an apostrophe either way: ' or \u2019.
INVALID_CREDENTIALS = (
    ':text-matches("You[\'\u2019]ve entered an incorrect username or password"):visible'
)
RATE_LIMIT_ERROR = (
    'h1:has-text("Sorry, we can\'t complete this action right now."):visible, '
    'h1:has-text("Sorry, we can\u2019t complete this action right now."):visible'
)

CONTINUE_BUTTON = 'button:has-text("Continue")'
SUBMIT_BUTTON = 'button:has-text("Submit")'
# "Remember this device" on the 2FA page: a pvd checkbox whose native input
# sits in its shadow root under a separate label that receives clicks, so
# target the label (is_checked() reads its input). The second label is that
# of Fidelity's older 2FA page.
SAVE_DEVICE_CHECKBOX = (
    'label[for="dom-trust-device-checkbox"], label:has-text("Don\'t ask me again")'
)
# The one entry for the 2FA code input, on the SMS and the TOTP page. The id is the SMS
# page's; no live TOTP page has been seen, so its placeholder may have five X or more.
CODE_INPUT = 'input:is(#dom-otp-code-input, [placeholder^="XXXXX"]):visible'
CODE_REJECTED = f'{CODE_INPUT}[aria-invalid="true"], #dom-otp-security-code-inline-alert:visible'
SMS_CODE_PROMPT = ':text("Enter the code we just sent"):visible'
TOTP_CODE_PROMPT = ':text("Enter the code from your"):visible'
# The page of a notification that timed out has a "Resend notification" button.
SEND_NOTIFICATION_BUTTON = (
    'button:has-text("Send notification"):not(:has-text("Resend notification")):visible'
)
NOTIFICATION_SENT_HEADER = 'h1:has-text("We sent a notification to"):visible'
TIMEOUT_HEADER = 'h1:has-text("Too much time has passed"):visible'
TRY_ANOTHER_WAY_LINK = 'a:has-text("Try another way")'
TEXT_ME_BUTTON = 'button:has-text("Text me the code"):visible'
