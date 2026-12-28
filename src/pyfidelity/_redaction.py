"""What messages, contexts and logs may show of account numbers, URLs and Fidelity's text."""

import re
from collections.abc import Callable, Mapping
from typing import Any, cast
from urllib.parse import urlsplit, urlunsplit

# How many trailing characters of an account number a message may show.
ACCOUNT_SUFFIX_LENGTH = 4


def mask_account(account_number: str) -> str:
    """Return an account number as messages and logs may show it: its last four characters.

    >>> mask_account("Z12345678")
    '***5678'
    >>> mask_account("5678")
    '5678'

    Args:
        account_number: The full number.

    Returns:
        "***" and the last four characters, or a number of four characters or fewer whole.
    """
    if len(account_number) > ACCOUNT_SUFFIX_LENGTH:
        return f"***{account_number[-ACCOUNT_SUFFIX_LENGTH:]}"
    return account_number


def model_repr(
    model: object, account_number: object, shown: Callable[[], Mapping[str, object]]
) -> str:
    """Return a model's repr: its class name with the values it may show.

    It never raises, since a repr runs inside log calls and tracebacks: when a value can't
    be read, the class name comes back with empty brackets.

    Args:
        model: The model to print.
        account_number: The model's account number. Unless it is a string the repr shows no
            value, as mask_account() would return a short list whole, full number included.
        shown: Returns the values by name, the account number masked.

    Returns:
        The repr, such as `Account(account_number='***5678')`.
    """
    text = ""
    if isinstance(account_number, str):
        try:
            text = ", ".join(f"{name}={value!r}" for name, value in shown().items())
        except Exception:
            # A field can hold any object, and that object's own repr can fail in any way.
            text = ""
    return f"{type(model).__name__}({text})"


def url_without_query(url: str) -> str:
    """Return a URL as messages and logs may show it: without its query or fragment.

    >>> url_without_query("https://digital.fidelity.com/ftgw/portfolio?account=Z12345678#top")
    'https://digital.fidelity.com/ftgw/portfolio'

    Args:
        url: The URL. One that can't be parsed is cut too.

    Returns:
        What stands before the query and the fragment.
    """
    try:
        scheme, netloc, path, _query, _fragment = urlsplit(url)
    except ValueError:
        # An unparsable netloc ("http://[abc"). This runs inside __str__ and except
        # blocks, where raising would replace the error being reported.
        return url.split("?", 1)[0].split("#", 1)[0]
    return urlunsplit((scheme, netloc, path, "", ""))


# Fidelity's message code is six digits in the one example captured. A longer number in its
# place could be an account number.
_LEADING_MESSAGE_CODE = re.compile(r"\s*\(\d{1,6}\)")
_WORD_WITH_DIGIT = re.compile(r"\S*\d\S*")


def dialog_text_without_numbers(text: str) -> str:
    """Return a Fidelity dialog's text as errors may show it: without its numbers.

    The text can name an account or a balance, so every word that holds a digit becomes
    "#". The message code in parentheses at the start stays.

    >>> dialog_text_without_numbers("(011999) Account Z12345678 has $1,234.56 available")
    '(011999) Account # has # available'

    Args:
        text: The dialog's text.

    Returns:
        The text with those words replaced.
    """
    code = _LEADING_MESSAGE_CODE.match(text)
    code_end = code.end() if code else 0
    return text[:code_end] + _WORD_WITH_DIGIT.sub("#", text[code_end:])


def cleaned_context(context: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of an error context without full account numbers or URL queries.

    A "url" or "*_url" value loses its query and an "*account_number" value shows only
    its last four characters, in nested dicts too (an argument's to_safe_dict()) but
    not in lists.

    Args:
        context: The context, which isn't changed.

    Returns:
        The copy, with every key of `context`.
    """
    cleaned: dict[str, Any] = {}
    for key, value in context.items():
        name = key.lower()
        if isinstance(value, dict):
            cleaned[key] = cleaned_context(cast(dict[str, Any], value))
        elif isinstance(value, str) and (name == "url" or name.endswith("_url")):
            cleaned[key] = url_without_query(value)
        elif isinstance(value, str) and name.endswith("account_number"):
            cleaned[key] = mask_account(value)
        else:
            cleaned[key] = value
    return cleaned
