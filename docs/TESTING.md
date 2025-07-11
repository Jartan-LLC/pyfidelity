# Testing Guide for Fidelity API

## Overview

This document outlines the testing strategy for the Fidelity API library, including how to handle authentication securely for automated tests.

## Test Structure

### Unit Tests
- Located in `tests/`
- Test individual components in isolation
- Use mocking to avoid external dependencies
- Run with: `pytest -m unit`

### Integration Tests
- Test full workflows with real Fidelity services
- Require valid credentials
- Run with: `pytest -m integration`

## Credential Management for Testing

### Security Considerations

**NEVER** commit real credentials to version control. The testing framework supports multiple secure approaches:

### Option 1: Environment Variables (Recommended for CI/CD)

```bash
export FIDELITY_USERNAME="your_username"
export FIDELITY_PASSWORD="your_password"
export FIDELITY_TOTP_SECRET="your_totp_secret"  # Optional for 2FA
```

### Option 2: Local Configuration File (Development)

Create a `tests/config.local.py` file (ignored by git):

```python
# tests/config.local.py
TEST_CREDENTIALS = {
    "username": "your_username",
    "password": "your_password",
    "totp_secret": "your_totp_secret"  # Optional
}
```

### Option 3: Interactive Input (Manual Testing)

For manual testing, the framework can prompt for credentials:

```bash
pytest -m integration --interactive
```

## Test Categories

### Authentication Tests (`test_auth.py`)
- Login/logout functionality
- Session persistence
- 2FA handling
- Error scenarios

### Account Tests (`test_accounts.py`)
- Account information retrieval
- Balance checking
- Position listing

### Trading Tests (`test_trading.py`)
- Order placement
- Order status checking
- Order cancellation

## Running Tests

### All Tests
```bash
pytest
```

### Unit Tests Only
```bash
pytest -m unit
```

### Integration Tests (requires credentials)
```bash
pytest -m integration
```

### With Coverage
```bash
pytest --cov=fidelity_api --cov-report=html
```

## Continuous Integration

For CI/CD pipelines, use encrypted environment variables or secure secret management:

### GitHub Actions Example
```yaml
env:
  FIDELITY_USERNAME: ${{ secrets.FIDELITY_USERNAME }}
  FIDELITY_PASSWORD: ${{ secrets.FIDELITY_PASSWORD }}
```

### Test Data Isolation

Integration tests should:
- Use a dedicated test account when possible
- Avoid real money transactions
- Clean up any test orders/positions
- Use paper trading mode if available

## Mock Data

Unit tests use realistic mock data located in `tests/fixtures/` to ensure comprehensive testing without external dependencies.

## Best Practices

1. **Separate unit and integration tests** - Unit tests should run quickly without external dependencies
2. **Use descriptive test names** - Test names should clearly indicate what is being tested
3. **Test error conditions** - Include tests for various error scenarios
4. **Keep tests independent** - Each test should be able to run in isolation
5. **Use fixtures** - Reuse common setup code through pytest fixtures

## Security Notes

- Test credentials should have minimal permissions
- Consider using a separate test account
- Regularly rotate test credentials
- Monitor test account activity
- Never use production accounts for testing
