"""The site's base and summary URLs, how a page is told by its URL, and the loading spinners."""

from urllib.parse import urlsplit

BASE_URL = "https://digital.fidelity.com"
SUMMARY_URL = f"{BASE_URL}/ftgw/digital/portfolio/summary"

# Fidelity's loading spinners; the browser waits for each to be hidden.
LOADING_SPINNERS = (
    ".pvd-spinner__mask-inner",
    ".loading-spinner-mask-after",
    "pvd-loading-spinner",
)


def is_login_url(url: str) -> bool:
    """Whether `url` is one of Fidelity's login pages, where it sends a signed-out session.

    >>> is_login_url("https://digital.fidelity.com/prgw/digital/login/full-page")
    True
    >>> is_login_url("https://digital.fidelity.com/ftgw/digital/transfer/?quicktransfer=cash-shares")
    False
    """
    path = urlsplit(url).path.lower()
    return "/login" in path or "/signin" in path


def names_summary_page(url: str) -> bool:
    """Whether `url` names the portfolio summary, in its path or its query.

    A login page's query can name the summary as the page to return to, so a caller
    asks is_login_url() too.

    >>> names_summary_page("https://digital.fidelity.com/ftgw/digital/portfolio/summary")
    True
    >>> names_summary_page("https://digital.fidelity.com/ftgw/digital/portfolio/positions")
    False
    """
    return "portfolio/summary" in url
