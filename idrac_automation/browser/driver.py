"""Browser driver management for iDRAC Browser Automation.

Wraps Playwright with convenience methods tailored to automating
the Dell iDRAC web UI, including self-signed certificate handling, DOM
snapshot extraction, and an injectable action-recorder script.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from playwright.sync_api import (
    Browser,
    BrowserContext,
    Locator,
    Page,
    Playwright,
    sync_playwright,
)
from playwright.sync_api import (
    TimeoutError as PlaywrightTimeoutError,
)

from idrac_automation.config import AppConfig, get_config
from idrac_automation.utils.helpers import ensure_dir
from idrac_automation.utils.logger import get_logger

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Selenium By-strategy → Playwright selector helper
# ---------------------------------------------------------------------------

def _to_playwright_selector(by: str, value: str) -> str:
    """Convert a Selenium-style (by, value) pair to a Playwright selector string."""
    if by == "id":
        return f"#{value}"
    elif by == "xpath":
        return f"xpath={value}"
    elif by == "css selector":
        return value
    elif by == "tag name":
        return value
    elif by == "class name":
        return f".{value}"
    elif by == "name":
        return f"[name=\"{value}\"]"
    elif by == "link text":
        return f"a:has-text(\"{value}\")"
    elif by == "partial link text":
        return f"a:has-text(\"{value}\")"
    else:
        return value


# ---------------------------------------------------------------------------
# Recorder JavaScript
# ---------------------------------------------------------------------------

_RECORDER_JS = r"""
(function() {
    if (window.__idrac_recorder_installed) return;
    window.__idrac_recorder_installed = true;
    window.__idrac_recorded_actions = [];

    function _cssSelector(el) {
        if (!el || el === document) return '';
        if (el.id) return '#' + CSS.escape(el.id);
        var path = [];
        while (el && el.nodeType === Node.ELEMENT_NODE) {
            var selector = el.tagName.toLowerCase();
            if (el.id) {
                path.unshift('#' + CSS.escape(el.id));
                break;
            }
            var sibling = el, nth = 1;
            while (sibling = sibling.previousElementSibling) {
                if (sibling.tagName === el.tagName) nth++;
            }
            if (nth > 1) selector += ':nth-of-type(' + nth + ')';
            path.unshift(selector);
            el = el.parentElement;
        }
        return path.join(' > ');
    }

    function _xpathSelector(el) {
        if (!el) return '';
        if (el.id) return '//*[@id="' + el.id + '"]';
        if (el === document.body) return '/html/body';
        var parts = [];
        while (el && el.nodeType === Node.ELEMENT_NODE) {
            if (el.id) {
                parts.unshift('//*[@id="' + el.id + '"]');
                break;
            }
            var ix = 0;
            var siblings = el.parentNode ? el.parentNode.childNodes : [];
            for (var i = 0; i < siblings.length; i++) {
                if (siblings[i] === el) {
                    parts.unshift(el.tagName.toLowerCase() + '[' + (ix + 1) + ']');
                    break;
                }
                if (siblings[i].nodeType === 1 && siblings[i].tagName === el.tagName) {
                    ix++;
                }
            }
            el = el.parentElement;
        }
        return '/' + parts.join('/');
    }

    function _elementInfo(el) {
        if (!el || !el.tagName) return {};
        var text = (el.textContent || '').trim();
        if (text.length > 120) text = text.substring(0, 120) + '...';
        return {
            target_selector: _cssSelector(el),
            target_xpath: _xpathSelector(el),
            target_id: el.id || '',
            target_tag: el.tagName.toLowerCase(),
            target_text: text,
            target_classes: el.className || ''
        };
    }

    function _record(type, el, extra) {
        var entry = {
            type: type,
            timestamp: new Date().toISOString(),
            coordinates: null
        };
        Object.assign(entry, _elementInfo(el));
        if (extra) Object.assign(entry, extra);
        window.__idrac_recorded_actions.push(entry);
    }

    // --- Click ---
    document.addEventListener('click', function(e) {
        _record('click', e.target, {
            coordinates: {x: e.clientX, y: e.clientY},
            value: null
        });
    }, true);

    // --- Input / Change ---
    document.addEventListener('input', function(e) {
        _record('input', e.target, {
            value: e.target.value || ''
        });
    }, true);

    document.addEventListener('change', function(e) {
        var val = e.target.value || '';
        if (e.target.tagName === 'SELECT') {
            var opt = e.target.options[e.target.selectedIndex];
            val = opt ? opt.value : val;
        }
        _record('change', e.target, {value: val});
    }, true);

    // --- Select (dedicated) ---
    document.addEventListener('change', function(e) {
        if (e.target.tagName !== 'SELECT') return;
        var opt = e.target.options[e.target.selectedIndex];
        _record('select', e.target, {
            value: opt ? opt.value : '',
            selected_text: opt ? opt.textContent.trim() : ''
        });
    }, true);

    // --- Scroll ---
    var _scrollTimer = null;
    window.addEventListener('scroll', function() {
        clearTimeout(_scrollTimer);
        _scrollTimer = setTimeout(function() {
            _record('scroll', document.documentElement, {
                value: null,
                coordinates: {x: window.scrollX, y: window.scrollY}
            });
        }, 250);
    }, true);

    // --- Keyboard shortcuts ---
    document.addEventListener('keydown', function(e) {
        if (e.ctrlKey || e.altKey || e.metaKey || e.key === 'Enter' || e.key === 'Escape' || e.key === 'Tab') {
            var mods = [];
            if (e.ctrlKey) mods.push('Ctrl');
            if (e.altKey) mods.push('Alt');
            if (e.metaKey) mods.push('Meta');
            if (e.shiftKey) mods.push('Shift');
            _record('keyboard', e.target, {
                value: (mods.length ? mods.join('+') + '+' : '') + e.key,
                key: e.key,
                coordinates: null
            });
        }
    }, true);

    // --- Navigation ---
    var _lastUrl = location.href;
    var _navObserver = new MutationObserver(function() {
        if (location.href !== _lastUrl) {
            _record('navigation', document.body, {
                value: location.href,
                from_url: _lastUrl
            });
            _lastUrl = location.href;
        }
    });
    _navObserver.observe(document.body, {childList: true, subtree: true});

    window.addEventListener('popstate', function() {
        if (location.href !== _lastUrl) {
            _record('navigation', document.body, {
                value: location.href,
                from_url: _lastUrl
            });
            _lastUrl = location.href;
        }
    });
})();
"""


# ---------------------------------------------------------------------------
# DOM snapshot extraction JavaScript
# ---------------------------------------------------------------------------

_DOM_SNAPSHOT_JS = r"""
(function() {
    function snap(el, depth) {
        if (!el || depth > 8) return null;
        if (el.nodeType === Node.TEXT_NODE) {
            var t = (el.textContent || '').trim();
            return t ? {type: 'text', text: t} : null;
        }
        if (el.nodeType !== Node.ELEMENT_NODE) return null;
        var tag = el.tagName.toLowerCase();
        // Skip script/style/svg internals for brevity.
        if (tag === 'script' || tag === 'style' || tag === 'noscript') return null;
        var node = {
            tag: tag,
            id: el.id || undefined,
            classes: el.className && typeof el.className === 'string'
                     ? el.className.split(/\s+/).filter(Boolean) : undefined,
            attrs: {}
        };
        // Capture select attributes.
        ['href', 'src', 'type', 'name', 'value', 'placeholder', 'role',
         'aria-label', 'data-testid', 'title', 'alt'].forEach(function(a) {
            var v = el.getAttribute(a);
            if (v) node.attrs[a] = v.length > 200 ? v.substring(0, 200) : v;
        });
        if (Object.keys(node.attrs).length === 0) delete node.attrs;
        // Visible text (direct, not descendants).
        var directText = '';
        el.childNodes.forEach(function(c) {
            if (c.nodeType === Node.TEXT_NODE) directText += (c.textContent || '');
        });
        directText = directText.trim();
        if (directText) node.text = directText.length > 200
                                    ? directText.substring(0, 200) : directText;
        // Children.
        var kids = [];
        el.childNodes.forEach(function(c) {
            var s = snap(c, depth + 1);
            if (s) kids.push(s);
        });
        if (kids.length) node.children = kids;
        return node;
    }
    return snap(document.documentElement, 0);
})();
"""


class BrowserDriver:
    """Wrapper around Playwright (Google Chrome / Chromium) for iDRAC UI automation.

    Usage::

        driver = BrowserDriver(get_config())
        driver.setup()
        driver.navigate("https://192.168.1.100")
        ...
        driver.close()

    Or as a context manager::

        with BrowserDriver(get_config()) as driver:
            driver.navigate(driver.config.idrac.base_url)
    """

    def __init__(self, config: Optional[AppConfig] = None) -> None:
        self.config: AppConfig = config or get_config()
        self._playwright: Optional[Playwright] = None
        self._browser: Optional[Browser] = None
        self._context: Optional[BrowserContext] = None
        self._page: Optional[Page] = None

    # ------------------------------------------------------------------
    # Setup / teardown
    # ------------------------------------------------------------------

    def setup(self) -> "BrowserDriver":
        """Initialize the browser (Google Chrome on Linux, Chromium elsewhere).

        Returns
        -------
        BrowserDriver
            ``self``, for fluent usage.
        """
        bc = self.config.browser

        launch_args: List[str] = [
            "--ignore-certificate-errors",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-gpu",
            "--allow-insecure-localhost",
            "--disable-background-timer-throttling",
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
            "--disable-hang-monitor",
            "--disable-ipc-flooding-protection",
            "--disable-features=TranslateUI",
            "--disable-extensions",
        ]

        for arg in bc.extra_args:
            launch_args.append(arg)

        # On Linux, prefer system Chrome over bundled Chromium (avoids
        # download issues behind proxies / self-signed certs in WSL2).
        import shutil
        import sys
        launch_kwargs: Dict[str, Any] = {
            "headless": bc.headless,
            "args": launch_args,
        }
        browser_label = "Playwright bundled Chromium"
        if sys.platform == "linux":
            chrome_path = shutil.which("google-chrome") or shutil.which("chromium-browser")
            if chrome_path:
                launch_kwargs["channel"] = "chrome"
                launch_kwargs["executable_path"] = chrome_path
                browser_label = "Google Chrome"
                logger.info("Using system Google Chrome: %s", chrome_path)

        logger.info("Launching %s (headless=%s)", browser_label, bc.headless)

        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch(**launch_kwargs)
        self._context = self._browser.new_context(
            ignore_https_errors=True,
            viewport={"width": bc.window_width, "height": bc.window_height},
        )

        timeout_ms = bc.timeout * 1000
        self._context.set_default_navigation_timeout(timeout_ms)
        self._context.set_default_timeout(timeout_ms)

        self._page = self._context.new_page()

        logger.info("%s ready", browser_label)
        return self

    def close(self) -> None:
        """Close the browser and release Playwright resources."""
        if self._browser:
            try:
                self._browser.close()
                logger.info("Browser closed")
            except Exception as exc:
                logger.warning("Error closing browser: %s", exc)
            finally:
                self._browser = None
                self._context = None
                self._page = None
        if self._playwright:
            try:
                self._playwright.stop()
            except Exception as exc:
                logger.warning("Error stopping Playwright: %s", exc)
            finally:
                self._playwright = None

    # Context manager support.
    def __enter__(self) -> "BrowserDriver":
        self.setup()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def driver(self) -> Page:
        """Return the underlying Playwright ``Page``, raising if not set up.

        Other modules that previously accessed ``driver.driver`` to get the
        Selenium WebDriver will now receive a Playwright ``Page`` object.
        """
        if self._page is None:
            raise RuntimeError(
                "Browser is not initialised. Call setup() first."
            )
        return self._page

    @property
    def page(self) -> Page:
        """Return the Playwright ``Page`` (alias for ``driver``)."""
        return self.driver

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def navigate(self, url: str) -> None:
        """Navigate the browser to *url*.

        Parameters
        ----------
        url:
            The URL to navigate to.
        """
        logger.info("Navigating to %s", url)
        self.driver.goto(url)
        self.wait_for_page_load()

    def get_current_url(self) -> str:
        """Return the current page URL."""
        return self.driver.url

    def get_window_size(self) -> Dict[str, int]:
        """Return the current browser viewport size.

        Returns
        -------
        dict
            Dictionary with ``width`` and ``height`` keys.
        """
        size = self.driver.viewport_size
        if size is None:
            return {"width": 0, "height": 0}
        return {"width": size["width"], "height": size["height"]}

    def get_browser_info(self) -> Dict[str, str]:
        """Return basic information about the browser session.

        Returns
        -------
        dict
            Dictionary with ``browser_name`` and ``browser_version`` keys.
        """
        return {
            "browser_name": "chromium",
            "browser_version": self._browser.version if self._browser else "unknown",
        }

    # ------------------------------------------------------------------
    # Element finding
    # ------------------------------------------------------------------

    def find_element(self, by: str, value: str) -> Locator:
        """Find a single element with enhanced error handling.

        Parameters
        ----------
        by:
            Selenium-style ``By`` strategy string (e.g. ``"id"``, ``"css selector"``).
        value:
            The selector/locator value.

        Returns
        -------
        Locator
            A Playwright ``Locator`` for the matched element.

        Raises
        ------
        Exception
            When the element is not found.
        """
        selector = _to_playwright_selector(by, value)
        try:
            locator = self.driver.locator(selector).first
            return locator
        except Exception:
            logger.error("Element not found: %s=%s", by, value)
            raise

    def find_elements(self, by: str, value: str) -> List[Locator]:
        """Find multiple elements.

        Parameters
        ----------
        by:
            Selenium-style ``By`` strategy string.
        value:
            The selector/locator value.

        Returns
        -------
        list[Locator]
            Possibly empty list.
        """
        selector = _to_playwright_selector(by, value)
        try:
            return self.driver.locator(selector).all()
        except Exception as exc:
            logger.error("Error finding elements %s=%s: %s", by, value, exc)
            return []

    # ------------------------------------------------------------------
    # Script execution
    # ------------------------------------------------------------------

    def execute_script(self, script: str, *args: Any) -> Any:
        """Execute JavaScript in the browser context.

        Parameters
        ----------
        script:
            JavaScript source to execute.
        *args:
            Arguments passed to the script. When arguments are provided the
            script is wrapped so that ``arguments[0]``, ``arguments[1]`` etc.
            resolve to the supplied values (matching Selenium semantics).

        Returns
        -------
        Any
            The value returned by the script.
        """
        if args:
            return self.driver.evaluate(script, args[0] if len(args) == 1 else list(args))
        return self.driver.evaluate(script)

    # ------------------------------------------------------------------
    # Waits
    # ------------------------------------------------------------------

    def wait_for_element(
        self,
        by: str,
        value: str,
        timeout: Optional[int] = None,
    ) -> Locator:
        """Wait for an element to be present in the DOM.

        Parameters
        ----------
        by:
            Selenium-style ``By`` strategy string.
        value:
            The selector/locator value.
        timeout:
            Maximum seconds to wait (defaults to the configured timeout).

        Returns
        -------
        Locator
        """
        timeout = timeout or self.config.browser.timeout
        selector = _to_playwright_selector(by, value)
        try:
            locator = self.driver.locator(selector)
            locator.wait_for(timeout=timeout * 1000)
            return locator.first
        except PlaywrightTimeoutError:
            logger.error(
                "Timed out waiting for element %s=%s after %ds",
                by, value, timeout,
            )
            raise

    def wait_for_page_load(self, timeout: Optional[int] = None) -> None:
        """Wait until the page reaches ``domcontentloaded`` state.

        Parameters
        ----------
        timeout:
            Maximum seconds to wait.
        """
        timeout = timeout or self.config.browser.timeout
        try:
            self.driver.wait_for_load_state("domcontentloaded", timeout=timeout * 1000)
        except PlaywrightTimeoutError:
            logger.warning("Page did not reach load state within %ds", timeout)

    # ------------------------------------------------------------------
    # Page content
    # ------------------------------------------------------------------

    def get_page_source(self) -> str:
        """Return the current page HTML source."""
        return self.driver.content()

    def take_screenshot(self, filepath: Union[str, Path]) -> Path:
        """Save a screenshot of the current browser view.

        Parameters
        ----------
        filepath:
            Destination file path (PNG).

        Returns
        -------
        Path
            Resolved path to the saved file.
        """
        dest = Path(filepath)
        ensure_dir(dest.parent)
        self.driver.screenshot(path=str(dest))
        logger.debug("Screenshot saved to %s", dest)
        return dest

    def get_dom_snapshot(self) -> Optional[Dict[str, Any]]:
        """Return a simplified DOM tree of the current page as a dictionary.

        The snapshot limits depth to 8 levels and omits ``<script>`` /
        ``<style>`` elements to keep the payload manageable.
        """
        try:
            result = self.execute_script(_DOM_SNAPSHOT_JS)
            return result
        except Exception as exc:
            logger.warning("Failed to capture DOM snapshot: %s", exc)
            return None

    # ------------------------------------------------------------------
    # Action recorder
    # ------------------------------------------------------------------

    def inject_recorder_script(self) -> None:
        """Inject JavaScript that records user interactions.

        The script listens for click, input, change, select, scroll,
        keyboard, and navigation events, storing each action in
        ``window.__idrac_recorded_actions``.
        """
        try:
            self.execute_script(_RECORDER_JS)
            logger.debug("Recorder script injected")
        except Exception as exc:
            logger.warning("Failed to inject recorder script: %s", exc)

    def get_recorded_actions(self) -> List[Dict[str, Any]]:
        """Retrieve the list of actions captured by the recorder script.

        Returns
        -------
        list[dict]
            Each dict describes one recorded user action.
        """
        try:
            actions = self.execute_script(
                "window.__idrac_recorded_actions || []"
            )
            return actions or []
        except Exception as exc:
            logger.warning("Failed to retrieve recorded actions: %s", exc)
            return []

    def clear_recorded_actions(self) -> None:
        """Clear the array of recorded actions in the browser."""
        try:
            self.execute_script("window.__idrac_recorded_actions = []")
        except Exception as exc:
            logger.warning("Failed to clear recorded actions: %s", exc)
