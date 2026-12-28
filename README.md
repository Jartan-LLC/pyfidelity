# PyFidelity

[![Docs](https://github.com/Jartan-LLC/pyfidelity/actions/workflows/pages.yml/badge.svg)](https://jartan-llc.github.io/pyfidelity/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/Jartan-LLC/pyfidelity/blob/main/LICENSE)
[![Open in Dev Containers](https://img.shields.io/static/v1?label=Dev%20Containers&message=Open&color=blue)](https://vscode.dev/redirect?url=vscode://ms-vscode-remote.remote-containers/cloneInVolume?url=https://github.com/Jartan-LLC/pyfidelity)
[![Sponsor](https://img.shields.io/static/v1?label=GitHub%20Sponsors&message=Sponsor&logo=githubsponsors&color=ea4aaa)](https://github.com/sponsors/Jartan-LLC)

Modern async Python library for Fidelity trading automation - Automate your Fidelity accounts with a simple Python API

## Before you use it

<!-- start: included in docs/index.md -->

pyfidelity is unofficial and isn't affiliated with Fidelity. It trades real money: an order with
`dry=False` is placed in your account. Read its
[limitations](https://jartan-llc.github.io/pyfidelity/limitations.html) first.

<!-- end: included in docs/index.md -->

## Features

- ✅ Async-first architecture for high performance
- ✅ 2FA support: app notifications and SMS. Authenticator app codes (TOTP) are tested offline only
  and await a live check
- ✅ Session persistence to avoid re-authentication
- ✅ Account and position management
- ✅ Trading operations (market and limit Day orders)

## Installation

```bash
pip install pyfidelity   # or, in a uv project: uv add pyfidelity

# Install the Camoufox browser (about 1.3 GB); starting the browser raises
# BrowserError without it
python -m camoufox fetch
```

pyfidelity drives [Camoufox](https://github.com/daijro/camoufox), a Firefox build
that hides automation inside the browser; Fidelity blocks logins from Playwright's
own Firefox. Pass a `session_file_path` to the
client: the session file keeps the browser's device identity between runs, so
Fidelity sees a returning device instead of a new one each time.

The session file is a live login: whoever has it can use your account, trading included, until
Fidelity ends the session. Store it like a password, and keep it out of version control,
CI caches and shared folders. `clear_session()` deletes it from disk but doesn't end the
session at Fidelity.

The browser reports the host's time zone unless you pass `timezone_id`. A
container usually runs on UTC, so pass your own zone there, for example
`FidelityAsyncClient(timezone_id="America/New_York", ...)`. The session file does
not keep it: pass the same zone on every run.

To launch a Camoufox build kept outside the folder `python -m camoufox fetch`
installs into, such as one your application bundles, pass its executable:
`FidelityAsyncClient(executable_path="/opt/myapp/camoufox/camoufox-bin", ...)`.
Keep the build's folder intact: Camoufox reads the build's other files from
beside the executable, or on macOS from the app bundle's `Contents/Resources`.
Without `executable_path`, starting the browser raises `BrowserError` when no
usable browser was fetched (none, or an outdated one), instead of letting
Camoufox download one.

## Usage

```python
import asyncio
from decimal import Decimal
from pathlib import Path
from pyfidelity import (
    FidelityAsyncClient,
    AppNotificationFailedError,
    AppNotificationRequiredError,
    SMSCodeRequiredError,
    TOTPCodeRequiredError,
    TwoFactorRequiredError,
    Order,
    OrderAction,
    OrderType,
)


async def finish_by_sms(client):
    if await client.request_sms_code():
        await client.submit_2fa(input("SMS code: "))
    else:  # approved after all: no text was sent
        await client.confirm_2fa()


async def main():
    # Initialize client with session persistence
    async with FidelityAsyncClient(headless=True, session_file_path=Path("session.json")) as client:
        # Restore the saved session; log in only when there is none to use
        if not await client.load_session():
            # Login with 2FA handling; it saves the session for the next run
            try:
                await client.login("username", "password")
            except AppNotificationRequiredError:
                print("Approve the notification on your device")
                try:
                    await client.confirm_2fa()
                except TwoFactorRequiredError:  # not approved: ask for a text instead
                    await finish_by_sms(client)
            except (SMSCodeRequiredError, AppNotificationFailedError):
                await finish_by_sms(client)
            except TOTPCodeRequiredError:
                await client.submit_2fa(input("Authenticator code: "))

        # Get accounts
        accounts = await client.get_accounts()
        print(f"Found {len(accounts)} accounts")

        # Display account information
        for account in accounts:
            # None when Fidelity reports no amount for the account
            total = "not shown" if account.total_value is None else f"${account.total_value}"
            print(f"  {account.account_name}: {total}")

        # Place a trade (dry run for safety) in an account picked by its number, since
        # the accounts come in no set order. Put in your own account number: with one
        # that is not listed, no order is placed.
        chosen = next((a for a in accounts if a.account_number == "Z12345678"), None)
        if chosen is not None:
            result = await client.place_order(
                Order(
                    account_number=chosen.account_number,
                    symbol="AAPL",
                    quantity=Decimal("1"),
                    action=OrderAction.BUY,
                    order_type=OrderType.MARKET,
                    dry=True,  # Set to False for real trades
                )
            )
            print(f"Order {result.outcome.value}")  # previewed, or placed with dry=False


if __name__ == "__main__":
    asyncio.run(main())
```

## Documentation

- [Documentation](https://jartan-llc.github.io/pyfidelity/):
  [getting started](https://jartan-llc.github.io/pyfidelity/getting-started.html), the
  [API reference](https://jartan-llc.github.io/pyfidelity/reference.html),
  [error handling](https://jartan-llc.github.io/pyfidelity/exceptions.html), the
  [support policy](https://jartan-llc.github.io/pyfidelity/support.html) and the
  [limitations](https://jartan-llc.github.io/pyfidelity/limitations.html). `make docs` builds
  the site locally into `docs/_build/html`.
- [Architecture Overview](https://github.com/Jartan-LLC/pyfidelity/blob/main/docs/pyfidelity_hierarchy_flow.md)
