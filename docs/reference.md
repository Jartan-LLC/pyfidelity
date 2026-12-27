# API reference

The public API: every name here is imported from `pyfidelity`. The models can also be imported from
`pyfidelity.models`, and the exceptions from `pyfidelity.exceptions`. Anything not on this page is
internal and can change in any release.

## Client

```{eval-rst}
.. autoclass:: pyfidelity.FidelityAsyncClient
   :members:
   :show-inheritance:
```

## Models

```{eval-rst}
.. autoclass:: pyfidelity.Account
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.Position
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.PositionType
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.Order
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.OrderAction
   :members:
   :undoc-members:
   :show-inheritance:

.. autoclass:: pyfidelity.OrderType
   :members:
   :undoc-members:
   :show-inheritance:

.. autoclass:: pyfidelity.OrderResult
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.OrderOutcome
   :members:
   :show-inheritance:
```

## Exceptions

The [Exception Handling Guide](exceptions.md) says which one to catch.

```{eval-rst}
.. autoclass:: pyfidelity.FidelityAPIError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.AuthenticationError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.SessionExpiredError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.SessionStateError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.InvalidCredentialsError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.RateLimitedError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.TwoFactorRequiredError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.SMSCodeRequiredError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.TOTPCodeRequiredError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.AppNotificationRequiredError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.AppNotificationFailedError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.TwoFactorCodeRejectedError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.AccountError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.TradingError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.OrderRejection
   :members:
   :undoc-members:
   :show-inheritance:

.. autoclass:: pyfidelity.OrderRejectedError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.TicketMismatchError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.SymbolNotFoundError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.OrderMayBePlacedError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.PageChangedError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.LoginPageChangedError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.AccountPageChangedError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.TradingPageChangedError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.ValidationError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.BrowserError
   :members:
   :show-inheritance:

.. autoclass:: pyfidelity.BrowserTimeoutError
   :members:
   :show-inheritance:
```

## Validators

```{eval-rst}
.. autofunction:: pyfidelity.validate_account_number

.. autofunction:: pyfidelity.validate_non_empty_string

.. autofunction:: pyfidelity.validate_price

.. autofunction:: pyfidelity.validate_quantity

.. autofunction:: pyfidelity.validate_symbol
```
