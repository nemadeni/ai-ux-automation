"""
Login page object for iDRAC web UI.

Handles authentication against the iDRAC login page, including
credential entry, error detection, and logout.  Supports both
iDRAC 8 and iDRAC 9 login page layouts.
"""

import time
from typing import Optional

from playwright.sync_api import Locator, Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from idrac_automation.config import AppConfig
from idrac_automation.utils.logger import get_logger

from .base_page import BasePage

logger = get_logger(__name__)


class LoginPage(BasePage):
    """Page object for the iDRAC login screen.

    Encapsulates all interactions with the login page including
    credential entry, login submission, error detection, and logout.

    Parameters
    ----------
    browser_driver:
        A Playwright ``Page`` instance.
    config:
        Application configuration.  Falls back to the global singleton
        when *None*.
    """

    # iDRAC 9 serves the login UI at /restgui/start.html; older iDRAC 8
    # builds use /login.html.  We default to the iDRAC 9 path since it
    # redirects appropriately on most firmware versions.
    url_path: str = "/restgui/start.html"

    # Alternative login path for iDRAC 8.
    _IDRAC8_LOGIN_PATH: str = "/login.html"

    # Additional URL fragments that indicate the login page (SPA routing).
    _LOGIN_URL_FRAGMENTS = (
        "/restgui/start.html", "/restgui/#/login", "/login.html",
        "/restgui/index.html",
    )

    # ------------------------------------------------------------------
    # Element selectors
    # ------------------------------------------------------------------
    # iDRAC 9 selectors.
    USERNAME_INPUT: str = "#user"
    PASSWORD_INPUT: str = "#password"
    LOGIN_BUTTON: str = "#btnLogin"
    ERROR_MESSAGE: str = "#loginfailed"

    # iDRAC 8 fallback selectors.
    _IDRAC8_USERNAME_INPUT: str = "input[name='user']"
    _IDRAC8_PASSWORD_INPUT: str = "input[name='password']"
    _IDRAC8_LOGIN_BUTTON: str = ".login-btn"
    _IDRAC8_ERROR_MESSAGE: str = "#loginStatus"

    # iDRAC 9 Clarity UI selectors (newer firmware).
    _CLARITY_USERNAME_INPUT: str = "input[name='username']"
    _CLARITY_PASSWORD_INPUT: str = "input[name='password']"
    _CLARITY_LOGIN_BUTTON: str = "button.btn-login"

    # Post-login indicators (elements visible only after authentication).
    _DASHBOARD_INDICATORS = (
        "#dashboard",
        "#main_content",
        ".system-overview",
        "#sys_health",
        "#pageTitle",
        "app-dashboard",           # Clarity UI iDRAC 9
        ".main-content-container", # Clarity UI iDRAC 9
    )

    # Logout link / button selectors (iDRAC 8/9).
    _LOGOUT_SELECTORS = (
        "#logout",
        "a[href*='logout']",
        "#btn_logout",
        ".logout-btn",
    )

    def __init__(
        self,
        browser_driver: Page,
        config: Optional[AppConfig] = None,
    ) -> None:
        super().__init__(browser_driver, config)

    def is_current_page(self) -> bool:
        """Check whether the browser is currently on the login page.

        Checks multiple URL patterns since iDRAC 9 uses SPA routing
        (e.g. ``/restgui/#/login``) which differs from the static
        ``/restgui/start.html`` entry point.
        """
        current_url = self.driver.url
        return any(frag in current_url for frag in self._LOGIN_URL_FRAGMENTS)

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    def login(self, username: str, password: str) -> bool:
        """Log in to iDRAC with the given credentials.

        The method navigates to the login page (if not already there),
        enters the username and password, submits the form, and waits
        for the dashboard to appear.

        Parameters
        ----------
        username:
            iDRAC username (e.g. ``"root"``).
        password:
            iDRAC password (e.g. ``"calvin"``).

        Returns
        -------
        bool
            *True* if login succeeded and the dashboard loaded,
            *False* otherwise.
        """
        logger.info("Attempting login as '%s'.", username)

        if not self.is_current_page():
            self.navigate()

        # Locate credential fields -- try multiple selector sets in order:
        # Clarity UI (newer iDRAC 9), classic iDRAC 9, iDRAC 8.
        user_input = self._find_login_element(
            self._CLARITY_USERNAME_INPUT,
            self.USERNAME_INPUT,
            self._IDRAC8_USERNAME_INPUT,
        )
        pass_input = self._find_login_element(
            self._CLARITY_PASSWORD_INPUT,
            self.PASSWORD_INPUT,
            self._IDRAC8_PASSWORD_INPUT,
        )
        login_btn = self._find_login_element(
            self._CLARITY_LOGIN_BUTTON,
            self.LOGIN_BUTTON,
            self._IDRAC8_LOGIN_BUTTON,
        )

        if not (user_input and pass_input and login_btn):
            logger.error("Could not locate login form elements.")
            return False

        # Clear any pre-filled values and enter credentials.
        user_input.fill(username)
        pass_input.fill(password)

        logger.debug("Credentials entered; clicking login button.")
        login_btn.click()

        # Wait for either a successful redirect or an error message.
        return self._wait_for_login_result()

    def is_logged_in(self) -> bool:
        """Check whether the user is currently authenticated.

        Looks for post-login dashboard elements to determine
        authentication state.

        Returns
        -------
        bool
            *True* if a dashboard element is visible, indicating an
            active session.
        """
        self.switch_to_main_frame()

        for selector in self._DASHBOARD_INDICATORS:
            try:
                locator = self.driver.locator(selector)
                if locator.is_visible():
                    return True
            except Exception:
                continue
        return False

    def get_error_message(self) -> str:
        """Return the login error message displayed on the page.

        Returns
        -------
        str
            The error text, or an empty string if no error is visible.
        """
        # Try iDRAC 9 error element first, then iDRAC 8.
        for selector in (self.ERROR_MESSAGE, self._IDRAC8_ERROR_MESSAGE):
            try:
                locator = self.driver.locator(selector)
                if locator.is_visible():
                    text = (locator.text_content() or "").strip()
                    if text:
                        return text
            except Exception:
                continue
        return ""

    def logout(self) -> None:
        """Log out of the current iDRAC session.

        Clicks the first visible logout link or button.
        """
        logger.info("Logging out of iDRAC.")

        for selector in self._LOGOUT_SELECTORS:
            try:
                locator = self.driver.locator(selector)
                if locator.is_visible():
                    locator.click()
                    logger.info("Logout successful (selector: '%s').", selector)
                    time.sleep(2)
                    return
            except Exception:
                continue

        # Fallback: navigate directly to a logout URL if the button was
        # not found (works on most iDRAC firmware versions).
        logger.warning("Logout button not found; navigating to logout URL.")
        self.driver.goto(f"{self._base_url}/data/logout")
        time.sleep(2)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _find_login_element(self, *selectors: str) -> Optional[Locator]:
        """Locate an element trying multiple CSS selectors in order.

        Parameters
        ----------
        *selectors:
            CSS selectors to try in order.  The first match wins.

        Returns
        -------
        Locator or None
            The found locator, or *None* if no selector matched.
        """
        for i, selector in enumerate(selectors):
            try:
                timeout = 5000 if i == 0 else 3000
                locator = self.driver.locator(selector)
                locator.wait_for(timeout=timeout)
                if i > 0:
                    logger.debug("Used fallback selector '%s'.", selector)
                return locator
            except (PlaywrightTimeoutError, Exception):
                continue

        logger.debug("No selector matched from: %s", selectors)
        return None

    def _wait_for_login_result(self, timeout: int = 30) -> bool:
        """Wait for login to complete and determine the outcome.

        Parameters
        ----------
        timeout:
            Maximum seconds to wait for a result.

        Returns
        -------
        bool
            *True* if a dashboard element appeared (login success),
            *False* if an error message appeared or the timeout elapsed.
        """
        end_time = time.time() + timeout

        while time.time() < end_time:
            # Check if the URL changed away from the login page (fastest check).
            try:
                current_url = self.driver.url
                if not any(frag in current_url for frag in self._LOGIN_URL_FRAGMENTS):
                    logger.info("Login successful -- URL redirected to '%s'.", current_url)
                    return True
            except Exception:
                pass

            # Check for an error message.
            error = self.get_error_message()
            if error:
                logger.error("Login failed: %s", error)
                return False

            # Check for dashboard indicators.
            for selector in self._DASHBOARD_INDICATORS:
                try:
                    locator = self.driver.locator(selector)
                    if locator.is_visible():
                        logger.info("Login successful -- dashboard detected.")
                        return True
                except Exception:
                    continue

            time.sleep(1)

        logger.error("Login timed out after %d seconds.", timeout)
        return False
