"""
Base page object for iDRAC UI pages.

Implements the Page Object Model pattern where each iDRAC page
is represented by a class with methods for its specific interactions.
Handles common iDRAC UI patterns like frame switching, loading spinners,
session timeouts, and certificate warnings.

Uses the Playwright sync API instead of Selenium.
"""

import time
from pathlib import Path
from typing import Optional, Union

from playwright.sync_api import (
    FrameLocator,
    Locator,
    Page,
)
from playwright.sync_api import (
    TimeoutError as PlaywrightTimeoutError,
)

from idrac_automation.config import AppConfig, get_config
from idrac_automation.utils.helpers import ensure_dir, sanitize_filename, take_screenshot
from idrac_automation.utils.logger import get_logger

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Selector translation helper
# ---------------------------------------------------------------------------

def _to_selector(by: str, value: str) -> str:
    """Convert a Selenium-style (by, value) pair to a Playwright selector.

    Parameters
    ----------
    by:
        A Selenium ``By`` constant name or its string value
        (e.g. ``"id"``, ``"css selector"``, ``"xpath"``, ``"tag name"``).
    value:
        The locator value.

    Returns
    -------
    str
        A Playwright-compatible selector string.
    """
    by_lower = by.lower().replace("by.", "")
    if by_lower == "id":
        return f"#{value}"
    elif by_lower in ("xpath", "by.xpath"):
        return f"xpath={value}"
    elif by_lower in ("css selector", "css_selector", "css"):
        return value
    elif by_lower in ("tag name", "tag_name", "tag"):
        return value
    else:
        return value


class BasePage:
    """Base class for all iDRAC page objects.

    Provides common functionality shared across all iDRAC web UI pages
    including navigation, wait logic, frame handling, and screenshot capture.
    Subclasses must set :attr:`url_path` to the page-specific URL fragment.

    Parameters
    ----------
    browser_driver:
        An active Playwright ``Page`` instance, **or** a wrapper whose
        ``.driver`` attribute exposes the ``Page``.
    config:
        Application configuration.  When *None* the global singleton
        returned by :func:`~idrac_automation.config.get_config` is used.
    """

    # Subclasses must override this with the page-specific URL path.
    url_path: str = "/"

    # Common iDRAC loading-indicator selectors.
    # iDRAC 8 uses .loading and #loading_overlay; iDRAC 9 adds .spinner.
    _LOADING_SELECTORS = (
        ".loading",
        "#loading_overlay",
        ".spinner",
        "#main_loading",
        ".progress-bar-striped",
    )

    # iDRAC session-timeout dialog selectors (iDRAC 8/9).
    _SESSION_TIMEOUT_SELECTORS = (
        "#session_timeout_dialog",
        ".timeout-dialog",
        "#popup_timeout",
    )

    # Common frame/iframe identifiers used by iDRAC (iDRAC 8/9).
    _MAIN_FRAME_IDS = (
        "cim_main",
        "mainFrame",
        "frame_main",
    )

    def __init__(
        self,
        browser_driver,
        config: Optional[AppConfig] = None,
    ) -> None:
        # Accept either a raw Playwright Page or a BrowserDriver wrapper.
        if isinstance(browser_driver, Page):
            self.driver: Page = browser_driver
            self._browser_driver = None
        else:
            # Assume it's a wrapper with a `.driver` attribute that
            # returns the Playwright Page.
            self._browser_driver = browser_driver
            self.driver: Page = browser_driver.driver

        self.config = config or get_config()
        self._base_url = self.config.idrac.base_url
        self._default_timeout = self.config.browser.timeout

        # Playwright uses a stateless FrameLocator rather than switching
        # context.  We store the "current" frame context so element helpers
        # can query inside it.  ``None`` means top-level page.
        self._frame_locator: Optional[FrameLocator] = None

        # Register a default dialog handler so that unexpected alert /
        # confirm dialogs are automatically accepted (mirrors the old
        # Selenium ``switch_to.alert`` / ``accept()`` pattern).
        self.driver.on("dialog", lambda dialog: dialog.accept())

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def navigate(self) -> None:
        """Navigate the browser to this page's URL.

        Constructs the full URL from the configured iDRAC base URL and
        the page's :attr:`url_path`, then waits for the page to load.
        """
        full_url = f"{self._base_url}{self.url_path}"
        logger.info("Navigating to %s", full_url)
        self.driver.goto(full_url)
        self.handle_certificate_warning()
        self.wait_for_load()

    # ------------------------------------------------------------------
    # Wait / readiness
    # ------------------------------------------------------------------

    def wait_for_load(self, timeout: Optional[int] = None) -> None:
        """Wait for the page to be fully loaded.

        The method performs three checks in sequence:

        1. Waits for ``document.readyState`` to reach at least
           ``"domcontentloaded"``.
        2. Waits for all known iDRAC loading spinners / overlays to
           disappear.
        3. Resolves the main iDRAC iframe (if present) and stores a
           :class:`FrameLocator` for subsequent element queries.

        Parameters
        ----------
        timeout:
            Maximum seconds to wait.  Falls back to the configured
            browser timeout when *None*.
        """
        timeout = timeout or self._default_timeout
        timeout_ms = timeout * 1000

        # 1. Document ready state.
        try:
            self.driver.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
        except PlaywrightTimeoutError:
            logger.warning(
                "Timed out waiting for domcontentloaded on %s",
                self.url_path,
            )

        # 2. Wait for loading spinners to disappear.
        for selector in self._LOADING_SELECTORS:
            try:
                locator = self.driver.locator(selector)
                # Only wait if at least one matching element is visible now.
                if locator.first.is_visible(timeout=500):
                    locator.first.wait_for(state="hidden", timeout=timeout_ms)
                    logger.debug("Loading indicator '%s' disappeared.", selector)
            except PlaywrightTimeoutError:
                logger.warning(
                    "Timed out waiting for loading indicator '%s' to disappear.",
                    selector,
                )
            except Exception:
                # Element may not exist or become detached -- safe to ignore.
                pass

        # 3. Attempt to resolve the main content iframe.
        self.switch_to_main_frame()

    def is_current_page(self) -> bool:
        """Check whether the browser is currently on this page.

        Compares the page's :attr:`url_path` against the current browser
        URL.  The comparison is substring-based to accommodate query
        parameters and fragments added by iDRAC.

        Returns
        -------
        bool
            *True* if the current URL contains this page's path.
        """
        current_url = self.driver.url
        return self.url_path in current_url

    def get_page_title(self) -> str:
        """Return the ``<title>`` of the current page.

        Returns
        -------
        str
            The page title as reported by the browser.
        """
        return self.driver.title()

    # ------------------------------------------------------------------
    # Session / certificate handling
    # ------------------------------------------------------------------

    def handle_session_timeout(self) -> None:
        """Detect and dismiss an iDRAC session-timeout dialog.

        iDRAC displays a modal dialog when the session expires.  This
        method looks for the known timeout dialog selectors and clicks
        the confirmation / re-login button if one is visible.
        """
        for selector in self._SESSION_TIMEOUT_SELECTORS:
            try:
                dialog = self.driver.locator(selector)
                if dialog.first.is_visible(timeout=500):
                    logger.warning("Session timeout dialog detected ('%s').", selector)
                    # Attempt to click a dismiss/ok/login button inside the dialog.
                    for btn_text in ("OK", "Login", "Log In", "Continue"):
                        try:
                            btn = dialog.locator(
                                f"xpath=.//button[contains("
                                f"translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ',"
                                f" 'abcdefghijklmnopqrstuvwxyz'), '{btn_text.lower()}')]"
                            )
                            if btn.first.is_visible(timeout=500):
                                btn.first.click()
                                logger.info(
                                    "Dismissed session timeout dialog via '%s' button.",
                                    btn_text,
                                )
                                return
                        except Exception:
                            continue
                    # Fallback: click any visible button in the dialog.
                    buttons = dialog.locator("button").all()
                    for btn in buttons:
                        if btn.is_visible():
                            btn.click()
                            logger.info(
                                "Dismissed session timeout dialog via fallback button."
                            )
                            return
            except Exception as exc:
                logger.debug("Error while checking session timeout dialog: %s", exc)

    def handle_certificate_warning(self) -> None:
        """Handle browser certificate warning pages.

        With Playwright's ``ignore_https_errors=True`` (set at browser-
        context level), Chrome certificate interstitials are suppressed
        automatically.  This method is retained for backwards
        compatibility and as a safety net: if the interstitial *does*
        appear it will be clicked through.
        """
        # Chrome "Your connection is not private" interstitial.
        try:
            details_btn = self.driver.locator("#details-button")
            if details_btn.is_visible(timeout=1000):
                details_btn.click()
                time.sleep(0.5)
                proceed_link = self.driver.locator("#proceed-link")
                proceed_link.click()
                logger.info("Accepted browser certificate warning.")
                time.sleep(1)
        except PlaywrightTimeoutError:
            # No certificate warning present -- nothing to do.
            pass
        except Exception as exc:
            logger.debug("Certificate warning handling encountered an error: %s", exc)

    # ------------------------------------------------------------------
    # Frame management
    # ------------------------------------------------------------------

    def switch_to_main_frame(self) -> Optional[FrameLocator]:
        """Resolve the main iDRAC content frame and store a FrameLocator.

        Playwright uses stateless :class:`FrameLocator` objects instead
        of Selenium's ``switch_to.frame()``.  This method probes for
        known iDRAC iframe identifiers and stores the first match in
        ``self._frame_locator`` so that downstream helpers can query
        elements inside the frame.

        Returns
        -------
        FrameLocator or None
            The resolved :class:`FrameLocator`, or *None* when no
            iDRAC iframe is detected on the page.
        """
        # Reset to top-level.
        self._frame_locator = None

        for frame_id in self._MAIN_FRAME_IDS:
            try:
                fl = self.driver.frame_locator(f"#{frame_id}")
                # Probe: verify the frame actually exists by checking for
                # any element inside it (e.g. body).
                if fl.locator("body").count() > 0:
                    self._frame_locator = fl
                    logger.debug("Resolved FrameLocator for iframe '#%s'.", frame_id)
                    return fl
            except Exception:
                continue

        # Also try a single-iframe layout.
        try:
            iframes = self.driver.locator("iframe")
            if iframes.count() == 1:
                fl = self.driver.frame_locator("iframe")
                if fl.locator("body").count() > 0:
                    self._frame_locator = fl
                    logger.debug("Resolved FrameLocator for the sole <iframe> on the page.")
                    return fl
        except Exception:
            pass

        logger.debug("No iDRAC iframe detected; remaining at default content.")
        return None

    # ------------------------------------------------------------------
    # Context-aware locator
    # ------------------------------------------------------------------

    def _context(self) -> Union[Page, FrameLocator]:
        """Return the active locator context (frame or page).

        If :meth:`switch_to_main_frame` resolved an iframe, element
        queries are scoped inside it; otherwise they target the
        top-level page.
        """
        if self._frame_locator is not None:
            return self._frame_locator
        return self.driver

    # ------------------------------------------------------------------
    # Screenshots
    # ------------------------------------------------------------------

    def take_page_screenshot(self, name: str) -> str:
        """Capture a screenshot of the current page.

        The screenshot is saved to the configured recording output
        directory with a sanitized filename.

        Parameters
        ----------
        name:
            A descriptive name for the screenshot (used in the filename).

        Returns
        -------
        str
            Absolute path to the saved PNG file.
        """
        output_dir = ensure_dir(
            Path(self.config.recording.output_dir) / "screenshots"
        )
        safe_name = sanitize_filename(name)
        dest = output_dir / f"{safe_name}.png"
        saved = take_screenshot(self.driver, dest)
        logger.info("Page screenshot saved: %s", saved)
        return str(saved)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _find_element(
        self, by: str, value: str, timeout: Optional[int] = None
    ) -> Locator:
        """Locate an element, waiting up to *timeout* seconds.

        The element is resolved inside the active frame context (see
        :meth:`_context`).

        Parameters
        ----------
        by:
            Locator strategy (e.g. ``"id"``, ``"css selector"``,
            ``"xpath"``, ``"tag name"``).
        value:
            Locator value.
        timeout:
            Maximum seconds to wait.  Defaults to the configured browser
            timeout.

        Returns
        -------
        Locator
            A Playwright :class:`Locator` attached to the matching
            element.

        Raises
        ------
        PlaywrightTimeoutError
            If the element is not found within the timeout.
        """
        timeout = timeout or self._default_timeout
        timeout_ms = timeout * 1000
        selector = _to_selector(by, value)
        locator = self._context().locator(selector).first
        locator.wait_for(state="attached", timeout=timeout_ms)
        return locator

    def _find_clickable(
        self, by: str, value: str, timeout: Optional[int] = None
    ) -> Locator:
        """Locate a clickable element, waiting up to *timeout* seconds.

        Playwright's action methods (``click``, ``fill``, …) auto-wait
        for actionability, so this simply delegates to
        :meth:`_find_element`.

        Parameters
        ----------
        by:
            Locator strategy.
        value:
            Locator value.
        timeout:
            Maximum seconds to wait.

        Returns
        -------
        Locator
            A Playwright :class:`Locator` for the clickable element.
        """
        return self._find_element(by, value, timeout)

    def _find_elements(self, by: str, value: str) -> list[Locator]:
        """Find all matching elements without waiting.

        Parameters
        ----------
        by:
            Locator strategy.
        value:
            Locator value.

        Returns
        -------
        list[Locator]
            All matching element locators (possibly empty).
        """
        selector = _to_selector(by, value)
        return self._context().locator(selector).all()

    def _safe_get_text(self, by: str, value: str, default: str = "") -> str:
        """Get the text content of an element, returning *default* on failure.

        Parameters
        ----------
        by:
            Locator strategy.
        value:
            Locator value.
        default:
            Value to return when the element cannot be found.

        Returns
        -------
        str
            The element's text or *default*.
        """
        try:
            selector = _to_selector(by, value)
            locator = self._context().locator(selector).first
            text = locator.text_content(timeout=2000)
            return (text or "").strip()
        except Exception:
            return default
