# Testing Guide for Swarm Provenance MCP

This document describes the comprehensive testing strategy designed to catch breaking changes early and ensure system reliability.

## Test Categories

### 1. **Smoke Tests** (`test_integration_smoke.py`)
Quick tests to verify basic functionality and catch obvious breakages:
- Gateway API endpoint availability
- MCP framework compatibility
- Basic data round-trip integrity
- Configuration stability

### 2. **Schema Compliance Tests** (`test_schema_compliance.py`)
Ensure MCP tool schemas remain valid and compatible:
- JSON schema validation
- Tool parameter consistency
- Gateway client method signatures
- Protocol compliance

### 3. **Performance Tests** (`test_performance_regression.py`)
Monitor system performance and resource usage:
- Response time baselines
- Memory usage tracking
- Concurrency handling
- Resource leak detection

Tests that assert on wall-clock time carry the `performance` marker. The
`--run-performance` flag is required to run them. Without it, pytest skips them
and still reports success, because machine load makes them fail at random.
The resource leak checks in this module run without the flag.

### 4. **Security Tests** (`test_security_safety.py`)
Prevent security vulnerabilities and ensure safe data handling:
- Input validation and sanitization
- Error message security
- Configuration safety
- Dependency vulnerability tracking: CI runs `pip-audit` on every version in
  `uv.lock` (the "Security audit" job in `regression_tests.yml`) and fails on
  a known advisory

## Running Tests

### Local Testing

#### Quick Smoke Test (< 30 seconds)
```bash
python run_regression_tests.py --quick
```

#### Security-Focused Testing
```bash
python run_regression_tests.py --security
```

#### Performance Testing
```bash
python run_regression_tests.py --performance
```

#### Full Test Suite
```bash
python run_regression_tests.py --full
```

### Individual Test Categories

```bash
# Schema compliance
pytest tests/test_schema_compliance.py -v

# Performance (--run-performance is required, or the timing tests are
# skipped)
pytest tests/test_performance_regression.py --run-performance -v

# Security tests
pytest tests/test_security_safety.py -v

# Integration smoke tests
pytest tests/test_integration_smoke.py -v

# Docker tests (requires Docker)
pytest tests/test_docker.py -v
```

### CI/CD Integration

Tests run automatically on:
- Every pull request to `main` or `development` (`Tests` workflow: unit tests, fresh-install smoke, image smoke)
- Every push to `main` or `development` (`Tests` workflow). It builds and starts the Docker image but never pushes it; `docker-publish.yml` runs the same workflow on a release tag before the approved image push
- Every night at 02:00 UTC, and on a manual run (`Regression and Safety Tests` workflow, `regression_tests.yml`)

The nightly workflow does not run on pull requests or pushes. It looks for
problems that appear without a code change:
- The "Security audit" job runs `pip-audit` on the versions in `uv.lock`, and
  `bandit`, which fails on a finding of medium or high severity.
- The `version-ranges` job installs the newest versions that the ranges in
  `pyproject.toml` allow, without `uv.lock` (`uv sync --upgrade`, uv's default
  "highest" resolution), and runs the unit tests on Python 3.10 and 3.13. A
  user who installs the package gets these versions, so a new upstream release
  that breaks the package fails here first. The lowest versions in the ranges
  are not tested.
- The smoke, performance, compatibility and Docker jobs use `uv.lock`. A failed
  job of any kind fails the run.

When a run fails, the `report-failure` job opens the issue "Nightly regression
workflow is failing", or comments on it while it is open. Close the issue when
the workflow passes again.

A second cron runs the `schedule-check` job every Monday at 06:00 UTC (and on a
manual run). It fails, and reports in the same issue, when the newest nightly
run started more than 2 days ago. It cannot detect every way the nightly stops.
GitHub disables scheduled workflows in a public repository after 60 days
without repository activity, and that disables both crons, so this check stops
too. GitHub runs scheduled workflows from the default branch (`main`) only.

## By default, the test run never touches the production gateway

`tests/conftest.py` sets `SWARM_GATEWAY_URL` to `SWARM_TEST_GATEWAY_URL`, or to a
closed local port if that is unset, before the package is imported. A shell
`SWARM_GATEWAY_URL` or `.env` value does not leak into tests. Tests marked
`integration` are skipped unless `--run-integration` is passed, and tests marked
`performance` are skipped unless `--run-performance` is passed. Unless
`SWARM_TEST_ALLOW_PRODUCTION=1` is set as described below, any request to the
production gateway host fails the test that sent it.

The run fails closed. If `SWARM_TEST_GATEWAY_URL` names the production
gateway, pytest stops with a usage error before any test runs. To run against
production on purpose, also set `SWARM_TEST_ALLOW_PRODUCTION=1`
in the environment, not in the env file. Each such run can buy real stamps.
The opt-in turns the guard off for the whole selected test run, so select only
the integration tests:

```bash
SWARM_TEST_GATEWAY_URL=https://provenance-gateway.datafund.io \
SWARM_TEST_ALLOW_PRODUCTION=1 pytest -m integration --run-integration
```

Test modules have no `__main__` blocks that buy stamps: run them through
pytest.

To check that a fresh install starts, lists its tools and serves the
`provenance://skills` guide:

```bash
python scripts/mcp_stdio_smoke.py -- swarm-provenance-mcp
python scripts/mcp_stdio_smoke.py -- docker run -i --rm swarm-provenance-mcp
```

## Test Markers

Use pytest markers to run specific test categories:

```bash
# Integration tests only (skipped unless --run-integration is given;
# point them at a local gateway; to target production on purpose, see above)
SWARM_TEST_GATEWAY_URL=http://localhost:8000 pytest -m integration --run-integration

# Performance tests only (--run-performance is required, or they are skipped)
pytest -m performance --run-performance
```

## Expected Baselines

### Performance Baselines
- Server creation: < 1 second
- Tool handler response: < 100ms (without network)
- Gateway client initialization: < 100ms
- Memory increase: < 50MB for basic objects

### Security Requirements
- No secrets in logs
- Input validation for all user data
- Size limits enforced (4KB for uploads)
- Safe error handling without information leakage

### Reliability Requirements
- All tool schemas must be valid JSON Schema
- Required parameters properly declared
- Error responses follow MCP protocol
- No resource leaks (memory, file descriptors, connections)

### 5. **Docker Tests** (`test_docker.py`)
Validate Docker containerization is correct:
- Build succeeds with and without VERSION arg
- Container runs as non-root `mcp` user
- PYTHONUNBUFFERED is set for stdio reliability
- Environment variables are passed through
- No ports exposed (stdio server)
- .dockerignore excludes tests, .git, .env
- Package source is present in image
- OCI metadata labels are set correctly

> **Note**: Docker tests require Docker to be installed and running. They are automatically skipped if Docker is unavailable.

## Adding New Tests

### When to Add Regression Tests

1. **After fixing a bug** - Add a test that would have caught the bug
2. **When adding new features** - Add tests for the new functionality
3. **When dependencies change** - Add compatibility tests
4. **When performance requirements change** - Update baseline expectations

### Test File Organization

- `test_integration_smoke.py` - Basic functionality verification
- `test_schema_compliance.py` - API and schema validation
- `test_performance_regression.py` - Performance monitoring
- `test_security_safety.py` - Security and safety validation
- `test_docker.py` - Docker build, runtime, and context validation

### Writing New Tests

Follow these patterns:

```python
class TestNewFeature:
    """Test category description."""

    def test_specific_behavior(self):
        """Test that specific behavior works correctly."""
        # Arrange
        setup_code()

        # Act
        result = perform_action()

        # Assert
        assert result == expected, "Clear failure message"
```

### Performance Test Guidelines

```python
def test_performance_baseline(self):
    """Test performance meets baseline."""
    start_time = time.time()

    perform_operation()

    duration = time.time() - start_time
    assert duration < BASELINE_TIME, f"Operation too slow: {duration:.3f}s"
```

### Security Test Guidelines

```python
def test_input_validation(self):
    """Test input validation prevents security issues."""
    malicious_inputs = [
        "'; DROP TABLE users; --",
        "<script>alert('xss')</script>",
        "../../../etc/passwd"
    ]

    for malicious_input in malicious_inputs:
        # Should handle safely, not crash or execute
        with pytest.raises(ValueError):  # or handle gracefully
            vulnerable_function(malicious_input)
```

## Continuous Monitoring

### Automated Alerts

Tests are configured to alert on:
- Security test failures
- Schema compliance issues
- Resource leak detection

### Manual Review Triggers

Review tests when:
- Test success rate drops below 95%
- New vulnerabilities discovered in dependencies
- Major version updates of dependencies
- Performance characteristics change significantly

## Troubleshooting

### Common Issues

#### Test Environment Setup
```bash
# Install the test dependencies at the versions in uv.lock, as CI does
uv sync --locked --extra test

# Or install all dev dependencies
uv sync --locked --extra dev
```

CI installs every test and audit tool from `uv.lock`, so a CI run and a
local run use the same versions. `uv sync --locked` fails when `uv.lock` does
not match `pyproject.toml`; run `uv lock` and commit the result. See
`RELEASING.md`, "The lockfile (uv.lock)".

#### Performance Test Failures
- Check system load during test execution
- Verify no other resource-intensive processes running
- Consider adjusting baselines for slower hardware

#### Integration Test Failures
- Verify gateway service is running (for integration tests)
- Check network connectivity
- Validate environment variables are set correctly

#### Security Test Warnings
- Review any new dependencies for known vulnerabilities
- Update security baselines if legitimate changes
- Investigate any unexpected security test failures immediately

### Getting Help

- Check test output for specific failure details
- Review GitHub Actions logs for CI failures
- Consult the main README.md for general setup issues
- File issues on GitHub for persistent test failures

## Maintenance

### Regular Tasks

- **Weekly**: Review test success rates and performance trends
- **Monthly**: Update security dependency baselines
- **Quarterly**: Review and update performance baselines
- **Per release**: Verify all tests pass and update documentation

### Baseline Updates

Update performance baselines when:
1. Hardware specifications change
2. Dependencies are updated significantly
3. Code optimizations are implemented
4. Test consensus shows baselines are too strict/loose

Document baseline changes in commit messages and version notes.