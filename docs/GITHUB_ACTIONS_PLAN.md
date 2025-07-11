# GitHub Actions Testing Setup Plan

## Overview

This document outlines the plan for setting up automated testing with GitHub Actions for the fidelity-api project, focusing on environment setup and testing infrastructure.

## Phase 1: Basic CI/CD Pipeline Setup

### 1.1 Environment Setup Workflow

**File**: `.github/workflows/ci.yml`

**Key Components:**
- **Python Matrix Testing**: Test against Python 3.9, 3.10, 3.11, 3.12
- **OS Matrix**: Ubuntu (primary), Windows, macOS (optional)
- **Dependency Caching**: Cache pip dependencies and Playwright browsers
- **Playwright Browser Installation**: Automated browser setup
- **Environment Variables**: Secure handling of test credentials

**Workflow Triggers:**
- Push to main branch
- Pull requests to main branch
- Manual dispatch for testing

### 1.2 Code Quality Checks

**Separate Workflow**: `.github/workflows/quality.yml`

**Components:**
- **Black Code Formatting**: Ensure consistent code style
- **Flake8 Linting**: Check for code quality issues
- **Import Sorting**: Verify import organization
- **Type Checking**: Static analysis (future enhancement)

## Phase 2: Testing Infrastructure

### 2.1 Unit Testing Setup

**Environment Requirements:**
- Python virtual environment
- Core dependencies (playwright, pyotp, playwright-stealth)
- Development dependencies (pytest, pytest-asyncio, pytest-mock, pytest-cov)
- Mock browser environment for unit tests

**Test Categories:**
- **Unit Tests**: No external dependencies, mocked browser
- **Integration Tests**: Require credentials (separate workflow)

### 2.2 Browser Environment Setup

**Playwright Configuration:**
- Firefox browser installation via `playwright install firefox`
- Headless mode for CI environment
- Browser caching to speed up subsequent runs
- Display server setup (Xvfb) for Linux environments

### 2.3 Credential Management Strategy

**For Unit Tests (No Credentials Needed):**
- Mock all external API calls
- Use fake credentials for testing authentication logic
- Test error handling without real API interactions

**For Integration Tests (Future Phase):**
- GitHub Secrets for storing test credentials
- Separate workflow that only runs on specific triggers
- Test account isolation and cleanup procedures

## Phase 3: Advanced Testing Features

### 3.1 Coverage Reporting

**Setup:**
- pytest-cov for coverage measurement
- Coverage reports uploaded to GitHub
- Coverage badges in README
- Minimum coverage thresholds

### 3.2 Performance Testing

**Components:**
- Basic performance benchmarks
- Memory usage monitoring
- Browser startup time measurements

### 3.3 Security Scanning

**Tools:**
- Dependency vulnerability scanning
- Secret detection in code
- Security linting rules

## Implementation Priority

### Immediate (Phase 1)
1. **Basic CI workflow** - Python matrix, dependency installation
2. **Playwright browser setup** - Automated browser installation
3. **Unit test execution** - Run existing unit tests with mocks
4. **Code quality checks** - Black formatting, Flake8 linting

### Short-term (Phase 2)
1. **Coverage reporting** - Measure and report test coverage
2. **Enhanced error handling** - Better CI failure reporting
3. **Caching optimization** - Speed up workflow execution
4. **Documentation updates** - Update docs with CI status

### Long-term (Phase 3)
1. **Integration test workflow** - Secure credential handling
2. **Performance monitoring** - Track performance over time
3. **Security scanning** - Automated security checks
4. **Release automation** - Automated versioning and releases

## Workflow File Structure

```
.github/
├── workflows/
│   ├── ci.yml              # Main CI/CD pipeline
│   ├── quality.yml         # Code quality checks
│   └── integration.yml     # Integration tests (future)
└── dependabot.yml          # Dependency updates
```

## Environment Variables and Secrets

### Required for CI
- None initially (unit tests only)

### Future Integration Testing
- `FIDELITY_TEST_USERNAME` - Test account username
- `FIDELITY_TEST_PASSWORD` - Test account password  
- `FIDELITY_TEST_TOTP_SECRET` - 2FA secret (optional)

## Success Criteria

### Phase 1 Success Metrics
- [ ] CI workflow runs successfully on all Python versions
- [ ] Playwright browsers install correctly
- [ ] Unit tests pass consistently
- [ ] Code quality checks pass
- [ ] Workflow completes in under 10 minutes

### Phase 2 Success Metrics
- [ ] Test coverage reporting works
- [ ] Caching reduces workflow time by 50%
- [ ] All test categories run in appropriate environments
- [ ] Documentation is automatically updated

## Risk Mitigation

### Browser Installation Issues
- **Risk**: Playwright browser installation failures
- **Mitigation**: Retry logic, fallback browsers, cached installations

### Credential Security
- **Risk**: Accidental credential exposure
- **Mitigation**: GitHub Secrets, separate workflows, audit logging

### Test Reliability
- **Risk**: Flaky tests due to timing issues
- **Mitigation**: Proper waits, retry mechanisms, test isolation

### Resource Usage
- **Risk**: Long-running workflows consuming GitHub Actions minutes
- **Mitigation**: Parallel execution, caching, selective test running

## Next Steps

1. **Create basic CI workflow** - Start with Python setup and unit tests
2. **Add Playwright browser installation** - Ensure browser environment works
3. **Implement code quality checks** - Add formatting and linting
4. **Test and iterate** - Refine based on initial results
5. **Document process** - Update contributing guidelines

This plan provides a solid foundation for automated testing while maintaining security and efficiency.
