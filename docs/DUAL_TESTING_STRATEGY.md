# Dual Testing Strategy for PyFidelity

## Overview

This document outlines a dual testing strategy for the PyFidelity library that separates credential-free automated testing from credential-required integration testing.

## Problem Statement

- **GitHub Actions** cannot securely store real Fidelity credentials for automated testing
- **Integration testing** requires real credentials to test authentication, account access, and trading functionality
- **Unit testing** alone is insufficient for a library that relies on browser automation

## Solution: Dual Testing Architecture

### 1. GitHub Actions Testing (Credential-Free)

**Purpose**: Automated testing on every push/PR without credentials

**What it tests**:
- Unit logic: Business logic, data parsing, validation functions
- Mock integration: Browser interactions with mocked responses
- Error handling: Exception handling and edge cases
- Utility functions: Validators, retry logic, logging

### 2. Local Integration Testing (Credential-Required)

**Purpose**: Real testing with Fidelity services for developers

**What it tests**:
- Authentication flow: Login, 2FA, session management
- Account operations: Account listing, balance retrieval, position fetching
- Trading operations: Order placement and validation (dry-run mode)
- Error scenarios: Invalid credentials, network issues

## Implementation Plan

### 1. Unit Testing Framework
```
tests/unit/
├── __init__.py
├── test_auth_unit.py        # Auth logic without browser
├── test_trading_unit.py     # Trading logic and validation
├── test_accounts_unit.py    # Account parsing and logic
├── test_utils.py            # Utility functions
└── mocks.py                 # Mock browser responses
```

**Key Tests**:
- Parameter validation and error handling
- Data parsing logic (CSV, HTML parsing)
- Business logic (price calculations, order validation)
- Utility functions (validators, retry logic)

### 2. Integration Testing Framework
```
tests/integration/
├── __init__.py
├── conftest.py              # Pytest fixtures and config
├── credentials.py           # Credential management
├── test_auth_integration.py # Real authentication tests
├── test_accounts_integration.py # Real account operations
└── test_trading_integration.py  # Real trading (dry-run only)
```

**Credential Management**:
1. Environment variables (`FIDELITY_USERNAME`, `FIDELITY_PASSWORD`, `FIDELITY_TOTP_SECRET`)
2. Local config file (`tests/integration/credentials.local.py` - gitignored)
3. Skip tests if no credentials available

### 3. Test Execution
```bash
# GitHub Actions (automatic)
pytest tests/unit/ -v --cov=pyfidelity

# Local integration (manual)
pytest tests/integration/ -v
```

## Security Considerations

- Never commit real credentials to version control
- Use environment variables or secure local files for credentials
- All trading tests use dry-run mode to prevent actual trades
- GitHub Actions runs without any credentials (no security risks)
- Integration tests are local-only

## Implementation Steps

1. **Create unit test structure** with mocked browser interactions
2. **Set up integration test framework** with secure credential management
3. **Update GitHub Actions** to run unit tests only
4. **Add simple commands** for running integration tests locally

## Benefits

- **Automated testing**: Fast, secure CI/CD without credentials
- **Complete local testing**: Full functionality testing with your credentials
- **Safety first**: Dry-run mode prevents accidental trades
- **Simple to use**: Clear separation between test types
