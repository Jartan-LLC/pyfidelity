"""Authentication module for Fidelity API.

Handles login, 2FA, session management, and authentication state.
"""

import contextlib
from collections.abc import AsyncGenerator
from typing import Any

from pyfidelity._core import _page_fetch, login_page
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._core.login_page import LoginPage
from pyfidelity._core.session import SessionData
from pyfidelity._pages import login, session
from pyfidelity._redaction import url_without_query
from pyfidelity._utils.exception_handlers import auth_operation
from pyfidelity._utils.logging import get_logger
from pyfidelity._utils.validators import validate_non_empty_string
from pyfidelity.exceptions import (
    AppNotificationFailedError,
    AppNotificationRequiredError,
    AuthenticationError,
    BrowserError,
    BrowserTimeoutError,
    InvalidCredentialsError,
    LoginPageChangedError,
    RateLimitedError,
    SessionExpiredError,
    SessionStateError,
    SMSCodeRequiredError,
    TOTPCodeRequiredError,
    TwoFactorCodeRejectedError,
    TwoFactorRequiredError,
)

logger = get_logger(__name__)

# The pages login() leaves for the caller to answer; each may show a remember-device box.
_TWO_FACTOR_PAGES = (
    LoginPage.PUSH_WAITING,
    LoginPage.PUSH_OVER,
    LoginPage.SMS_OFFERED,
    *login_page.CODE_ENTRY_PAGES,
)

# The pages whose "Try another way" link can lead to a code by SMS.
_OTHER_WAY_PAGES = (
    LoginPage.PUSH_OFFERED,
    LoginPage.PUSH_WAITING,
    LoginPage.PUSH_OVER,
    LoginPage.TOTP_CODE_ENTRY,
)

# The errors after which the caller can call confirm_2fa(), request_sms_code() or
# submit_2fa() again on the same page.
_ANSWERABLE_ERRORS = (TwoFactorRequiredError, BrowserError)


class AsyncAuthModule:
    """Async authentication module for Fidelity login and session management.

    Handles complete authentication flow including login, 2FA verification,
    session validation, and session persistence. Manages authentication state
    and provides session restoration capabilities.

    Args:
        browser_manager: AsyncBrowserManager instance for browser operations.

    Attributes:
        browser: Browser manager for page interactions

    Example:
        ::

            auth = AsyncAuthModule(browser_manager)
            username, password = await auth.check_credentials("username", "password")
            await auth.login(username, password)
            if auth.is_authenticated:
                session_data = await auth.get_current_session_data()
    """

    def __init__(self, browser_manager: AsyncBrowserManager):
        """Initialize the authentication module.

        Args:
            browser_manager: AsyncBrowserManager instance for browser operations.
        """
        self.browser = browser_manager
        self._username = ""
        self._logged_in = False

    @property
    def is_authenticated(self) -> bool:
        """Whether Fidelity accepted the session when it was last checked.

        Not whether it would now: a session can end without this module knowing.
        """
        return self._logged_in

    @property
    def username(self) -> str | None:
        """Get the authenticated username.

        Returns:
            Username if authenticated, None otherwise.
        """
        return self._username if self._logged_in else None

    def clear_authentication(self) -> None:
        """Forget the login, without telling Fidelity or touching the browser."""
        self._username = ""
        self._logged_in = False

    async def _end_browser(self) -> None:
        """Forget the login and close the browser, if one is open.

        An error in closing it isn't raised: it must not stop the login or restore that
        replaces the browser, nor hide the error that ended one. The browser manager has
        logged it, and can be started again.
        """
        self.clear_authentication()
        if self.browser.is_open:
            with contextlib.suppress(Exception):
                await self.browser.close()

    @contextlib.asynccontextmanager
    async def _browser_kept_for(self, *errors: type[Exception]) -> AsyncGenerator[None]:
        """End the browser if the block raises an error that is none of `errors`.

        A cancellation keeps it too: the next call can go on from the page.
        """
        try:
            yield
        except errors:
            raise
        except Exception:
            await self._end_browser()
            raise

    async def read_open_device(self) -> tuple[dict[str, Any], dict[str, Any] | None] | None:
        """Read the device the open browser presents to Fidelity.

        Returns:
            Playwright's storage state, session cookies included, and the Camoufox
            fingerprint. None if no browser is open or it can't be read, as after a crash.
        """
        if not self.browser.is_open:
            return None
        try:
            return await self.browser.get_state(), self.browser.fingerprint
        except BrowserError:
            return None

    # Named as the login it is the first step of, in the log record and the error.
    @auth_operation("login")
    async def check_credentials(self, username: str, password: str) -> tuple[str, str]:
        """Check a login's credentials, without touching the browser or the login state.

        Args:
            username: Fidelity username.
            password: Fidelity password.

        Returns:
            The username and password to pass to login().

        Raises:
            ValidationError: If the username or password is empty.
        """
        username = validate_non_empty_string(username, "Username")
        password = validate_non_empty_string(password, "Password")
        return username, password

    @auth_operation("login")
    async def login(
        self,
        username: str,
        password: str,
        save_device: bool = True,
        browser_state: dict[str, Any] | None = None,
        fingerprint: dict[str, Any] | None = None,
    ) -> None:
        """Log in to Fidelity.

        Replaces an open browser and forgets its login. Offered an app notification,
        sends it; offered a code by SMS, doesn't ask for one. A 2FA request (TwoFactorRequiredError and its subclasses) leaves the
        browser open on its page; any other failure closes it.

        A page pyfidelity doesn't know is reported only after it has lasted
        page_load_timeout_ms, as it may still be loading until then.

        Args:
            username: Fidelity username, from check_credentials().
            password: Fidelity password, from check_credentials().
            save_device: Whether to save device for future logins to reduce 2FA prompts.
            browser_state: Optional Playwright storage state to start the browser
                with, so Fidelity recognizes a device it has seen before.
            fingerprint: Optional Camoufox fingerprint of that device; a new one
                is generated when None.

        Raises:
            InvalidCredentialsError: If the username or password is wrong.
            RateLimitedError: If Fidelity is refusing logins.
            AppNotificationRequiredError: If the notification was sent and waits for approval.
            AppNotificationFailedError: If the notification can't be approved any more.
            SMSCodeRequiredError: If a code by SMS is the way in; request_sms_code() is next.
            TOTPCodeRequiredError: If Fidelity wants an authenticator app's code.
            LoginPageChangedError: If Fidelity shows a page pyfidelity doesn't know.
            SessionExpiredError: If the login does not give a valid session.
            AuthenticationError: If the login fails in another way.
            BrowserTimeoutError: If a page or an element takes too long, or the page still
                offers to send the notification after the click.
            BrowserError: If browser operations fail in another way.
        """
        await self._end_browser()
        async with self._browser_kept_for(TwoFactorRequiredError):
            # Start browser
            await self.browser.start(browser_state=browser_state, fingerprint=fingerprint)

            # Start with base Fidelity page
            await self.browser.goto(session.BASE_URL)
            await self.browser.wait_for_loading()

            # Navigate to login page
            await self.browser.goto(login.LOGIN_URL, wait_until="domcontentloaded")

            # Type the credentials key by key, as a person would
            await self.browser.type_text(login.USERNAME_INPUT, username)
            await self.browser.type_text(login.PASSWORD_INPUT, password)
            await self.browser.click(login.LOGIN_BUTTON)

            # Wait for page to load
            await self.browser.wait_for_loading(state="domcontentloaded")

            # Kept through a 2FA request, for the call that completes the login.
            self._username = username
            page = await self._page_after_credentials(save_device)
            if save_device and page in _TWO_FACTOR_PAGES:
                await self._save_device()
            self._require_signed_in(page, operation="login")

            # Check that the login gave a valid session
            await self._check_session()

    async def _page_after_credentials(self, save_device: bool) -> LoginPage:
        """Wait for the page the credentials lead to.

        Offered a notification, sends it, once, and waits for the page that follows.

        Raises:
            BrowserTimeoutError: If the page still offers the notification after the click.
            BrowserError: If browser operations fail in another way.
        """
        page = (await login_page.wait(self.browser)).page
        if page is not LoginPage.PUSH_OFFERED:
            return page
        if save_device:
            await self._save_device()
        await self.browser.click(login.SEND_NOTIFICATION_BUTTON)
        page = (await login_page.wait(self.browser, login_page.still_on(page))).page
        if page is LoginPage.PUSH_OFFERED:
            raise BrowserTimeoutError(
                "Fidelity's page still offers to send the app notification after the click."
                " The notification may have been sent.",
                operation="login",
                context={"url": self.browser.url},
            )
        return page

    def _require_signed_in(self, page: LoginPage, *, operation: str) -> None:
        """Raise the error of a page that isn't the signed-in one.

        Args:
            page: The page the browser shows.
            operation: The operation that found it, for the error.

        Raises:
            InvalidCredentialsError: If the username or password is wrong.
            RateLimitedError: If Fidelity is refusing logins.
            AppNotificationRequiredError: If the page waits for the notification's approval.
            AppNotificationFailedError: If the notification can't be approved any more.
            SMSCodeRequiredError: If a code by SMS is the way in.
            TOTPCodeRequiredError: If the page wants an authenticator app's code.
            LoginPageChangedError: If the page isn't one pyfidelity knows.
        """
        match page:
            case LoginPage.SIGNED_IN:
                return
            case LoginPage.WRONG_CREDENTIALS:
                raise InvalidCredentialsError("Invalid username or password", operation=operation)
            case LoginPage.RATE_LIMITED:
                raise RateLimitedError(
                    "Login rate limit exceeded. Please try again later.", operation=operation
                )
            case LoginPage.PUSH_WAITING:
                raise AppNotificationRequiredError(
                    "The app notification waits for approval. Approve it on your device and"
                    " call confirm_2fa(), or call request_sms_code() for a code by SMS"
                    " instead.",
                    operation=operation,
                )
            case LoginPage.PUSH_OFFERED | LoginPage.PUSH_OVER:
                raise AppNotificationFailedError(
                    "The app notification ended without an approval. Call request_sms_code()"
                    " for a code by SMS, or log in again for another notification.",
                    operation=operation,
                )
            case LoginPage.SMS_OFFERED | LoginPage.SMS_CODE_ENTRY:
                raise SMSCodeRequiredError(
                    "Fidelity wants a code sent by SMS. Call request_sms_code(), then"
                    " submit_2fa() with the code.",
                    operation=operation,
                )
            case LoginPage.TOTP_CODE_ENTRY:
                raise TOTPCodeRequiredError(
                    "Fidelity wants an authenticator app's code. Call submit_2fa() with it.",
                    operation=operation,
                )
            case LoginPage.UNRECOGNISED:
                url = url_without_query(self.browser.url)
                raise LoginPageChangedError(
                    f"Fidelity showed a page pyfidelity doesn't know: {url}. Log in with a"
                    " normal browser to see what it wants.",
                    operation=operation,
                    context={"url": url},
                )

    @auth_operation("confirm_2fa")
    async def confirm_2fa(self, *, timeout_ms: int) -> None:
        """Wait for the app notification's approval and finish the login.

        Clicks nothing. Returns at once if already logged in. The browser stays open after
        a 2FA request or a BrowserError; any other failure closes it.

        Args:
            timeout_ms: How long to wait while the page shows the notification as pending;
                zero or less looks once.

        Raises:
            AppNotificationRequiredError: If the notification is still pending.
            AppNotificationFailedError: If the notification can't be approved any more.
            SMSCodeRequiredError: If a code by SMS is the way in.
            TOTPCodeRequiredError: If the page wants an authenticator app's code.
            InvalidCredentialsError: If the page says the username or password is wrong.
            RateLimitedError: If Fidelity is refusing logins.
            LoginPageChangedError: If Fidelity shows a page pyfidelity doesn't know.
            SessionExpiredError: If the login does not give a valid session.
            AuthenticationError: If the confirmation fails in another way.
            BrowserTimeoutError: If a page takes too long.
            BrowserError: If browser operations fail in another way.
        """
        if self._logged_in:
            return
        async with self._browser_kept_for(*_ANSWERABLE_ERRORS):
            pending = login_page.still_on(LoginPage.PUSH_WAITING)
            reading = await login_page.wait(self.browser, pending, timeout_ms=timeout_ms)
            self._require_signed_in(reading.page, operation="confirm_2fa")
            await self._check_session()

    @auth_operation("request_sms_code")
    async def request_sms_code(self) -> bool:
        """Ask Fidelity to text a code, from any 2FA page that leads to one.

        The only method that asks for a text. It never asks for a second one while the
        page takes a code. The browser stays open after a 2FA request or a BrowserError;
        any other failure closes it.

        Returns:
            True if the page takes the code. False if the login has gone through, or did
            before: no text was sent, and confirm_2fa() finishes the login.

        Raises:
            AppNotificationRequiredError: If the page offers no other way than the pending
                notification.
            AppNotificationFailedError: If Fidelity went back to a notification after the
                text was asked for.
            TOTPCodeRequiredError: If the page offers no other way than an authenticator
                app's code.
            InvalidCredentialsError: If the page says the username or password is wrong.
            RateLimitedError: If Fidelity is refusing logins.
            LoginPageChangedError: If Fidelity shows a page pyfidelity doesn't know.
            AuthenticationError: If Fidelity offers no text message, or the request fails
                in another way.
            BrowserTimeoutError: If a page or an element takes too long, or the page still
                offers the text after the click.
            BrowserError: If browser operations fail in another way.
        """
        if self._logged_in:
            return False
        async with self._browser_kept_for(*_ANSWERABLE_ERRORS):
            page = (await login_page.wait(self.browser)).page
            if page in _OTHER_WAY_PAGES:
                page = await self._page_after_other_way(page)
            if page is LoginPage.SMS_OFFERED:
                page = await self._page_after_text_request()
            if page is LoginPage.SMS_CODE_ENTRY:
                return True
            self._require_signed_in(page, operation="request_sms_code")
            return False

    async def _page_after_other_way(self, page: LoginPage) -> LoginPage:
        """Click "Try another way" on `page` and wait for the page it leads to.

        Without that link the page is read again, as an approval may just have taken it away.

        Raises:
            AuthenticationError: If that page can't be answered and offers no text message.
            BrowserError: If browser operations fail.
        """
        if await self.browser.is_visible(login.TRY_ANOTHER_WAY_LINK):
            await self.browser.click(login.TRY_ANOTHER_WAY_LINK)
            await self.browser.wait_for_loading()
            page = (await login_page.wait(self.browser, login_page.still_on(page))).page
        else:
            page = (await login_page.wait(self.browser)).page
        if page in (LoginPage.PUSH_OFFERED, LoginPage.PUSH_OVER, LoginPage.UNRECOGNISED):
            raise AuthenticationError(
                "Fidelity offered no text message as another way to log in. The account may"
                " have no phone number for it.",
                operation="request_sms_code",
            )
        return page

    async def _page_after_text_request(self) -> LoginPage:
        """Click "Text me the code" and wait for the page that follows.

        Raises:
            BrowserTimeoutError: If the page still offers the text after the click.
            BrowserError: If browser operations fail in another way.
        """
        await self.browser.click(login.TEXT_ME_BUTTON)
        offered = login_page.still_on(LoginPage.SMS_OFFERED)
        page = (await login_page.wait(self.browser, offered)).page
        if page is LoginPage.SMS_OFFERED:
            raise BrowserTimeoutError(
                "Fidelity's page still offers to text a code after the click. A text may have"
                " been sent; call request_sms_code() again to ask for one.",
                operation="request_sms_code",
                context={"url": self.browser.url},
            )
        return page

    @auth_operation("submit_2fa")
    async def submit_2fa(self, code: str, save_device: bool = True) -> None:
        """Enter a 2FA code, wait for Fidelity's answer and finish the login.

        Types nothing if the login has gone through, and returns at once if already logged
        in. The browser stays open after a 2FA request or a BrowserError; any other failure
        closes it.

        Args:
            code: The code from the SMS or the authenticator app.
            save_device: Whether to save device for future logins.

        Raises:
            ValidationError: If the code is empty; nothing changes.
            TwoFactorCodeRejectedError: If Fidelity rejected the code; the page takes
                another one.
            AppNotificationRequiredError: If the page waits for a notification's approval.
            AppNotificationFailedError: If the page is that of a notification that ended.
            SMSCodeRequiredError: If a text must be asked for first.
            TOTPCodeRequiredError: If the page wants an authenticator app's code instead.
            InvalidCredentialsError: If the page says the username or password is wrong.
            RateLimitedError: If Fidelity is refusing logins.
            LoginPageChangedError: If Fidelity shows a page pyfidelity doesn't know.
            SessionExpiredError: If the login does not give a valid session.
            AuthenticationError: If the submission fails in another way.
            BrowserTimeoutError: If a page or an element takes too long, or the page doesn't
                answer the code, which may have been accepted.
            BrowserError: If browser operations fail in another way.
        """
        code = validate_non_empty_string(code, "2FA code")
        if self._logged_in:
            return
        async with self._browser_kept_for(*_ANSWERABLE_ERRORS):
            page = (await login_page.wait(self.browser)).page
            if page in login_page.CODE_ENTRY_PAGES:
                if save_device:
                    await self._save_device()
                page = await self._page_after_code(page, code)
            self._require_signed_in(page, operation="submit_2fa")
            await self._check_session()

    async def _page_after_code(self, entry: LoginPage, code: str) -> LoginPage:
        """Send a code from the code entry page `entry` and wait for the page that answers it.

        Raises:
            TwoFactorCodeRejectedError: If the page marks the code as rejected.
            BrowserTimeoutError: If the page doesn't answer.
            BrowserError: If browser operations fail in another way.
        """
        await self.browser.type_text(login.CODE_INPUT, code)

        # Read after the typing, which may have cleared the last code's mark.
        marked = (await login_page.look(self.browser)).code_rejected
        if await self.browser.is_visible(login.CONTINUE_BUTTON):
            await self.browser.click(login.CONTINUE_BUTTON)
        else:
            await self.browser.click(login.SUBMIT_BUTTON)
        await self.browser.wait_for_loading()

        no_answer = login_page.unanswered_code(entry, marked=marked)
        reading = await login_page.wait(self.browser, no_answer)
        if reading.code_rejected:
            raise TwoFactorCodeRejectedError(
                "Fidelity rejected the 2FA code. Call submit_2fa() with another one.",
                operation="submit_2fa",
            )
        if reading.page is entry:
            raise BrowserTimeoutError(
                "Fidelity's page didn't answer the 2FA code. It may have been accepted: call"
                " confirm_2fa() to finish the login, or submit_2fa() to try again.",
                operation="submit_2fa",
                context={"url": self.browser.url},
            )
        return reading.page

    async def _save_device(self) -> None:
        """Tick the 2FA page's remember-this-device checkbox, if it is shown.

        A remembered device skips 2FA on later logins and is one Fidelity
        trusts. Safe to call more than once: login() and submit_2fa() can both call it
        on one page, and clicking an already-ticked box
        would untick it.
        """
        selector = login.SAVE_DEVICE_CHECKBOX
        if not await self.browser.is_visible(selector):
            logger.debug("_save_device: no remember-device checkbox on this page")
            return
        if await self.browser.is_checked(selector):
            return

        await self.browser.click(selector)
        if not await self.browser.is_checked(selector):
            logger.warning(
                "_save_device: remember-device checkbox did not stay checked; "
                "this login will not be remembered"
            )

    @auth_operation("get_session_data")
    async def get_current_session_data(self) -> SessionData:
        """Capture the current session, so that it can be saved and restored.

        Returns:
            The username, and the running browser's cookies, storage and fingerprint.

        Raises:
            SessionStateError: If not authenticated.
            AuthenticationError: If reading the session fails in another way.
            BrowserError: If reading the browser's state fails.
        """
        if not self.is_authenticated:
            raise SessionStateError(
                "Cannot create session data: not authenticated", operation="get_session_data"
            )

        return SessionData(
            username=self._username,
            browser_state=await self.browser.get_state(),
            fingerprint=self.browser.fingerprint,
        )

    @auth_operation("validate_session")
    async def validate_session(self) -> bool:
        """Ask Fidelity whether the current session is still logged in.

        Returns:
            True if it is. False if there is no session to use: Fidelity ended
            it, or no browser is open. The authentication state is then cleared;
            an open browser stays open.

        Raises:
            AuthenticationError: If validation fails.
            BrowserError: If loading the page or reading its cookies fails.
        """
        if self.browser.context is None:
            self.clear_authentication()
            return False
        try:
            await self._check_session()
        except SessionExpiredError:
            return False
        return True

    async def _check_session(self) -> None:
        """Check the session by loading a protected page.

        Navigates to the portfolio summary, checks it did not redirect to
        login, and checks that the FC session cookie has a value. On success,
        marks the session authenticated.

        Not decorated: an ended session is an answer to some callers, and the
        decorator would log it as an error before they could say so.

        Raises:
            SessionExpiredError: If the page redirects to login, or the FC
                cookie is missing or empty. Either also clears the
                authentication state.
            BrowserError: If loading the page or reading its cookies fails.
        """
        try:
            # Navigate to the summary page FIRST to prompt any cookie refreshes
            await self.browser.goto(session.SUMMARY_URL, wait_until="domcontentloaded")

            _page_fetch.check_signed_in(self.browser.url, operation="validate_session")

            # Get all cookies
            cookies = await self.browser.get_cookies()

            # Look for the FC session cookie (replaced connect.sid which is no longer present)
            fc_cookie = next((c for c in cookies if c.get("name") == "FC"), None)

            if not fc_cookie or not fc_cookie.get("value"):
                raise SessionExpiredError(
                    "Session is not valid: missing or invalid FC cookie",
                    operation="validate_session",
                    context={"reason": "invalid_cookie"},
                )

            self._logged_in = True
        except SessionExpiredError:
            self.clear_authentication()
            raise

    @auth_operation("restore_session")
    async def restore_from_session(self, session_data: SessionData) -> bool:
        """Start a browser with a saved session and ask Fidelity whether it still holds.

        An open browser is closed and its login forgotten first, so a restore that
        fails leaves neither.

        Args:
            session_data: The saved session.

        Returns:
            True if the session is restored and logged in. False if Fidelity no
            longer accepts it; the browser is then closed and the login forgotten.

        Raises:
            AuthenticationError: If the restore fails in another way.
            BrowserError: If browser startup with restored state fails.
        """
        await self._end_browser()
        try:
            # Start browser with restored state, as the same device
            await self.browser.start(
                browser_state=session_data.browser_state,
                fingerprint=session_data.fingerprint,
            )

            await self._check_session()
            self._username = session_data.username
        except SessionExpiredError:
            await self._end_browser()
            return False
        except Exception:
            await self._end_browser()
            raise
        return True
