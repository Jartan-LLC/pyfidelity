# Fidelity API v2 - Architecture Plan

## Revised Goals
- **No Backward Compatibility**: Clean slate design without legacy constraints
- **Dual Interface**: Both async and sync support as first-class citizens
- **Manual Testing**: Secure credential input for testing, manually triggered CI/CD
- **MVP Focus**: Authentication, trading operations, account holdings management

## Revised Architecture

### Project Structure
```
fidelity_api/
├── __init__.py                # Main exports
├── exceptions.py              # Custom exception hierarchy
├── config.py                 # Configuration management
├── models/                   # Data models and types
│   ├── __init__.py
│   ├── account.py           # Account data models
│   ├── order.py             # Order/transaction models
│   └── position.py          # Holdings/position models
├── core/                    # Core functionality
│   ├── __init__.py
│   ├── auth.py             # Authentication module
│   ├── accounts.py         # Account management
│   ├── trading.py          # Trading operations
│   └── browser.py          # Browser management utilities
├── clients/                # Client interfaces
│   ├── __init__.py
│   ├── async_client.py     # Async client implementation
│   └── sync_client.py      # Sync client implementation
└── utils/                  # Utilities
    ├── __init__.py
    ├── retry.py           # Retry logic with backoff
    ├── logging.py         # Structured logging
    └── validators.py      # Input validation
```

## Implementation Phases

### Phase 1: Foundation & Core Architecture
1. **Exception System**: Custom exception hierarchy for different error types
2. **Configuration**: Centralized settings and URL management
3. **Data Models**: Type-safe models for accounts, orders, positions
4. **Browser Utilities**: Shared browser management and waiting logic

### Phase 2: Core Modules
1. **Authentication Module**: Login, 2FA, session management
2. **Account Module**: Account listing, details, holdings
3. **Trading Module**: Buy/sell orders, order management

### Phase 3: Client Interfaces
1. **Async Client**: Primary async implementation using async Playwright
2. **Sync Client**: Independent sync implementation (not wrapper)
3. **Unified API**: Consistent interface between both clients

### Phase 4: Testing & Quality
1. **Unit Tests**: Mock-based testing for business logic
2. **Integration Tests**: Manual credential input for real API testing
3. **Manual CI/CD**: Triggered testing pipeline with secure credential handling

## Key Design Principles

### 1. Async-First Design
- Async implementation as the primary architecture
- Sync client as independent implementation sharing core modules
- No async-to-sync wrappers that could cause blocking issues

### 2. Clean Error Handling
```python
class FidelityAPIError(Exception): pass
class AuthenticationError(FidelityAPIError): pass
class TradingError(FidelityAPIError): pass
class AccountError(FidelityAPIError): pass
class NetworkError(FidelityAPIError): pass
```

### 3. Type Safety
- Full type annotations throughout
- Pydantic models for data validation
- Runtime type checking for critical operations

### 4. Resource Management
- Context managers for browser lifecycle
- Automatic cleanup and session management
- Connection pooling for multiple operations

### 5. Modular Design
- Each module handles one concern
- Dependency injection for testability
- Plugin architecture for extensibility

## Testing Strategy

### Unit Testing
- Mock browser responses and interactions
- Test business logic without browser dependency
- Fast, reliable tests for core functionality

### Integration Testing
- Manual credential input via environment variables or secure prompts
- Real browser testing against Fidelity systems
- Comprehensive test scenarios for critical paths

### CI/CD Approach
- Manual trigger only (no automatic runs)
- Secure credential handling (never stored in repo)
- Lightweight pipeline focused on code quality and unit tests
- Integration tests run separately with manual credential provision

## API Design Preview

### Async Client
```python
async with FidelityAsyncClient() as client:
    await client.login(username, password, totp_secret)
    accounts = await client.get_accounts()
    positions = await client.get_positions(account_id)
    order = await client.place_order(symbol="AAPL", quantity=10, action="buy")
```

### Sync Client
```python
with FidelitySyncClient() as client:
    client.login(username, password, totp_secret)
    accounts = client.get_accounts()
    positions = client.get_positions(account_id)
    order = client.place_order(symbol="AAPL", quantity=10, action="buy")
```

## Next Steps
1. Implement Phase 1: Foundation & Core Architecture
2. Build core modules (auth, accounts, trading)
3. Create dual client interfaces
4. Implement testing framework
5. Add documentation and examples

This approach eliminates backward compatibility constraints while providing clean, modern async/sync interfaces with robust error handling and testing capabilities.
