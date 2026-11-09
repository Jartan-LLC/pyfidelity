"""Unit tests for the validators' handling of non-finite numbers.

NaN fails every ordering comparison with decimal.InvalidOperation, so a validator
must reject it before comparing; Infinity must not pass as a valid number.
"""

from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest

from pyfidelity.exceptions import ValidationError
from pyfidelity.utils.validators import (
    validate_percentage,
    validate_positive_number,
    validate_price,
    validate_quantity,
    validate_range,
)

pytestmark = pytest.mark.unit


def validate_range_from_zero(value: Any) -> Decimal:
    return validate_range(value, min_value=0)


VALIDATORS: list[Callable[[Any], Decimal]] = [
    validate_quantity,
    validate_price,
    validate_percentage,
    validate_positive_number,
    validate_range_from_zero,
]


@pytest.mark.parametrize("validator", VALIDATORS)
@pytest.mark.parametrize("nan", ["nan", "NaN", "sNaN", Decimal("NaN"), float("nan")])
def test_nan_raises_validation_error(
    validator: Callable[[Any], Decimal], nan: str | float | Decimal
) -> None:
    with pytest.raises(ValidationError):
        validator(nan)


@pytest.mark.parametrize("validator", VALIDATORS)
@pytest.mark.parametrize("infinity", ["Infinity", "inf", Decimal("Infinity"), float("inf")])
def test_infinity_raises_validation_error(
    validator: Callable[[Any], Decimal], infinity: str | float | Decimal
) -> None:
    with pytest.raises(ValidationError):
        validator(infinity)
