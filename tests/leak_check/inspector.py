"""Capturing log records, and searching them, exceptions and returned values for planted
values. It doesn't know which call they came from.

The local variables of a traceback's frames aren't searched: they hold the call's arguments
by nature, and neither Python's formatter nor the library prints them.
"""

import logging
import traceback
from collections import deque
from collections.abc import Generator, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, time, timedelta
from decimal import Decimal
from enum import Enum
from pathlib import PurePath
from types import FrameType, ModuleType, TracebackType
from typing import Any, NamedTuple, cast
from unittest.mock import patch

from playwright.async_api import Error as PlaywrightError

from tests.leak_check.planted import Kind, kinds_in


@dataclass(frozen=True)
class Finding:
    """A planted value that got out.

    Attributes:
        place: Where it was found.
        kind: What was found.
        source: What else helps to find the code, such as the record's logger.
    """

    place: str
    kind: Kind
    source: str = field(default="", compare=False)

    def __str__(self) -> str:
        return f"{self.kind} in {self.place}" + (f" [{self.source}]" if self.source else "")


class PlacedText(NamedTuple):
    """A text that came out of the library, and where."""

    place: str
    text: str


def findings_in(texts: Iterable[PlacedText], *, source: str = "") -> frozenset[Finding]:
    return frozenset(
        Finding(place, kind, source) for place, text in texts for kind in kinds_in(text)
    )


# --- Exceptions and values ---

_NOT_ENTERED = (TracebackType, FrameType, ModuleType, type)
# Their repr() shows all they hold.
_PLAIN = (int, float, complex, Decimal, date, time, timedelta, Enum, PurePath, type(None))
_LINKS = ("__notes__", "__cause__", "__context__")

type _Seen = dict[int, object]
"""What was searched, by id. Holding the object keeps its id from being used again."""


def _label(error: BaseException) -> str:
    return "Playwright error" if isinstance(error, PlaywrightError) else type(error).__name__


def _text_of(read: Any, value: object) -> str:
    try:
        return str(read(value))
    except Exception:
        return ""  # nothing came out


def texts_of(
    value: object, place: str, *, origin: str, seen: _Seen | None = None
) -> Iterator[PlacedText]:
    """Yield every text reachable from `value`, whatever its type.

    Args:
        value: What came out of the library.
        place: The place of a text in it.
        origin: How it came out. The place of a text in an exception is this and the
            exception's class and attribute, wherever in `value` the exception is.
        seen: What was searched already.
    """
    seen = {} if seen is None else seen
    if isinstance(value, _NOT_ENTERED) or id(value) in seen:
        return
    if isinstance(value, str):
        yield PlacedText(place, value)
    elif isinstance(value, bytes | bytearray):
        # latin-1 gives every byte a character.
        yield PlacedText(place, bytes(value).decode("latin-1"))
    elif isinstance(value, _PLAIN):
        yield PlacedText(place, repr(value))
    else:
        seen[id(value)] = value
        if isinstance(value, BaseException):
            yield from _texts_of_exception(value, origin, seen)
        elif isinstance(value, Mapping):
            for item in cast("Mapping[object, object]", value).items():
                yield from texts_of(item, place, origin=origin, seen=seen)
        elif isinstance(value, list | tuple | set | frozenset | deque):
            for item in cast("Iterable[object]", value):
                yield from texts_of(item, place, origin=origin, seen=seen)
        elif not callable(value):
            yield PlacedText(place, _text_of(repr, value))
            for _, attribute in _attributes(value):
                yield from texts_of(attribute, place, origin=origin, seen=seen)


def _texts_of_exception(error: BaseException, origin: str, seen: _Seen) -> Iterator[PlacedText]:
    owner = f"{origin} {_label(error)}"
    yield PlacedText(f"{owner}: str()", _text_of(str, error))
    yield PlacedText(f"{owner}: repr()", _text_of(repr, error))
    for name, attribute in _attributes(error):
        yield from texts_of(attribute, f"{owner}: {name}", origin=origin, seen=seen)


def _attributes(value: object) -> Iterator[tuple[str, object]]:
    """Yield what an object holds: slots, properties and built-in attributes included."""
    for name in dir(value):
        if name.startswith("__") and name not in _LINKS:
            continue
        try:
            attribute = getattr(value, name)
        except Exception:  # noqa: S112 -- nothing comes out of an attribute that can't be read
            continue
        if not callable(attribute):
            yield name, attribute


def search_raised(error: BaseException) -> frozenset[Finding]:
    """Search an exception, all it holds, and all it chains or groups."""
    return findings_in(texts_of(error, "", origin="raised"))


def search_returned(value: object) -> frozenset[Finding]:
    """Search each exception inside a returned value. The rest is what the caller asked for."""
    seen: _Seen = {}
    findings: set[Finding] = set()
    for error in _exceptions_in(value, seen):
        findings |= findings_in(texts_of(error, "", origin="returned"))
    return frozenset(findings)


def _exceptions_in(value: object, seen: _Seen) -> Iterator[BaseException]:
    if isinstance(value, (*_NOT_ENTERED, *_PLAIN, str, bytes)) or id(value) in seen:
        return
    seen[id(value)] = value
    if isinstance(value, BaseException):
        yield value
        return
    inner: Iterable[object]
    if isinstance(value, Mapping):
        inner = cast("Mapping[object, object]", value).items()
    elif isinstance(value, list | tuple | set | frozenset | deque):
        inner = cast("Iterable[object]", value)
    else:
        inner = () if callable(value) else (attribute for _, attribute in _attributes(value))
    for item in inner:
        yield from _exceptions_in(item, seen)


# --- Records ---

_STANDARD_ATTRIBUTES = vars(logging.LogRecord("", 0, "", 0, "", (), None)).keys() | {
    "message",
    "asctime",
}


@dataclass(frozen=True)
class Record:
    """A log record as it was when it was logged."""

    logger: str
    level: int
    message: str
    context: object
    findings: frozenset[Finding]


def _named(record: logging.LogRecord) -> str:
    """Name a record by its template, which tells one log call from another."""
    template = str(record.msg)
    return "a text built before logging" if kinds_in(template) else f'"{template}"'


def _texts_of_record(record: logging.LogRecord) -> Iterator[PlacedText]:
    # What a handler would print, or nothing if the arguments don't fit the template.
    yield PlacedText(f"message {_named(record)}", _text_of(logging.LogRecord.getMessage, record))
    yield PlacedText(f"message {_named(record)}", str(record.msg))
    place = f"argument of {_named(record)}"
    yield from texts_of(record.args, place, origin=place)
    for name, value in vars(record).items():
        if name not in _STANDARD_ATTRIBUTES:
            yield from texts_of((name, value), "extra", origin="extra")
    yield PlacedText("traceback", f"{record.exc_text or ''}\n{record.stack_info or ''}")
    error = record.exc_info[1] if isinstance(record.exc_info, tuple) else None
    if error is not None:
        yield from _texts_of_traceback(error)


def _texts_of_traceback(error: BaseException) -> Iterator[PlacedText]:
    """Yield the formatted traceback: each exception's own text at its place, then the rest.

    A finding then names the exception that leaks. A text that isn't found as it stands, as
    in an indented group, stays in the rest and is searched there.
    """
    rest = "".join(traceback.format_exception(error))
    for printed in _printed_chain(error, set()):
        text = "".join(traceback.format_exception_only(printed))
        if text in rest:
            rest = rest.replace(text, "", 1)
            yield PlacedText(f"traceback: text of a {_label(printed)}", text)
    yield PlacedText("traceback", rest)


def _printed_chain(error: BaseException, seen: set[int]) -> Iterator[BaseException]:
    """The exceptions a traceback prints, in its order: the cause or context comes first."""
    if id(error) in seen:
        return
    seen.add(id(error))
    earlier = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    if earlier is not None:
        yield from _printed_chain(earlier, seen)
    yield error
    if isinstance(error, BaseExceptionGroup):
        for member in cast("BaseExceptionGroup[BaseException]", error).exceptions:
            yield from _printed_chain(member, seen)


@contextmanager
def captured_records() -> Generator[list[Record]]:
    """Collect every record of every logger and level while the block runs.

    A logger that is disabled or doesn't propagate counts too. A record is searched when it
    is logged: its exception may be cleaned later, after a handler printed it. No handler
    gets it.
    """
    records: list[Record] = []

    def handle(logger: logging.Logger, record: logging.LogRecord) -> None:
        source = f"{record.levelname} by {logger.name} at {record.filename}:{record.lineno}"
        records.append(
            Record(
                logger=logger.name,
                level=record.levelno,
                message=_text_of(logging.LogRecord.getMessage, record),
                context=vars(record).get("context"),
                findings=findings_in(_texts_of_record(record), source=source),
            )
        )

    with (
        patch.object(logging.Logger, "handle", handle),
        patch.object(logging.Logger, "isEnabledFor", lambda _logger, _level: True),  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
    ):
        yield records
