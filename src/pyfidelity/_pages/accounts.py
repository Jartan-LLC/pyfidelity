"""The positions page's download controls, and the transfer page with its account request."""

from pyfidelity._pages.session import BASE_URL

POSITIONS_URL = f"{BASE_URL}/ftgw/digital/portfolio/positions"
TRANSFER_URL = f"{BASE_URL}/ftgw/digital/transfer/?quicktransfer=cash-shares"
# JSON endpoint the transfer page calls
TRANSFER_ELIGIBILITY_FROM_URL = f"{BASE_URL}/ftgw/digital/transfer/api/eligibility/from"

AVAILABLE_ACTIONS_BUTTON = 'button:has-text("Available Actions")'
DOWNLOAD_MENUITEM = '[role="menuitem"]:has-text("Download")'
KEBAB_DOWNLOAD = "#kebabmenuitem-download"
KEBAB_TRIGGER = "#posweb-grid_top-kebab_popover-button"

# The transfer page's CSRF token, which its account request sends
CSRF_META_NAME = "csrf-token"
CSRF_META = f'meta[name="{CSRF_META_NAME}"]'
