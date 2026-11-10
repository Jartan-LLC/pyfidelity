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

from pyfidelity import FidelityAsyncClient


async def main():
    async with FidelityAsyncClient(session_file_path=Path("session.json")) as client:
        await client.login("username", "password", save_session=True)
        for account in await client.get_accounts():
            print(account.account_number, account.total_value)


asyncio.run(main())
```

A login can stop for two-factor authentication by raising `AppNotificationRequiredError`,
`SMSCodeRequiredError` or `TOTPCodeRequiredError`. The README's Usage section shows how to
answer each one, restore a saved session, and place an order.
