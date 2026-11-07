"""Test package for fidelity-api."""

import pytest

CAMOUFOX_NOT_FETCHED = "Camoufox browser not fetched (python -m camoufox fetch)"


def skip_if_camoufox_not_fetched(error):
    """Skip the test when `error` is start() failing for want of a fetched
    Camoufox browser (`python -m camoufox fetch`)."""
    if error.context.get("browser_not_fetched"):
        pytest.skip(CAMOUFOX_NOT_FETCHED)
