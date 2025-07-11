# Migration Guide: fidelity-api to pyfidelity

## Overview

This guide helps users migrate from the original fidelity-api library to the new pyfidelity architecture with async support, improved error handling, and better code organization.

## Key Changes

### 1. Package Structure
- **Old**: `from fidelity import Fidelity`
- **New**: `from pyfidelity import FidelityClient, AsyncFidelityClient`

### 2. Client Initialization
```python
# Old
from fidelity import Fidelity
fidelity = Fidelity()

# New - Sync Client
from pyfidelity import FidelityClient
client = FidelityClient()

# New - Async Client
from pyfidelity import AsyncFidelityClient
async_client = AsyncFidelityClient()
```

### 3. Authentication
```python
# Old
fidelity.login(username, password)

# New - Sync
client.login(username, password)

# New - Async
await async_client.login(username, password)
```

### 4. Account Operations
```python
# Old
accounts = fidelity.get_accounts()
positions = fidelity.get_positions()

# New - Sync
accounts = client.accounts.get_accounts()
positions = client.accounts.get_positions()

# New - Async
accounts = await async_client.accounts.get_accounts()
positions = await async_client.accounts.get_positions()
```

### 5. Trading Operations
```python
# Old
order = fidelity.place_order(symbol, quantity, order_type)

# New - Sync
order = client.trading.place_order(
    symbol=symbol,
    quantity=quantity,
    order_type=OrderType.MARKET
)

# New - Async
order = await async_client.trading.place_order(
    symbol=symbol,
    quantity=quantity,
    order_type=OrderType.MARKET
)
```

## Error Handling

### Old Error Handling
```python
try:
    fidelity.login(username, password)
except Exception as e:
    print(f"Login failed: {e}")
```

### New Error Handling
```python
from pyfidelity.exceptions import (
    AuthenticationError,
    TradingError,
    NetworkError
)

try:
    client.login(username, password)
except AuthenticationError as e:
    print(f"Authentication failed: {e}")
except NetworkError as e:
    print(f"Network error: {e}")
```

## Configuration

### Old Configuration
Configuration was handled through method parameters.

### New Configuration
```python
from pyfidelity.config import Config

# Custom configuration
config = Config(
    timeout=30,
    max_retries=3,
    headless=True
)

client = FidelityClient(config=config)
```

## Data Models

### Old Approach
Data was returned as dictionaries or basic objects.

### New Approach
Structured data models with validation:

```python
# Account information
account = client.accounts.get_account_info()
print(account.account_number)
print(account.total_value)

# Positions
positions = client.accounts.get_positions()
for position in positions:
    print(f"{position.symbol}: {position.quantity} shares")

# Orders
order = client.trading.get_order_status(order_id)
print(f"Order {order.order_id} status: {order.status}")
```

## Async Support

The new library provides full async support:

```python
import asyncio
from pyfidelity import AsyncFidelityClient

async def main():
    client = AsyncFidelityClient()
    
    try:
        await client.login(username, password)
        accounts = await client.accounts.get_accounts()
        
        # Place multiple orders concurrently
        orders = await asyncio.gather(
            client.trading.place_order("AAPL", 10, OrderType.MARKET),
            client.trading.place_order("GOOGL", 5, OrderType.MARKET),
        )
        
    finally:
        await client.close()

asyncio.run(main())
```

## Context Manager Support

Both sync and async clients support context managers:

```python
# Sync
with FidelityClient() as client:
    client.login(username, password)
    accounts = client.accounts.get_accounts()

# Async
async with AsyncFidelityClient() as client:
    await client.login(username, password)
    accounts = await client.accounts.get_accounts()
```

## Breaking Changes

1. **Import paths changed** - Update all imports
2. **Method signatures changed** - Some parameters are now required/optional differently
3. **Return types changed** - Data is now returned as structured models
4. **Error types changed** - Specific exception types instead of generic exceptions
5. **Configuration approach changed** - Use Config class instead of method parameters

## Compatibility Notes

- Python 3.8+ required (was 3.6+)
- New dependencies: `aiohttp`, `pydantic`
- Selenium version updated to 4.x

## Migration Checklist

- [ ] Update imports to use `fidelity_api`
- [ ] Update client initialization
- [ ] Update authentication calls
- [ ] Update account operation calls
- [ ] Update trading operation calls
- [ ] Update error handling
- [ ] Test with new data models
- [ ] Consider using async client for better performance
- [ ] Update configuration if needed
- [ ] Run tests to ensure compatibility

## Support

For migration assistance or questions:
- Check the examples in `examples/`
- Review the API documentation
- Open an issue on GitHub
