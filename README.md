# PyFidelity

A modern, async/sync Python library for Fidelity trading automation with comprehensive error handling, type safety, and clean architecture.

## 🚀 Features

- **Dual Interface**: Both async and sync support as first-class citizens
- **Type Safe**: Full type annotations with runtime validation
- **Modern Architecture**: Clean, modular design with separation of concerns
- **Robust Error Handling**: Comprehensive exception hierarchy with detailed error messages
- **Retry Logic**: Built-in exponential backoff for handling transient failures
- **Session Management**: Automatic session handling with configurable expiration
- **2FA Support**: TOTP and SMS-based two-factor authentication
- **Dry Run Mode**: Safe order preview without execution (enabled by default)
- **Comprehensive Logging**: Structured logging with sensitive data protection

## 📦 Installation

```bash
pip install pyfidelity
```

After installation, you'll need to install Playwright browsers:

```bash
playwright install
```

## 🔧 Quick Start

### Async Usage

```python
import asyncio
from fidelity_api import FidelityAsyncClient

async def main():
    async with FidelityAsyncClient() as client:
        # Login with 2FA support
        await client.login(username, password, totp_secret)
        
        # Get accounts
        accounts = await client.get_accounts()
        print(f"Found {len(accounts)} accounts")
        
        # Get positions
        positions = await client.get_positions(accounts[0].account_number)
        
        # Place a dry run order (safe preview)
        order = await client.buy(
            symbol="AAPL",
            quantity=10,
            account_number=accounts[0].account_number,
            dry_run=True  # Preview only - no actual trade
        )
        print(f"Order preview: {order.status}")

asyncio.run(main())
```

### Sync Usage

```python
from fidelity_api import FidelitySyncClient

with FidelitySyncClient() as client:
    # Login
    client.login(username, password, totp_secret)
    
    # Get accounts and positions
    accounts = client.get_accounts()
    positions = client.get_positions()
    
    # Place a limit order (dry run)
    order = client.sell(
        symbol="TSLA",
        quantity=5,
        account_number=accounts[0].account_number,
        limit_price=200.00,
        dry_run=True
    )
```

## 🔐 Authentication

### TOTP (Recommended)

```python
# Using TOTP secret for automatic 2FA
await client.login(username, password, totp_secret="YOUR_TOTP_SECRET")
```

### SMS 2FA

```python
try:
    await client.login(username, password)
except TwoFactorAuthError:
    # SMS code required
    sms_code = input("Enter SMS code: ")
    await client.login_with_sms_code(sms_code)
```

## 📊 Account Management

```python
# Get all accounts
accounts = await client.get_accounts()

# Get specific account
account = await client.get_account("Z12345678")

# Get account summary
summary = await client.get_account_summary()
print(f"Total balance: {summary.formatted_total_balance}")

# Get positions for all accounts
all_positions = await client.get_positions()

# Get positions for specific account
positions = await client.get_positions("Z12345678")
```

## 💹 Trading

### Basic Orders

```python
# Market buy order (dry run by default)
order = await client.buy(
    symbol="AAPL",
    quantity=10,
    account_number="Z12345678"
)

# Limit sell order
order = await client.sell(
    symbol="TSLA", 
    quantity=5,
    account_number="Z12345678",
    limit_price=250.00
)
```

### Advanced Orders

```python
from fidelity_api.models import OrderAction, OrderType

# Custom order with all parameters
order = await client.place_order(
    symbol="NVDA",
    quantity=10,
    action=OrderAction.BUY,
    account_number="Z12345678",
    order_type=OrderType.LIMIT,
    limit_price=500.00,
    extended_hours=True,
    dry_run=False  # REAL ORDER - BE CAREFUL!
)
```

## 🛡️ Safety Features

### Dry Run Mode (Default)

All trading operations default to `dry_run=True` for safety:

```python
# This will only preview the order, not execute it
order = await client.buy("AAPL", 10, account_number)

# To execute real orders, explicitly set dry_run=False
order = await client.buy("AAPL", 10, account_number, dry_run=False)
```

### Error Handling

```python
from fidelity_api.exceptions import (
    AuthenticationError,
    TradingError,
    InsufficientFundsError,
    InvalidOrderError
)

try:
    order = await client.buy("AAPL", 1000000, account_number, dry_run=False)
except InsufficientFundsError:
    print("Not enough funds for this order")
except InvalidOrderError as e:
    print(f"Order parameters invalid: {e}")
except TradingError as e:
    print(f"Trading error: {e}")
```

## ⚙️ Configuration

### Environment Variables

```bash
export FIDELITY_HEADLESS=true
export FIDELITY_TIMEOUT=30000
export FIDELITY_MAX_RETRIES=3
```

### Custom Configuration

```python
from fidelity_api.config import config

# Modify configuration
config.browser.headless = False
config.retry.max_attempts = 5
config.timeouts.page_load = 60000
```

## 🧪 Testing

The library includes comprehensive testing capabilities:

### Unit Tests (Mock-based)

```bash
pip install pyfidelity[test]
pytest tests/
```

### Integration Tests (Manual)

For integration tests with real Fidelity systems:

```bash
# Set credentials securely
export FIDELITY_USERNAME="your_username"
export FIDELITY_PASSWORD="your_password"
export FIDELITY_TOTP_SECRET="your_totp_secret"

# Run integration tests
pytest tests/integration/ --manual-auth
```

## 📚 API Reference

### Client Classes

- `FidelityAsyncClient`: Async client for all operations
- `FidelitySyncClient`: Sync client for all operations

### Models

- `Account`: Account information and balances
- `Position`: Holdings and position data
- `Order`: Order details and status
- `OrderRequest`: Order parameters for placement

### Exceptions

- `FidelityAPIError`: Base exception
- `AuthenticationError`: Login/session errors
- `TradingError`: Trading operation errors
- `AccountError`: Account access errors
- `ValidationError`: Input validation errors

## 🔄 Migration from v1

The v2 API is a complete rewrite and is not backward compatible with v1. Key differences:

### v1 (Old)
```python
from fidelity import fidelity

browser = fidelity.FidelityAutomation(headless=False)
browser.login(username, password)
accounts = browser.getAccountInfo()
```

### v2 (New)
```python
from fidelity_api import FidelityAsyncClient

async with FidelityAsyncClient() as client:
    await client.login(username, password)
    accounts = await client.get_accounts()
```

## 🤝 Contributing

1. Fork the repository
2. Create a feature branch
3. Make your changes with tests
4. Run the test suite
5. Submit a pull request

## ⚠️ Disclaimer

This project is not affiliated with Fidelity Investments. Use at your own risk. The authors are not responsible for any financial losses or damages that may occur from using this software.

## 📄 License

MIT License - see LICENSE file for details.

## 🆘 Support

- **Issues**: [GitHub Issues](https://github.com/JartanFTW/pyfidelity/issues)
- **Discussions**: [GitHub Discussions](https://github.com/JartanFTW/pyfidelity/discussions)
- **Documentation**: [Wiki](https://github.com/JartanFTW/pyfidelity/wiki)

## 🏗️ Architecture

The library follows a clean, modular architecture:

```
fidelity_api/
├── clients/          # High-level client interfaces
├── core/            # Core business logic modules
├── models/          # Data models and types
├── utils/           # Utilities and helpers
├── exceptions.py    # Exception hierarchy
└── config.py        # Configuration management
```

### Key Design Principles

- **Separation of Concerns**: Each module has a single responsibility
- **Type Safety**: Full type annotations throughout
- **Error Handling**: Structured exceptions with context
- **Testability**: Modular design enables comprehensive testing
- **Extensibility**: Plugin architecture for future enhancements

## 🚦 Roadmap

- [ ] WebSocket support for real-time data
- [ ] Options trading support
- [ ] Advanced order types (OCO, bracket orders)
- [ ] Portfolio analysis tools
- [ ] Paper trading mode
- [ ] REST API wrapper (if Fidelity provides one)

---

**Happy Trading! 📈**
