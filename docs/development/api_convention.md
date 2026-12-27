# API Convention

The rules a change to pyfidelity's public API follows. For maintainers.

## What is public

The public modules are `pyfidelity`, `pyfidelity.models` and `pyfidelity.exceptions`. The docs for
callers import from these only.

- `pyfidelity` exports the client, the models, the exceptions and the validators pyfidelity itself
  uses. `pyfidelity.models` exports the models and nothing else.
- Every other module has a name that starts with `_`, except `async_client.py` and the modules inside
  `models/`, whose public names callers import from the packages above.
- Every public name defined in `exceptions.py` is exported from `pyfidelity`. A helper goes in a
  private module, and `exceptions.py` imports that module, not the helper's name, so that callers
  can't import the helper from there.
- The client's own modules are private attributes (`_browser`, `_auth`, `_accounts`, `_trading`).
  A call through one skips the client's checks.
- A removed name gets no alias. Importing it raises Python's own `ImportError`.

[The API reference](../reference.md) lists each exported name once, under `pyfidelity`.

## Options

Every parameter with a default is keyword-only, on the client's constructor and on its public
methods. An option can then be added or moved without changing what an existing call means.
Parameters without a default stay positional: `login(username, password)`, `submit_2fa(code)`,
`place_order(order)`, `get_current_price(symbol)`.

## Return values

A method returns `None` unless each value it can return means something the caller can act on.
`load_session()` returns `False` for "no saved login to use, so log in"; `login()` returns `None`,
because every outcome but a login raises. `request_sms_code()` returns `False` for "the login has gone
through and no text was sent, so finish it with `confirm_2fa()`".

A local step that fails after Fidelity accepted the action is logged as a warning and doesn't raise,
as when a login's session can't be saved. An error would look like a refused action and invite the
caller to repeat it.

## Constructors

Callers build `FidelityAsyncClient` and `Order`, so their constructors are promised. pyfidelity builds
the other models and the exceptions. The snapshot shows those constructors too, but a later release
may add a required field to them.

## Models

These rules hold for every exported model, and for the internal `SessionData`.
`tests/test_models.py` checks them.

- Every field is keyword-only (`@dataclass(kw_only=True)`), so a field can be added or moved without
  changing what an existing call means.
- `repr()` and `str()` show only what identifies the object, or what an order asked for and what came
  of it; never a balance, an account's name or session state. An account number appears only as `mask_account()` gives it. A repr never raises,
  whatever a field was changed to: `model_repr()` in `_redaction.py` builds it.
- Only the printed form is masked. The fields and `dataclasses.asdict()` give full values, so don't
  log what they return.
- Every exported model explains every field under `Attributes:`: what it holds, its unit and sign,
  and when it is `None` or empty. A rule that holds for several fields stands once, above the list.
- A model that callers build checks its fields' types when it is built, and raises `ValidationError`.
  Its values are checked where they are used, since some limits are only known there. The call that
  takes the model copies it with `dataclasses.replace()`, which checks the types of a changed one again.
- What came of a call is a type of its own, never the caller's object: `place_order()` takes an `Order`
  and returns an `OrderResult`. A result is frozen, because it records what happened.

To add a field, add it to `PLANTED` in `tests/test_models.py` with a value no other field has. Give the
text the repr shows for it, or no text if the field stays private. The test fails until the field is
there.

## Changing the public API

`tests/public_api/` holds the public API as text, one line per item. `tests/test_public_api.py` fails
when the files and the code differ.

| File | Holds |
|---|---|
| `package_exports.txt` | What `pyfidelity` and `pyfidelity.models` export, with each validator's signature |
| `client_session.txt` | The client's constructor, `close()`, properties, and login and session methods |
| `client_accounts.txt` | The client's account methods |
| `client_orders.txt` | The client's order and quote methods |
| `order.txt` | `Order`, `OrderResult` and their enums |
| `account_position.txt` | `Account`, `Position` and `PositionType` |
| `exceptions.txt` | Each exception's bases, typed attributes and constructor, and `OrderRejection` |

To change the API:

1. Run `pytest tests/test_public_api.py`. The failure shows the lines that differ and names the file.
2. Edit that file by hand: delete the lines marked `-` and copy in the lines marked `+`. No command
   writes the files, so that whoever makes a public change sees each line of it.
3. Add a new export or client member to `PARTS` in the test, which says which file holds it. The test
   finds exceptions and validators itself.
4. Add a new export to [the reference page](../reference.md), or take a removed one off it.
5. Write `specs/changelog/<issue>.md`, with a breaking change marked "Breaking:" and what replaces
   each removed name.
