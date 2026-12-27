# Getting started

## Install

```bash
pip install pyfidelity   # or, in a uv project: uv add pyfidelity

# Install the Camoufox browser (about 1.3 GB); starting the browser raises
# BrowserError without it
python -m camoufox fetch
```

## Usage

```python
import asyncio
from pathlib import Path

from pyfidelity import (
    AppNotificationFailedError,
    AppNotificationRequiredError,
    FidelityAsyncClient,
    SMSCodeRequiredError,
    TOTPCodeRequiredError,
    TwoFactorRequiredError,
)


async def finish_by_sms(client):
    if await client.request_sms_code():
        await client.submit_2fa(input("SMS code: "))
    else:  # approved after all: no text was sent
        await client.confirm_2fa()


async def main():
    async with FidelityAsyncClient(session_file_path=Path("session.json")) as client:
        if not await client.load_session():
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
        for account in await client.get_simple_accounts():
            print(account.account_number, account.total_value)


asyncio.run(main())
```

`load_session()` returns `False` on a first run, and when Fidelity no longer accepts the saved
session. The login then saves a new one to the file. A login can stop for two-factor
authentication, which the exceptions report: `confirm_2fa()` waits up to two minutes for you to approve
the notification, and only `request_sms_code()` has Fidelity text a code.

The session file is a live login: whoever has it can use your account, trading included, until
Fidelity ends the session. Store it like a password, and keep it out of version control,
CI caches and shared folders. `clear_session()` deletes it from disk but doesn't end the
session at Fidelity.

[Placing an order](exceptions.md#placing-an-order) shows how to place an order.
