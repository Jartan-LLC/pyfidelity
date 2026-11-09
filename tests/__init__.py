"""Test package for fidelity-api."""

import os
from typing import NoReturn

import pytest

from pyfidelity.exceptions import FidelityAPIError

CAMOUFOX_NOT_FETCHED = "Camoufox browser not fetched (python -m camoufox fetch)"


def camoufox_not_fetched() -> NoReturn:
    """End a test that needs the fetched Camoufox browser (`python -m camoufox fetch`).

    It skips, unless PYFIDELITY_REQUIRE_CAMOUFOX is set: then it fails, so a run that
    is meant to launch the browser can't pass with its launch tests skipped.
    """
    if os.environ.get("PYFIDELITY_REQUIRE_CAMOUFOX"):
        pytest.fail(CAMOUFOX_NOT_FETCHED)
    pytest.skip(CAMOUFOX_NOT_FETCHED)


def skip_if_camoufox_not_fetched(error: FidelityAPIError) -> None:
    """End the test as `camoufox_not_fetched` does when `error` is start() failing
    for want of a fetched Camoufox browser."""
    if error.context.get("browser_not_fetched"):
        camoufox_not_fetched()
