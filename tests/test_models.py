"""What the models hold, how they are built, and what printing one shows (#183, #184, #214, #153,
#219, #141).

Every value here is made up.
"""

import copy
import dataclasses
import inspect
import pickle
import re
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum
from typing import Any, NamedTuple, cast

import pytest

from pyfidelity import (
    Account,
    AccountError,
    Order,
    OrderAction,
    OrderOutcome,
    OrderResult,
    OrderType,
    Position,
    PositionType,
    ValidationError,
)
from pyfidelity._core.session import SessionData

pytestmark = pytest.mark.unit

ACCOUNT_NUMBER = "Z12345678"


class Planted(NamedTuple):
    """A value no other field of the model holds, and what the repr may show of it."""

    value: object
    shown: str | None = None


# Every field of every model. A new field belongs here with a decision: the text a repr
# shows for it, or none because it is private. docs/development/api_convention.md has the rule.
PLANTED: dict[type, dict[str, Planted]] = {
    Account: {
        "account_number": Planted(ACCOUNT_NUMBER, "account_number='***5678'"),
        "account_name": Planted("Retirement of Jo Doe"),
        "total_value": Planted(Decimal("1101.01")),
        "cash_available_to_withdraw": Planted(Decimal("1202.02")),
        "balances_as_of": Planted(datetime(2031, 1, 2, tzinfo=UTC)),
        "positions": Planted(
            [
                Position(
                    account_number="X87654321",
                    account_name="Nested name",
                    symbol="NESTD",
                    position_type=PositionType.SHORT,
                    downloaded_at=datetime(2032, 1, 2, tzinfo=UTC),
                )
            ]
        ),
        "balance_errors": Planted({"total_value": AccountError("planted error")}),
    },
    Position: {
        "account_number": Planted(ACCOUNT_NUMBER, "account_number='***5678'"),
        "account_name": Planted("Retirement of Jo Doe"),
        "symbol": Planted("AAPL", "symbol='AAPL'"),
        "position_type": Planted(PositionType.LONG, "position_type=<PositionType.LONG: 'long'>"),
        "description": Planted("APPLE INC"),
        "quantity": Planted(Decimal("1301.01")),
        "last_price": Planted(Decimal("1302.02")),
        "last_price_change": Planted(Decimal("1303.03")),
        "current_value": Planted(Decimal("1304.04")),
        "todays_gain_loss": Planted(Decimal("1305.05")),
        "todays_gain_loss_percent": Planted(Decimal("1306.06")),
        "total_gain_loss": Planted(Decimal("1307.07")),
        "total_gain_loss_percent": Planted(Decimal("1308.08")),
        "percent_of_account": Planted(Decimal("1309.09")),
        "total_cost_basis": Planted(Decimal("1310.10")),
        "average_cost_basis": Planted(Decimal("1311.11")),
        "downloaded_at": Planted(datetime(2033, 1, 2, tzinfo=UTC)),
        "unparsed_fields": Planted({"planted key": "planted cell"}),
    },
    Order: {
        "account_number": Planted(ACCOUNT_NUMBER, "account_suffix='***5678'"),
        "symbol": Planted("AAPL", "symbol='AAPL'"),
        "quantity": Planted(Decimal("11.5"), "quantity='11.5'"),
        "action": Planted(OrderAction.BUY, "action='buy'"),
        "order_type": Planted(OrderType.LIMIT, "order_type='limit'"),
        "dry": Planted(False, "dry=False"),
        "limit_price": Planted(Decimal("151.25"), "limit_price='151.25'"),
        "created_at": Planted(datetime(2034, 1, 2, tzinfo=UTC)),
    },
    OrderResult: {
        "request": Planted(
            Order(
                account_number=ACCOUNT_NUMBER,
                symbol="MSFT",
                quantity=Decimal("12.5"),
                action=OrderAction.SELL,
                order_type=OrderType.LIMIT,
                limit_price=Decimal("152.256"),
                created_at=datetime(2035, 1, 2, tzinfo=UTC),
            ),
            "request=Order(symbol='MSFT', quantity='12.5', action='sell', order_type='limit', "
            "account_suffix='***5678', dry=True, limit_price='152.256')",
        ),
        "outcome": Planted(OrderOutcome.PLACED, "outcome=<OrderOutcome.PLACED: 'placed'>"),
        "entered_order_type": Planted(
            OrderType.MARKET, "entered_order_type=<OrderType.MARKET: 'market'>"
        ),
        "entered_limit_price": Planted(Decimal("152.26"), "entered_limit_price=Decimal('152.26')"),
        "placed_at": Planted(
            datetime(2039, 1, 2, tzinfo=UTC),
            "placed_at=datetime.datetime(2039, 1, 2, 0, 0, tzinfo=datetime.timezone.utc)",
        ),
        "confirmation_number": Planted("24PLANTED", "confirmation_number='24PLANTED'"),
    },
    SessionData: {
        "username": Planted("planted-user"),
        "created_at": Planted(datetime(2036, 1, 2, tzinfo=UTC)),
        "last_validated_at": Planted(datetime(2037, 1, 2, tzinfo=UTC)),
        "browser_state": Planted({"cookies": [{"name": "planted", "value": "cookie-secret"}]}),
        "is_authenticated": Planted(True),
        "expires_at": Planted(datetime(2038, 1, 2, tzinfo=UTC)),
        "metadata": Planted({"fingerprint": "planted-device"}),
    },
}

MODELS = pytest.mark.parametrize("model", PLANTED, ids=lambda model: model.__name__)
EACH_FIELD = pytest.mark.parametrize(
    ("model", "field"),
    [pytest.param(m, f, id=f"{m.__name__}.{f}") for m, fields in PLANTED.items() for f in fields],
)


def build(model: type, **changes: object) -> Any:
    """A model with its planted values, some of them replaced."""
    return model(**({name: p.value for name, p in PLANTED[model].items()} | changes))


def forms(value: object) -> set[str]:
    """The texts a leak of a value could show: its own, and those of everything in it."""
    texts = {str(value), repr(value)}
    if isinstance(value, datetime):
        texts |= {value.isoformat(), str(value.year)}
    if isinstance(value, dict):
        for key, inner in cast("dict[object, object]", value).items():
            texts |= forms(key) | forms(inner)
    elif isinstance(value, list):
        for inner in cast("list[object]", value):
            texts |= forms(inner)
    elif isinstance(value, Position):
        texts |= {value.account_number, value.account_name, value.symbol, "***4321"}
    return texts


# --- What a repr shows ---


@MODELS
def test_a_model_prints_only_what_the_contract_allows(model: type):
    instance = build(model)

    text = repr(instance)

    assert str(instance) == text
    assert text.startswith(f"{model.__name__}(")
    for name, planted in PLANTED[model].items():
        if planted.shown is not None:
            assert planted.shown in text, name
        else:
            assert [form for form in forms(planted.value) if form in text] == [], name
    assert ACCOUNT_NUMBER not in text


def test_a_session_prints_its_class_name_only():
    assert repr(build(SessionData)) == "SessionData()"


def unclassified_fields(model: type, table: Mapping[str, Planted]) -> set[str]:
    """The fields the table has no decision for, and the entries that are no field."""
    return {field.name for field in dataclasses.fields(model)} ^ set(table)


@MODELS
def test_every_field_is_classified(model: type):
    assert unclassified_fields(model, PLANTED[model]) == set()


def test_a_new_field_is_reported_until_it_is_classified():
    @dataclasses.dataclass(kw_only=True)
    class LargerAccount(Account):
        tax_id: str = ""

    assert unclassified_fields(LargerAccount, PLANTED[Account]) == {"tax_id"}


class Unprintable:
    def __repr__(self) -> str:
        raise RuntimeError("no repr")


@EACH_FIELD
@pytest.mark.parametrize(
    "value",
    [None, 7, [ACCOUNT_NUMBER], Unprintable()],
    ids=["none", "int", "list", "unprintable"],
)
def test_a_repr_never_raises(model: type, field: str, value: object):
    """A field can be set to anything after the model is built."""
    instance = build(model)
    # Not setattr(), which a frozen model refuses.
    object.__setattr__(instance, field, value)

    text = repr(instance)

    assert text.startswith(f"{model.__name__}(")
    if field in {"account_number", "request"}:
        assert ACCOUNT_NUMBER not in text


# --- Construction ---


@MODELS
def test_a_model_takes_no_positional_argument(model: type):
    values = {name: p.value for name, p in PLANTED[model].items()}
    first = values.pop(next(iter(values)))

    with pytest.raises(TypeError, match="positional argument"):
        model(first, **values)


def test_a_live_order_cannot_be_built_by_position():
    build_order: Any = Order

    with pytest.raises(TypeError, match="positional argument"):
        build_order(ACCOUNT_NUMBER, "AAPL", Decimal(1), OrderAction.BUY, OrderType.MARKET, False)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        *(
            pytest.param(field, value, id=f"{field}-{type(value).__name__}")
            for field in ("quantity", "action", "order_type", "limit_price")
            for value in ("7351", 7351, 7351.0, True)
        ),
        # The enums' own values, and each other's members.
        ("action", "buy"),
        ("order_type", "limit"),
        ("action", OrderType.MARKET),
        ("order_type", OrderAction.BUY),
        ("quantity", None),
        ("action", None),
        ("order_type", None),
    ],
)
def test_an_order_refuses_a_value_of_another_type(field: str, value: object):
    with pytest.raises(ValidationError) as excinfo:
        build(Order, **{field: value})

    message = str(excinfo.value)
    assert f"Order.{field} must be" in message
    assert message.endswith(f", not {type(value).__name__}")
    assert "7351" not in message


@pytest.mark.parametrize("number", ["NaN", "sNaN", "Infinity", "-Infinity", "0", "-1"])
@pytest.mark.parametrize("field", ["quantity", "limit_price"])
def test_an_order_is_built_with_any_decimal(field: str, number: str):
    """place_order() refuses the values it can't use, some of them only once it has the ticket."""
    order = build(Order, **{field: Decimal(number)})

    assert str(getattr(order, field)) == number


def test_an_order_needs_no_limit_price():
    assert build(Order, limit_price=None).limit_price is None


@pytest.mark.parametrize("field", PLANTED[OrderResult])
def test_an_order_result_cannot_be_changed(field: str):
    result = build(OrderResult)

    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(result, field, None)


def pickled_and_back(model: Any) -> Any:
    return pickle.loads(pickle.dumps(model))  # noqa: S301 -- the test's own data


COPIERS: list[Callable[[Any], Any]] = [
    dataclasses.replace,
    copy.copy,
    copy.deepcopy,
    pickled_and_back,
]


@MODELS
@pytest.mark.parametrize("duplicate", COPIERS)
def test_a_copied_model_is_equal(model: type, duplicate: Callable[[Any], Any]):
    # An exception compares by identity, so a copied one would make the accounts differ.
    instance = build(model)
    if model is Account:
        instance.balance_errors = {}

    copied = duplicate(instance)

    assert copied is not instance
    assert copied == instance


def test_asdict_gives_the_full_values():
    values = dataclasses.asdict(build(Account, positions=None))

    assert values["account_number"] == ACCOUNT_NUMBER
    assert values["total_value"] == Decimal("1101.01")
    assert values["cash_available_to_withdraw"] == Decimal("1202.02")


# --- Defaults ---


def smallest_account() -> Account:
    return Account(
        account_number=ACCOUNT_NUMBER,
        account_name="Individual",
        total_value=None,
        cash_available_to_withdraw=None,
    )


def smallest_position() -> Position:
    return Position(
        account_number=ACCOUNT_NUMBER,
        account_name="Individual",
        symbol="AAPL",
        position_type=PositionType.LONG,
        downloaded_at=datetime(2031, 1, 2, tzinfo=UTC),
    )


def test_an_accounts_defaults():
    account = smallest_account()

    assert account.positions is None
    assert account.balances_as_of is None
    assert account.balance_errors == {}
    assert account.balance_errors is not smallest_account().balance_errors


def test_a_positions_defaults():
    position = smallest_position()

    given = {"account_number", "account_name", "symbol", "position_type", "downloaded_at"}
    defaults = {
        field.name: getattr(position, field.name)
        for field in dataclasses.fields(position)
        if field.name not in given
    }
    assert defaults.pop("unparsed_fields") == {}
    assert set(defaults.values()) == {None}
    assert position.unparsed_fields is not smallest_position().unparsed_fields


def test_a_position_needs_its_download_time():
    values = {name: p.value for name, p in PLANTED[Position].items() if name != "downloaded_at"}
    build_position: Any = Position

    with pytest.raises(TypeError, match="downloaded_at"):
        build_position(**values)


def test_the_order_outcomes():
    assert {member.name: member.value for member in OrderOutcome} == {
        "PREVIEWED": "previewed",
        "PLACED": "placed",
    }


def test_the_position_types():
    assert {member.name: member.value for member in PositionType} == {
        "LONG": "long",
        "CASH": "cash",
        "SHORT": "short",
    }


# --- Attributes: sections ---


def attribute_problems(docstring: str, names: Iterable[str]) -> list[str]:
    """How a docstring's Attributes: section differs from one entry with a text per name."""
    _, _, section = inspect.cleandoc(docstring).partition("\nAttributes:\n")
    texts: dict[str, str] = {}
    current = ""
    for line in section.splitlines():
        if line and not line.startswith(" "):
            break
        if entry := re.fullmatch(r" {4}(\w+):(.*)", line):
            current = entry[1]
            texts[current] = entry[2].strip()
        elif current:
            texts[current] += line.strip()
    expected = set(names)
    return [
        *(f"{name} is missing" for name in sorted(expected - texts.keys())),
        *(f"{name} doesn't exist" for name in sorted(texts.keys() - expected)),
        *(f"{name} has no text" for name in sorted(texts) if not texts[name]),
    ]


@pytest.mark.parametrize("model", [Account, Position, Order, OrderResult])
def test_every_field_is_explained(model: type):
    names = [field.name for field in dataclasses.fields(model)]

    assert attribute_problems(model.__doc__ or "", names) == []


@pytest.mark.parametrize("enum", [PositionType, OrderOutcome])
def test_every_member_is_explained(enum: type[Enum]):
    assert attribute_problems(enum.__doc__ or "", enum.__members__) == []


SAMPLE_DOCSTRING = """A wall.

    Attributes:
        colour: What it is
            painted.
        coats: How many.

    Example:
        height: not an entry
    """


@pytest.mark.parametrize(
    ("docstring", "problems"),
    [
        (SAMPLE_DOCSTRING, []),
        (SAMPLE_DOCSTRING.replace("coats: How many.", ""), ["coats is missing"]),
        (SAMPLE_DOCSTRING.replace(" How many.", ""), ["coats has no text"]),
        (
            SAMPLE_DOCSTRING.replace("coats: How many.", "coats: How many.\n        age: Years."),
            ["age doesn't exist"],
        ),
        ("A wall.", ["coats is missing", "colour is missing"]),
    ],
    ids=["complete", "missing", "empty", "unknown", "no section"],
)
def test_an_unexplained_field_is_reported(docstring: str, problems: list[str]):
    assert attribute_problems(docstring, ["colour", "coats"]) == problems
