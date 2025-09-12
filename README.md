# PyFidelity

Modern async Python library for Fidelity trading automation - Automate your Fidelity accounts with a simple Python API

## Features

- ✅ Async-first architecture for high performance
- ✅ Full 2FA support (App notifications, SMS, TOTP)
- ✅ Session persistence to avoid re-authentication
- ✅ Account and position management
- ✅ Trading operations (market and limit orders)
- ✅ Extended hours and penny stock support

## Installation

```bash
pip install pyfidelity

# Install browser (one-time setup)
playwright install firefox
```

## Usage

```python
import asyncio
from decimal import Decimal
from pathlib import Path
from pyfidelity import (
    FidelityAsyncClient,
    AppNotificationRequiredError,
    SessionValidationError,
    SMSCodeRequiredError,
    TOTPCodeRequiredError,
    OrderAction,
    OrderType
)

async def main():
    # Initialize client with session persistence
    async with FidelityAsyncClient(
        headless=True,
        session_file_path=Path("session.json")
    ) as client:
        
        # Try to restore session, otherwise login
        try:
            await client.load_session()
            print("Session restored successfully")
        except SessionValidationError:
            # Login with 2FA handling
            try:
                await client.login("username", "password", save_session=True)
            except AppNotificationRequiredError:
                input("Please approve the app notification and press Enter...")
                await client.confirm_2fa(save_session=True)
            except SMSCodeRequiredError:
                code = input("Enter SMS code: ")
                await client.submit_2fa(code, save_session=True)
            except TOTPCodeRequiredError:
                code = input("Enter TOTP code: ")
                await client.submit_2fa(code, save_session=True)
        
        # Get accounts
        accounts = await client.get_accounts()
        print(f"Found {len(accounts)} accounts")
        
        # Display account information
        for account in accounts:
            print(f"  {account.account_name}: ${account.total_value}")
        
        # Place a trade (dry run for safety)
        if accounts:
            order = await client.place_order(
                account_number=accounts[0].account_number,
                symbol="AAPL",
                quantity=Decimal("1"),
                action=OrderAction.BUY,
                order_type=OrderType.MARKET,
                dry=True  # Set to False for real trades
            )
            print(f"Order {'executed' if order.executed else 'failed'}")

if __name__ == "__main__":
    asyncio.run(main())
```

## Documentation

- [Full API Documentation](https://github.com/the-Jamz/pyfidelity/wiki)
- [Architecture Overview](docs/pyfidelity_hierarchy_flow.md)
