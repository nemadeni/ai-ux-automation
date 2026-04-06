"""General-purpose helper utilities for iDRAC Browser Automation."""

import functools
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional, TypeVar

from playwright.sync_api import Locator, Page

from idrac_automation.utils.logger import get_logger

logger = get_logger(__name__)

T = TypeVar("T")


# ---------------------------------------------------------------------------
# Timestamp helpers
# ---------------------------------------------------------------------------

def timestamp_str() -> str:
    """Return the current UTC time as an ISO-8601 formatted string.

    Example: ``2024-06-15T14:30:45.123456+00:00``
    """
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Filesystem helpers
# ---------------------------------------------------------------------------

def sanitize_filename(name: str) -> str:
    """Make *name* safe for use as a filename.

    Replaces characters that are invalid on common filesystems with
    underscores.  Leading/trailing whitespace and dots are stripped.

    Parameters
    ----------
    name:
        The raw string to sanitize.

    Returns
    -------
    str
        A filesystem-safe version of *name*.
    """
    # Replace any character that is not alphanumeric, hyphen, underscore, or dot.
    safe = re.sub(r"[^\w\-.]", "_", name)
    # Collapse consecutive underscores.
    safe = re.sub(r"_+", "_", safe)
    # Strip leading/trailing underscores, dots, and whitespace.
    safe = safe.strip(" _.")
    return safe or "unnamed"


def ensure_dir(path: str | Path) -> Path:
    """Create directory (and parents) if it does not already exist.

    Parameters
    ----------
    path:
        Directory path to ensure exists.

    Returns
    -------
    Path
        The resolved ``Path`` object.
    """
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


# ---------------------------------------------------------------------------
# Playwright helpers
# ---------------------------------------------------------------------------

def take_screenshot(driver: Page, path: str | Path) -> Path:
    """Take a browser screenshot and save it to *path*.

    Parameters
    ----------
    driver:
        A Playwright ``Page`` instance.
    path:
        Destination file path (PNG).

    Returns
    -------
    Path
        The absolute path to the saved screenshot.
    """
    dest = Path(path)
    ensure_dir(dest.parent)
    driver.screenshot(path=str(dest))
    logger.debug("Screenshot saved to %s", dest)
    return dest


def get_element_descriptor(element: Locator) -> Dict[str, Any]:
    """Extract a descriptor dictionary for a Playwright ``Locator``.

    The returned dict contains keys useful for relocating or describing the
    element later (e.g. in recordings or AI prompts).

    Parameters
    ----------
    element:
        The Playwright ``Locator`` to describe.

    Returns
    -------
    dict
        A dictionary with keys: ``tag``, ``id``, ``class``, ``text``,
        ``xpath``.
    """
    try:
        tag = element.evaluate("el => el.tagName.toLowerCase()")
    except Exception:
        tag = ""

    try:
        elem_id = element.get_attribute("id") or ""
    except Exception:
        elem_id = ""

    try:
        elem_class = element.get_attribute("class") or ""
    except Exception:
        elem_class = ""

    try:
        text = (element.text_content() or "").strip()
        # Truncate very long text to keep descriptors manageable.
        if len(text) > 200:
            text = text[:200] + "..."
    except Exception:
        text = ""

    # Build an approximate XPath using the driver attached to the element.
    xpath = _build_xpath(element)

    return {
        "tag": tag,
        "id": elem_id,
        "class": elem_class,
        "text": text,
        "xpath": xpath,
    }


def _build_xpath(element: Locator) -> str:
    """Build an XPath expression for *element* using JavaScript."""
    js = """
    (el) => {
        function getXPath(node) {
            if (!node) return '';
            if (node.id) return '//*[@id="' + node.id + '"]';
            if (node === document.body) return '/html/body';
            var ix = 0;
            var siblings = node.parentNode ? node.parentNode.childNodes : [];
            for (var i = 0; i < siblings.length; i++) {
                var sibling = siblings[i];
                if (sibling === node) {
                    return getXPath(node.parentNode) + '/' + node.tagName.toLowerCase() + '[' + (ix + 1) + ']';
                }
                if (sibling.nodeType === 1 && sibling.tagName === node.tagName) {
                    ix++;
                }
            }
            return '';
        }
        return getXPath(el);
    }
    """
    try:
        return element.evaluate(js) or ""
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Retry decorator
# ---------------------------------------------------------------------------

def retry(
    fn: Optional[Callable[..., T]] = None,
    *,
    retries: int = 3,
    delay: float = 1.0,
) -> Callable[..., T]:
    """Retry decorator for functions that may fail transiently.

    Can be used with or without arguments::

        @retry
        def flaky():
            ...

        @retry(retries=5, delay=2)
        def also_flaky():
            ...

    Parameters
    ----------
    fn:
        The function to decorate (set automatically when used without
        parentheses).
    retries:
        Maximum number of retry attempts (total calls = retries + 1).
    delay:
        Seconds to wait between retries.

    Returns
    -------
    Callable
        The decorated function.
    """

    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> T:
            last_exc: Optional[Exception] = None
            for attempt in range(retries + 1):
                try:
                    return func(*args, **kwargs)
                except Exception as exc:
                    last_exc = exc
                    if attempt < retries:
                        logger.warning(
                            "Attempt %d/%d for %s failed: %s  -- retrying in %.1fs",
                            attempt + 1,
                            retries + 1,
                            func.__name__,
                            exc,
                            delay,
                        )
                        time.sleep(delay)
            # All attempts exhausted.
            raise last_exc  # type: ignore[misc]

        return wrapper

    # Allow bare @retry (without parentheses).
    if fn is not None:
        return decorator(fn)
    return decorator  # type: ignore[return-value]
