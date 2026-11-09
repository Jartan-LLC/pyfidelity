"""Unit tests for the validators' handling of non-finite numbers.

NaN fails every ordering comparison with decimal.InvalidOperation, so a validator
must reject it before comparing; Infinity must not pass as a valid number.
"""

from decimal import Decimal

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

VALIDATORS = [
    validate_quantity,
    validate_price,
    validate_percentage,
    validate_positive_number,
    lambda value: validate_range(value, min_value=0),
]


@pytest.mark.parametrize("validator", VALIDATORS)
@pytest.mark.parametrize("nan", ["nan", "NaN", "sNaN", Decimal("NaN"), float("nan")])
def test_nan_raises_validation_error(validator, nan):
    with pytest.raises(ValidationError):
        validator(nan)


@pytest.mark.parametrize("validator", VALIDATORS)
@pytest.mark.parametrize("infinity", ["Infinity", "inf", Decimal("Infinity"), float("inf")])
def test_infinity_raises_validation_error(validator, infinity):
    with pytest.raises(ValidationError):
        validator(infinity)
