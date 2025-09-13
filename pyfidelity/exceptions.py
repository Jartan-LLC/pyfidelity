"""
Custom exception hierarchy for Fidelity API.

Provides structured error handling with specific exception types for different
categories of errors that can occur during API operations.
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


class FidelityAPIError(Exception):
    """
    Enhanced base exception that automatically captures context.
    
    IMPORTANT: Never manually set __cause__ - always use 'raise ... from' syntax
    to properly chain exceptions. Python handles __cause__ and __context__ automatically.
    """
    
    def __init__(
        self,
        message: str,
        *,  # Force keyword args for clarity
        operation: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None
    ):
        # Don't include wrapped exception in message - Python displays it automatically
        super().__init__(message)
        self.message = message
        self.operation = operation
        self.context = context or {}
        self.timestamp = datetime.now(timezone.utc)
        
    def add_context(self, key: str, value: Any) -> None:
        """Add context after exception creation."""
        self.context[key] = value
        
    @property
    def original_exception(self) -> Optional[Exception]:
        """Get the original wrapped exception if any.
        
        Returns __cause__ (explicit chaining via 'from') or __context__ (implicit chaining).
        """
        return self.__cause__ or self.__context__
        
    def get_exception_chain(self) -> List[Exception]:
        """Get all exceptions in the chain."""
        chain = []
        current = self
        while current is not None:
            chain.append(current)
            current = getattr(current, '__cause__', None) or getattr(current, '__context__', None)
        return chain
    
    def __str__(self) -> str:
        """Format exception with context."""
        return self.message


class AuthenticationError(FidelityAPIError):
    """All authentication failures."""
    
    @property
    def requires_2fa(self) -> bool:
        """Check if 2FA is needed."""
        return self.context.get("2fa_required", False)
    
    @property
    def twofa_type(self) -> Optional[str]:
        """Get 2FA type if required."""
        return self.context.get("2fa_type")
    
    def __str__(self) -> str:
        """Format authentication errors with helpful context."""
        msg = self.message
        if self.context.get("rate_limited"):
            msg += " (Rate limited - please wait before retrying)"
        if self.context.get("invalid_credentials"):
            msg += " (Invalid username or password)"
        return msg


class TwoFactorRequired(AuthenticationError):
    """Base for all 2FA exceptions."""
    
    def __init__(
        self,
        message: str,
        *,
        operation: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None
    ):
        super().__init__(message, operation=operation, context=context)
        # Ensure 2FA flag is set
        self.context["2fa_required"] = True
    
    @property
    def requires_2fa(self) -> bool:
        """Always returns True for 2FA exceptions."""
        return True


class SMSCodeRequired(TwoFactorRequired):
    """SMS 2FA required."""
    
    def __init__(
        self,
        message: str = "SMS verification code required",
        *,
        operation: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None
    ):
        super().__init__(message, operation=operation, context=context)
        self.context["2fa_type"] = "sms"


class TOTPCodeRequired(TwoFactorRequired):
    """TOTP 2FA required."""
    
    def __init__(
        self,
        message: str = "TOTP verification code required",
        *,
        operation: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None
    ):
        super().__init__(message, operation=operation, context=context)
        self.context["2fa_type"] = "totp"


class AppNotificationRequired(TwoFactorRequired):
    """App notification 2FA required."""
    
    def __init__(
        self,
        message: str = "App notification approval required",
        *,
        operation: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None
    ):
        super().__init__(message, operation=operation, context=context)
        self.context["2fa_type"] = "app_notification"


class TradingError(FidelityAPIError):
    """All trading failures."""
    
    def __str__(self) -> str:
        """Format trading errors with helpful context."""
        msg = self.message
        if self.context.get("symbol"):
            msg += f" (Symbol: {self.context['symbol']})"
        if self.context.get("insufficient_funds"):
            msg += " (Insufficient funds)"
        if self.context.get("position_not_owned"):
            msg += " (Position not owned)"
        if self.context.get("conflicting_order"):
            msg += " (Conflicting order exists)"
        if self.context.get("account_restricted"):
            msg += " (Account restricted)"
        return msg


class AccountError(FidelityAPIError):
    """All account operations failures."""
    
    def __str__(self) -> str:
        """Format account errors with helpful context."""
        msg = self.message
        if self.context.get("account_number"):
            # Only show last 4 digits for security
            account = self.context["account_number"]
            if len(account) > 4:
                msg += f" (Account: ***{account[-4:]})"
            else:
                msg += f" (Account: {account})"
        if self.context.get("not_found"):
            msg += " (Account not found)"
        if self.context.get("access_denied"):
            msg += " (Access denied)"
        return msg




class BrowserError(FidelityAPIError):
    """All browser automation failures."""
    
    def __str__(self) -> str:
        """Format browser errors with helpful context."""
        msg = self.message
        if self.context.get("url"):
            msg += f" (URL: {self.context['url']})"
        if self.context.get("selector"):
            msg += f" (Selector: {self.context['selector']})"
        if self.context.get("playwright_error"):
            msg += f" (Playwright: {self.context['playwright_error']})"
        return msg


class NetworkError(FidelityAPIError):
    """All network/connection failures."""
    
    def __str__(self) -> str:
        """Format network errors with helpful context."""
        msg = self.message
        if self.context.get("status_code"):
            msg += f" (Status: {self.context['status_code']})"
        if self.context.get("url"):
            msg += f" (URL: {self.context['url']})"
        return msg


class ValidationError(FidelityAPIError):
    """All input validation failures."""
    
    def __str__(self) -> str:
        """Format validation errors with helpful context."""
        msg = self.message
        if self.context.get("field"):
            msg += f" (Field: {self.context['field']})"
        if self.context.get("value"):
            msg += f" (Value: {self.context['value']})"
        if self.context.get("requirement"):
            msg += f" (Requirement: {self.context['requirement']})"
        return msg


class ConfigurationError(FidelityAPIError):
    """Raised when configuration is invalid or missing."""
    pass
