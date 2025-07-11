"""
Basic usage examples for PyFidelity.

Demonstrates both async and sync usage patterns for common operations.
"""

import asyncio
import logging
from decimal import Decimal

# Import the new API
from fidelity_api import FidelityAsyncClient, FidelitySyncClient
from fidelity_api.exceptions import AuthenticationError, TwoFactorAuthError, TradingError


# Setup logging to see what's happening
logging.basicConfig(level=logging.INFO)


async def async_example():
    """Example using the async client."""
    print("=== Async Client Example ===")
    
    # Use async context manager for automatic cleanup
    async with FidelityAsyncClient(headless=False) as client:
        try:
            # Login (replace with your credentials)
            username = input("Username: ")
            password = input("Password: ")
            totp_secret = input("TOTP Secret (optional, press enter to skip): ") or None
            
            print("Logging in...")
            success = await client.login(username, password, totp_secret)
            
            if not success:
                print("Login failed!")
                return
            
            print(f"✓ Logged in as: {client.username}")
            
            # Get accounts
            print("\nFetching accounts...")
            accounts = await client.get_accounts()
            
            print(f"Found {len(accounts)} accounts:")
            for account in accounts:
                print(f"  - {account.display_name}: {account.formatted_available_cash}")
            
            # Get positions for first account
            if accounts:
                first_account = accounts[0]
                print(f"\nFetching positions for {first_account.display_name}...")
                
                positions = await client.get_positions(first_account.account_number)
                
                print(f"Found {len(positions)} positions:")
                for position in positions[:5]:  # Show first 5
                    print(f"  - {position.symbol}: {position.formatted_quantity} @ {position.formatted_last_price}")
                
                # Example dry run trade
                print(f"\nPlacing dry run order...")
                try:
                    order = await client.buy(
                        symbol="AAPL",
                        quantity=1,
                        account_number=first_account.account_number,
                        dry_run=True  # Safe preview only
                    )
                    
                    print(f"✓ Order preview successful:")
                    print(f"  - {order.action.value.title()} {order.formatted_quantity} {order.symbol}")
                    print(f"  - Status: {order.status.value}")
                    print(f"  - Account: {order.account_number}")
                    
                except TradingError as e:
                    print(f"✗ Order failed: {e}")
            
            # Get account summary
            print("\nFetching account summary...")
            summary = await client.get_account_summary()
            print(f"Total Balance: {summary.formatted_total_balance}")
            print(f"Available Cash: {summary.formatted_total_available_cash}")
            
        except TwoFactorAuthError as e:
            print(f"2FA required: {e}")
            # In a real app, you'd prompt for SMS code and call:
            # await client.login_with_sms_code(sms_code)
            
        except AuthenticationError as e:
            print(f"Authentication failed: {e}")
            
        except Exception as e:
            print(f"Error: {e}")


def sync_example():
    """Example using the sync client."""
    print("\n=== Sync Client Example ===")
    
    # Use context manager for automatic cleanup
    with FidelitySyncClient(headless=False) as client:
        try:
            # Login (replace with your credentials)
            username = input("Username: ")
            password = input("Password: ")
            totp_secret = input("TOTP Secret (optional, press enter to skip): ") or None
            
            print("Logging in...")
            success = client.login(username, password, totp_secret)
            
            if not success:
                print("Login failed!")
                return
            
            print(f"✓ Logged in as: {client.username}")
            
            # Get accounts
            print("\nFetching accounts...")
            accounts = client.get_accounts()
            
            print(f"Found {len(accounts)} accounts:")
            for account in accounts:
                print(f"  - {account.display_name}: {account.formatted_available_cash}")
            
            # Get positions for first account
            if accounts:
                first_account = accounts[0]
                print(f"\nFetching positions for {first_account.display_name}...")
                
                positions = client.get_positions(first_account.account_number)
                
                print(f"Found {len(positions)} positions:")
                for position in positions[:5]:  # Show first 5
                    print(f"  - {position.symbol}: {position.formatted_quantity} @ {position.formatted_last_price}")
                
                # Example dry run trade
                print(f"\nPlacing dry run order...")
                try:
                    order = client.sell(
                        symbol="TSLA",
                        quantity=1,
                        account_number=first_account.account_number,
                        limit_price=200.00,  # Limit order
                        dry_run=True  # Safe preview only
                    )
                    
                    print(f"✓ Order preview successful:")
                    print(f"  - {order.action.value.title()} {order.formatted_quantity} {order.symbol}")
                    print(f"  - Type: {order.order_type.value.title()}")
                    print(f"  - Limit Price: {order.formatted_limit_price}")
                    print(f"  - Status: {order.status.value}")
                    
                except TradingError as e:
                    print(f"✗ Order failed: {e}")
            
        except TwoFactorAuthError as e:
            print(f"2FA required: {e}")
            # In a real app, you'd prompt for SMS code and call:
            # client.login_with_sms_code(sms_code)
            
        except AuthenticationError as e:
            print(f"Authentication failed: {e}")
            
        except Exception as e:
            print(f"Error: {e}")


def advanced_example():
    """Advanced usage examples."""
    print("\n=== Advanced Examples ===")
    
    with FidelitySyncClient() as client:
        # Example: Custom order with all parameters
        order_request = {
            'symbol': 'NVDA',
            'quantity': 10,
            'action': 'buy',
            'account_number': 'Z12345678',  # Replace with real account
            'order_type': 'limit',
            'limit_price': 500.00,
            'extended_hours': True,
            'dry_run': True
        }
        
        print("Advanced order example (would require login):")
        print(f"  - Buy {order_request['quantity']} shares of {order_request['symbol']}")
        print(f"  - Limit price: ${order_request['limit_price']}")
        print(f"  - Extended hours: {order_request['extended_hours']}")
        print(f"  - Dry run: {order_request['dry_run']}")


if __name__ == "__main__":
    print("PyFidelity Examples")
    print("===================")
    
    choice = input("Choose example (1=async, 2=sync, 3=advanced, 4=all): ").strip()
    
    if choice == "1":
        asyncio.run(async_example())
    elif choice == "2":
        sync_example()
    elif choice == "3":
        advanced_example()
    elif choice == "4":
        asyncio.run(async_example())
        sync_example()
        advanced_example()
    else:
        print("Invalid choice. Running all examples...")
        asyncio.run(async_example())
        sync_example()
        advanced_example()
    
    print("\n✓ Examples completed!")
