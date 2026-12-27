"""The look for Fidelity's confirmation number once an order was submitted.

The order can't be taken back by then, so nothing that goes wrong here is raised: a missing
number is None, and so is one that can't be told for certain, since a wrong number is worse
than none.
"""

import asyncio
import re
from typing import cast

from pyfidelity._core._preview_check import (
    READ_VISIBLE_TEXTS,
    PageNode,
    text_of,
    values_beside,
)
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._pages import preview
from pyfidelity._utils.logging import get_logger

logger = get_logger(__name__)

_DIGIT = re.compile(r"\d")


async def read_confirmation_number(
    browser: AsyncBrowserManager, account_number: str, *, timeout_ms: int
) -> str | None:
    """Return the confirmation number the page shows now, without waiting for one.

    Args:
        browser: Browser whose page followed the Place Order click.
        account_number: The order's account, normalized. It is never taken for the number.
        timeout_ms: How long an unresponsive page may hold the look.

    Returns:
        The number, or None if the page shows none, shows one that can't be told for certain
        or can't be read.
    """
    try:
        # Playwright's evaluate_all() has no time limit of its own.
        async with asyncio.timeout(timeout_ms / 1000):
            # Not browser.locator(), which logs a failure as an error.
            if browser.page is None:
                return None
            shown = browser.page.locator(preview.CONFIRMATION_PAGE)
            page = cast("list[PageNode]", await shown.evaluate_all(READ_VISIBLE_TEXTS))
        return _confirmation_number(page, account_number)
    except Exception as e:
        # Only the class: Playwright's text can quote the page.
        logger.debug("The look for a confirmation number failed: %s", type(e).__name__)
        return None


def _confirmation_number(page: PageNode, account_number: str) -> str | None:
    values = set(values_beside(_is_label, page, any_label=_is_label))
    if len(values) != 1:
        return None
    (value,) = values
    if value is None or not _DIGIT.search(value):
        return None
    without_dashes = value.replace("-", "")
    is_one_word = without_dashes.isascii() and without_dashes.isalnum()
    return value if is_one_word and without_dashes.upper() != account_number else None


def _is_label(node: PageNode) -> bool:
    """Whether a node is one text that starts as a confirmation label does.

    A digit means that the text holds its value too. An element that holds anything beside the
    text is the row around a label, whose neighbours aren't the label's value.
    """
    while not isinstance(node, str):
        if len(node) != 1:
            return False
        (node,) = node
    text = text_of(node)
    return text.startswith(preview.CONFIRMATION_LABEL_START) and not _DIGIT.search(text)
