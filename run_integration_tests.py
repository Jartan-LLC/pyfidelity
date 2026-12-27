#!/usr/bin/env python3
"""Integration Test Runner.

This script runs all integration tests in a single pytest session to ensure
proper session-scoped fixture behavior and single authentication.

Usage:
    python run_integration_tests.py [--auth-method METHOD] [--verbose] [--clear-session]
    python run_integration_tests.py --test-ticker TICKER --account-number ACCOUNT --no-dry
"""

import argparse
import asyncio
import subprocess
import sys
from pathlib import Path

from tests.integration.conftest import clear_session

# Add the project root to Python path
project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))


def get_test_files(test_types: list[str]) -> list[str]:
    """Returns filtered test files based on test types.

    Args:
        test_types: List of test types to include ("accounts", "trading")

    Returns:
        List of test file paths in execution order
    """
    # Authentication test always runs first
    test_files = ["tests/integration/test_00_authentication.py"]

    # Add test files based on requested types
    if "accounts" in test_types:
        test_files.append("tests/integration/test_01_accounts.py")
    if "trading" in test_types:
        test_files.append("tests/integration/test_02_trading.py")

    return test_files


def confirm_live_trading() -> bool:
    """Interactive confirmation for live trading mode.

    Returns:
        bool: True if user confirms, False otherwise
    """
    print("\nWARNING: Live trading mode enabled!")
    print("This will execute REAL trades with REAL money.")
    print("Make sure you understand the risks involved.")

    while True:
        response = input("\nDo you want to proceed with live trading? (yes/no): ").strip().lower()
        if response == "yes":
            print("✅ Live trading confirmed. Proceeding...")
            return True
        if response in ["no", "n"]:
            print("❌ Live trading cancelled.")
            return False
        print("Please enter 'yes' or 'no'")


def build_pytest_args(args: argparse.Namespace) -> list[str]:
    """Constructs pytest command arguments.

    Args:
        args: Parsed command line arguments

    Returns:
        List of pytest command arguments
    """
    # Get filtered test files
    test_files = get_test_files(args.test_types)

    # Build base command
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        *test_files,
        "--run-integration",
        "-v",
        "--capture=no",
        "--junitxml=pytest-results.xml",
        f"--auth-method={args.auth_method}",
    ]

    # Add test ticker and account if trading tests are enabled
    if "trading" in args.test_types:
        cmd.append(f"--test-ticker={args.test_ticker}")
        if args.account_number:
            cmd.append(f"--account-number={args.account_number}")

    # Add penny stock ticker if provided
    if hasattr(args, "penny_stock_ticker") and args.penny_stock_ticker:
        cmd.append(f"--penny-stock-ticker={args.penny_stock_ticker}")

    # Add dry mode setting
    cmd.append(f"--dry={'true' if args.dry else 'false'}")

    # Add headless mode setting
    cmd.append(f"--headless={'true' if args.headless else 'false'}")

    # Frame arguments and locals would put the password into the output and the JUnit
    # XML. --tb=native prints the full stack without them; pytest's default, auto,
    # prints arguments, so --tb is always set.
    if args.verbose:
        cmd.append("--tb=native")
    else:
        cmd.append("--tb=short")

    return cmd


def argument_error(args: argparse.Namespace) -> str | None:
    """Return why the parsed arguments cannot run, or None if they can.

    Args:
        args: Parsed command line arguments

    Returns:
        The message for parser.error(), or None.
    """
    if "trading" not in args.test_types:
        return None
    if not args.test_ticker:
        return "--test-ticker is required when trading tests are enabled"
    if not args.dry and not args.account_number:
        return "--account-number is required with --no-dry: live orders need an account you chose"
    return None


def run_integration_tests(args: argparse.Namespace) -> bool:
    """Run integration tests based on provided arguments.

    Args:
        args: Parsed command line arguments

    Returns:
        bool: True if all tests passed, False otherwise
    """
    # Check for live trading confirmation
    if not args.dry and "trading" in args.test_types and not confirm_live_trading():
        return False

    # Get filtered test files
    test_files = get_test_files(args.test_types)

    print("\n📊 Running integration tests")
    print(f"🔐 Authentication method: {args.auth_method}")
    print(f"📁 Test types: {', '.join(args.test_types)}")
    print(f"📁 Test files: {len(test_files)} files")

    if "trading" in args.test_types:
        print(f"📈 Test ticker: {args.test_ticker}")
        print(f"💰 Trading mode: {'DRY RUN' if args.dry else 'LIVE TRADING'}")

    # Build pytest command using helper function
    cmd = build_pytest_args(args)

    if args.verbose:
        print("🔍 Verbose mode enabled")

    print(f"\n🚀 Executing: {' '.join(cmd)}")
    print("=" * 80)

    # Run pytest with filtered tests. The command is this interpreter, pytest and
    # this script's own options; the return code is read below.
    result = subprocess.run(cmd, cwd=project_root, check=False)  # noqa: S603

    print("=" * 80)
    if result.returncode == 0:
        print("✅ All integration tests passed!")
        return True
    print("❌ Some integration tests failed")
    return False


def main() -> int:
    """Parse the command line, run the integration tests and return the exit status."""
    parser = argparse.ArgumentParser(
        description="Run integration tests with session management",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python run_integration_tests.py                                    # Run all tests (dry mode, headless)
  python run_integration_tests.py --test-types accounts              # Run only accounts tests
  python run_integration_tests.py --test-types trading --test-ticker AAPL  # Run only trading tests
  python run_integration_tests.py --test-ticker AAPL --account-number Z12345678 --no-dry  # Live trading tests
  python run_integration_tests.py --verbose --clear-session          # Verbose with fresh session
  python run_integration_tests.py --no-headless                      # Run with visible browser UI
        """,
    )

    parser.add_argument(
        "--test-types",
        nargs="+",
        choices=["accounts", "trading"],
        default=["accounts", "trading"],
        help="Types of tests to run (default: accounts trading)",
    )

    parser.add_argument(
        "--test-ticker",
        help="Stock ticker symbol for trading tests (required when trading tests enabled)",
    )

    parser.add_argument(
        "--account-number",
        help=(
            "Account the trading tests place their orders in (required with --no-dry; "
            "a dry run without it uses the first account listed)"
        ),
    )

    parser.add_argument(
        "--penny-stock-ticker",
        help="Optional ticker of a stock under $1.00, for the test that a market order for it is refused",
    )

    parser.add_argument(
        "--dry",
        action="store_true",
        default=True,
        help="Run trading tests in dry mode (default: true)",
    )

    parser.add_argument(
        "--no-dry", dest="dry", action="store_false", help="Disable dry mode to enable live trading"
    )

    parser.add_argument(
        "--auth-method",
        choices=["session-restore", "auto"],
        default="auto",
        help="Authentication method to use for setup (default: auto)",
    )

    parser.add_argument(
        "--clear-session", action="store_true", help="Clear existing session before running tests"
    )

    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Run tests in verbose mode with detailed error information",
    )

    parser.add_argument(
        "--headless",
        action="store_true",
        default=True,
        help="Run browser in headless mode (default: true)",
    )

    parser.add_argument(
        "--no-headless",
        dest="headless",
        action="store_false",
        help="Disable headless mode to show browser UI",
    )

    args = parser.parse_args()

    error = argument_error(args)
    if error:
        parser.error(error)

    print("🚀 PyFidelity Integration Test Runner")
    print("=" * 50)

    # Clear session if requested
    if args.clear_session:
        asyncio.run(clear_session())

    # Run integration tests with new parameter system
    success = run_integration_tests(args)

    # Final status
    print("\n" + "=" * 50)
    if success:
        print("🎉 All async integration tests completed successfully!")
        print("\n💡 Tips:")
        print("   - Session is saved and will be reused for future test runs")
        print("   - Use --clear-session to force re-authentication")
        print("   - Use --verbose for detailed error information")
        print("   - Use --auth-method to test specific authentication methods")
        return 0
    print("❌ Async integration tests failed")
    print("\n🔧 Troubleshooting:")
    print("   - Check your credentials in tests/integration/credentials.py")
    print("   - Try --clear-session to force fresh authentication")
    print("   - Use --verbose for detailed error information")
    return 1


if __name__ == "__main__":
    sys.exit(main())

# TODO add status output for presence of FIDELITY_USERNAME, FIDELITY_PASSWORD, and TOTP_SECRET environment variables before proceeding.
# TODO remove all emojis.
