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
5. Add an entry to `CHANGELOG.md` under `## [Unreleased]`, with a breaking change marked "Breaking:"
   and what replaces each removed name.

## Docstrings

These rules cover the docstrings in `src/pyfidelity`: the public ones, which the
[API reference](../reference.md) shows, and the private ones contributors read beside the code.

A reviewer applies these rules; ruff checks only the layout. They keep the numbers they have in
greenrobin-stocks, where they come from. Its D-7 and D-8 don't apply here.

### D-1 A docstring is Google style and opens with what the call does

A docstring is Google style. Its summary line says what the call does, or what the object is.

**Applies to:** every docstring in the package.

**Reason:** ruff's `D` rules check the Google layout, and Sphinx's napoleon extension reads it
to build the API reference.

### D-2 The body holds only what a caller acts on

The body holds only what changes how a caller uses the call or object:

- an order placed or money moved;
- a side effect, such as a request sent or a file written;
- behaviour that would surprise a competent caller;
- when to use the call rather than a sibling.

The body leaves out the change history, how the library drives the page where a caller doesn't act
on it, and a fact another docstring tells: it points to that docstring instead. Three facts stay in
every docstring they concern, never behind a pointer:

- that an order may have been placed;
- that the session file is a live login;
- the classes under `Raises:`.

When unsure whether a caller acts on a sentence, keep it.

**Applies to:** every docstring other than a module's (D-9) or a `_`-named helper's (D-10).

**Reason:** the API reference prints every sentence for every caller, and sentences no caller
acts on bury the ones they must, such as a warning that an order may have been placed. A routine
the package doesn't export is read by whoever calls it from another module, who reads its
docstring the same way. A sentence a caller needed and lost costs them more than one they skip, so
doubt keeps it.

### D-3 Args gives each argument's meaning and values, not its type

`Args:` gives each argument's meaning and the values it accepts. It gives the type only where
the annotation is wider than what the call accepts. What a type declares, such as an enum's
members, isn't listed again: the entry names the type.

A constructor's `Args:` and `Raises:` stand in the class docstring. `__init__` has a summary line
that points there.

**Applies to:** every `Args:` section, and every constructor's `Raises:` section.

**Reason:** the signature shows each type, and the API reference prints the signature with the
docstring. A type or value written out again can fall behind the annotation that declares it. For a
class, the reference shows the class docstring and not the one on `__init__`.

### D-4 Returns says what comes back, the empty case included

`Returns:` or `Yields:` says what comes back, the empty case included, such as `[]` when nothing
matches. For a `bool` it says what each value means (see [Return values](#return-values)). A property
has neither section: its summary says what it is.

**Applies to:** every `Returns:` and `Yields:` section, and every property's docstring.

**Reason:** an empty result means there is nothing, so a caller needs to know what the empty
result looks like. A property is read as an attribute, and its summary already says what it holds.

### D-5 Raises names every exception class the call raises

`Raises:` names every exception class the call raises, one line each, saying when. Bad input takes
one `ValidationError` line, naming the cases a caller would hit.

**Applies to:** every public method, and every other docstring with a `Raises:` section.

**Reason:** a caller catches by class, so a class the section leaves out is one they don't know to
catch. Bad input is a mistake in the calling code, which the caller fixes rather than catches, so
one line says enough.

### D-6 Attributes lists every field, without its type

`Attributes:` lists every field the class declares, with its meaning and any rule its type can't
show, such as a time zone required or a `bool` refused. It never gives the type. An enum's members
and an exception's typed attributes count as fields. A property isn't listed: it has its own
docstring, and a second entry fails the docs build.

**Applies to:** every exported model, and every other class docstring with an `Attributes:` section.

**Reason:** the API reference prints each field's annotation beside its entry, so a type word
shows twice, and nothing tests it against the annotation.

### D-9 A module docstring says what the module holds

A module docstring says in a line or two what the module holds.

**Applies to:** every module in the package.

**Reason:** the public modules are `pyfidelity`, `pyfidelity.models` and `pyfidelity.exceptions`.
Every other module's docstring serves a contributor looking for where code lives; the classes and
functions in it carry their own docstrings. The package's own docstring says what the package is.

### D-10 An internal routine's docstring keeps what its code can't say

A `_`-named helper's docstring opens with the summary line D-1 asks for, then keeps only why the
helper exists and its traps. A routine the package doesn't export but names without `_`, such as
one in a private package, follows D-2 and keeps short `Args:`, `Returns:` and `Raises:` sections.

**Applies to:** every function, method and class named with a leading `_`, and every routine
named without `_` that the package doesn't export.

**Reason:** a private helper is read beside its code, which already shows how it does what its
summary says; the rest of its docstring holds what the code can't say. A name without `_` is, by
PEP 8's convention, for use outside its own module, where a caller reads the sections rather than
the body.
