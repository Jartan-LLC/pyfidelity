# Getting started

## Install

pyfidelity is published to the private `greenseed` package index, not to PyPI. Pin it to
that index in your project's `pyproject.toml`:

```toml
[[tool.uv.index]]
name = "greenseed"
url = "https://pypi.greenseed.life/simple/"
explicit = true

[tool.uv.sources]
pyfidelity = { index = "greenseed" }
```

`explicit = true` makes uv fetch only the packages pinned to this index from it, and
`[tool.uv.sources]` pins pyfidelity there. The index needs a login: set
`UV_INDEX_GREENSEED_USERNAME` and `UV_INDEX_GREENSEED_PASSWORD` before installing. Then:

```bash
uv add pyfidelity

# Install the Camoufox browser (about 1.3 GB); starting the browser raises
# BrowserError without it
python -m camoufox fetch
```

Never run a bare `pip install pyfidelity`: the name is unregistered on public PyPI, so a
package someone else registers under it would run in a process holding your Fidelity
credentials.

## Usage

```python
import asyncio
from pathlib import Path

from pyfidelity import (
    AppNotificationRequiredError,
    FidelityAsyncClient,
    SMSCodeRequiredError,
    TOTPCodeRequiredError,
)


async def main():
    async with FidelityAsyncClient(session_file_path=Path("session.json")) as client:
        if not await client.load_session():
            try:
                await client.login("username", "password")
            except AppNotificationRequiredError:
                input("Approve the notification on your device, then press Enter")
                await client.confirm_2fa()
            except (SMSCodeRequiredError, TOTPCodeRequiredError):
                await client.submit_2fa(input("Enter the code: "))
        for account in await client.get_simple_accounts():
            print(account.account_number, account.total_value)


asyncio.run(main())
```

`load_session()` returns `False` on a first run, and when Fidelity no longer accepts the saved
session. The login then saves a new one to the file. A login can stop for two-factor
authentication, which the three exceptions report.

The README's Usage section also shows how to place an order.
