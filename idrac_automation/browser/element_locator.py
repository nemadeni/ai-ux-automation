"""Smart element locator for iDRAC Browser Automation.

Provides multi-strategy element location with fuzzy-matching fallback,
designed to handle the often inconsistent or dynamic selectors found in
Dell iDRAC web UIs.

Uses Playwright's synchronous API instead of Selenium.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional

from playwright.sync_api import Locator, Page

from idrac_automation.utils.logger import get_logger

logger = get_logger(__name__)


# Tags generally considered interactive.
_INTERACTIVE_TAGS = {
    "a", "button", "input", "select", "textarea", "label",
    "details", "summary", "option",
}

# CSS selector for interactive/clickable elements.
_INTERACTIVE_CSS = (
    "a, button, input, select, textarea, label, "
    "[role='button'], [role='link'], [role='tab'], [role='menuitem'], "
    "[onclick], [tabindex]"
)


class ElementLocator:
    """Locate elements using multiple strategies with fuzzy fallback.

    Parameters
    ----------
    driver:
        A ``BrowserDriver`` instance (from ``browser.driver``).
        The Playwright ``Page`` is accessed via ``driver.page``.
    """

    def __init__(self, driver: Any) -> None:
        self._browser = driver
        self._page: Page = driver.page  # Playwright Page object

    # ------------------------------------------------------------------
    # Multi-strategy locate
    # ------------------------------------------------------------------

    def find_by_multiple_strategies(
        self,
        descriptor: Dict[str, str],
    ) -> Locator:
        """Attempt to find an element using several locator strategies.

        The strategies are tried in order of reliability:

        1. ``id``
        2. ``css`` (CSS selector)
        3. ``xpath``
        4. ``link_text``
        5. ``partial_text``

        Parameters
        ----------
        descriptor:
            A dictionary that may contain keys ``id``, ``css``, ``xpath``,
            ``link_text``, and/or ``partial_text``.

        Returns
        -------
        Locator

        Raises
        ------
        Exception
            When no strategy succeeds.
        """
        strategies = [
            ("id", lambda v: self._page.locator(f"#{v}")),
            ("css", lambda v: self._page.locator(v)),
            ("xpath", lambda v: self._page.locator(f"xpath={v}")),
            ("link_text", lambda v: self._page.get_by_role("link", name=v, exact=True)),
            ("partial_text", lambda v: self._page.locator("a").filter(has_text=v)),
        ]

        last_exc: Optional[Exception] = None

        for key, make_locator in strategies:
            value = descriptor.get(key)
            if not value:
                continue
            try:
                locator = make_locator(value)
                if locator.count() > 0:
                    logger.debug(
                        "Element found via %s strategy: %s", key, _truncate(value)
                    )
                    return locator.first
            except Exception as exc:
                logger.debug(
                    "Strategy %s (%s) failed: %s", key, _truncate(value), exc
                )
                last_exc = exc

        raise Exception(
            f"Could not locate element with descriptor: {descriptor}"
        ) from last_exc

    # ------------------------------------------------------------------
    # Robust selector generation
    # ------------------------------------------------------------------

    def generate_robust_selector(
        self,
        element: Locator,
    ) -> Dict[str, str]:
        """Generate multiple selector strategies for *element*.

        Returns
        -------
        dict
            Keys: ``css``, ``xpath``, ``id``, ``text``.  Values may be
            empty strings if a strategy is not applicable.
        """
        selectors: Dict[str, str] = {
            "css": "",
            "xpath": "",
            "id": "",
            "text": "",
        }

        try:
            elem_id = element.get_attribute("id") or ""
            if elem_id:
                selectors["id"] = elem_id
                selectors["css"] = f"#{_css_escape(elem_id)}"
        except Exception:
            pass

        # CSS selector via JS.
        try:
            handle = element.element_handle()
            css = self._page.evaluate(_JS_CSS_SELECTOR, handle)
            if css:
                selectors["css"] = css
        except Exception:
            pass

        # XPath via JS.
        try:
            handle = element.element_handle()
            xpath = self._page.evaluate(_JS_XPATH_SELECTOR, handle)
            if xpath:
                selectors["xpath"] = xpath
        except Exception:
            pass

        # Visible text.
        try:
            text = (element.text_content() or "").strip()
            if text:
                selectors["text"] = text[:200]
        except Exception:
            pass

        return selectors

    # ------------------------------------------------------------------
    # Fuzzy / similar element matching
    # ------------------------------------------------------------------

    def find_similar_element(
        self,
        descriptor: Dict[str, str],
    ) -> Locator:
        """Find an element similar to *descriptor* when an exact match fails.

        Collects all interactive elements on the page, scores each against
        the descriptor (by tag, classes, text, id), and returns the best
        match.

        Parameters
        ----------
        descriptor:
            A dictionary that should contain some of: ``tag``, ``id``,
            ``class`` (space-separated), ``text``, ``css``, ``xpath``.

        Returns
        -------
        Locator

        Raises
        ------
        Exception
            When no sufficiently similar element is found.
        """
        candidates = self._get_candidate_elements()
        if not candidates:
            raise Exception(
                "No interactive elements on page to compare against."
            )

        target_tag = descriptor.get("tag", "").lower()
        target_id = descriptor.get("id", "")
        target_classes = set(descriptor.get("class", "").split())
        target_text = descriptor.get("text", "")

        scored: List[tuple] = []

        for elem in candidates:
            try:
                score = self._score_element(
                    elem, target_tag, target_id, target_classes, target_text
                )
                scored.append((score, elem))
            except Exception:
                continue

        if not scored:
            raise Exception(
                "Could not score any candidate elements."
            )

        scored.sort(key=lambda t: t[0], reverse=True)
        best_score, best_elem = scored[0]

        if best_score < 0.2:
            raise Exception(
                f"Best candidate score {best_score:.2f} is below threshold."
            )

        logger.info(
            "Fuzzy match found element (score=%.2f): tag=%s id=%s",
            best_score,
            _safe_attr(best_elem, "tagName"),
            _safe_attr(best_elem, "id"),
        )
        return best_elem

    # ------------------------------------------------------------------
    # Interactive element enumeration
    # ------------------------------------------------------------------

    def get_interactive_elements(self) -> List[Dict[str, Any]]:
        """Return all interactive/clickable elements on the current page.

        Each element is represented as a dictionary with:

        - ``tag``, ``id``, ``classes``, ``text``, ``href``, ``type``
        - ``selector`` (CSS), ``xpath``
        - ``is_visible``, ``bounding_box``

        Returns
        -------
        list[dict]
        """
        try:
            elements = self._page.locator(_INTERACTIVE_CSS).all()
        except Exception as exc:
            logger.warning("Failed to query interactive elements: %s", exc)
            return []

        results: List[Dict[str, Any]] = []

        for elem in elements:
            try:
                info = self._describe_element(elem)
                if info is not None:
                    results.append(info)
            except Exception:
                continue

        logger.debug("Found %d interactive elements", len(results))
        return results

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_candidate_elements(self) -> List[Locator]:
        """Return a list of interactive elements for fuzzy matching."""
        try:
            return self._page.locator(_INTERACTIVE_CSS).all()
        except Exception:
            return []

    @staticmethod
    def _score_element(
        elem: Locator,
        target_tag: str,
        target_id: str,
        target_classes: set,
        target_text: str,
    ) -> float:
        """Score how closely *elem* matches the target descriptor.

        Returns a float in [0, 1].
        """
        score = 0.0

        # --- Tag match (weight 0.15) ---
        try:
            tag = (elem.evaluate("el => el.tagName.toLowerCase()") or "")
        except Exception:
            tag = ""
        if target_tag and tag == target_tag:
            score += 0.15

        # --- ID match (weight 0.30) ---
        try:
            elem_id = elem.get_attribute("id") or ""
        except Exception:
            elem_id = ""
        if target_id and elem_id:
            if elem_id == target_id:
                score += 0.30
            elif target_id in elem_id or elem_id in target_id:
                score += 0.15

        # --- Class overlap (weight 0.20) ---
        try:
            elem_classes = set((elem.get_attribute("class") or "").split())
        except Exception:
            elem_classes = set()
        if target_classes and elem_classes:
            overlap = len(target_classes & elem_classes)
            total = len(target_classes | elem_classes)
            if total > 0:
                score += 0.20 * (overlap / total)

        # --- Text similarity (weight 0.35) ---
        try:
            elem_text = (elem.text_content() or "").strip()
        except Exception:
            elem_text = ""
        if target_text and elem_text:
            ratio = SequenceMatcher(None, target_text.lower(), elem_text.lower()).ratio()
            score += 0.35 * ratio

        return score

    def _describe_element(self, elem: Locator) -> Optional[Dict[str, Any]]:
        """Build a descriptor dictionary for *elem*.

        Returns ``None`` if the element is not usable (e.g. invisible with
        no text).
        """
        tag = (elem.evaluate("el => el.tagName.toLowerCase()") or "")
        elem_id = elem.get_attribute("id") or ""
        classes = (elem.get_attribute("class") or "").strip()
        text = (elem.text_content() or "").strip()
        if len(text) > 200:
            text = text[:200] + "..."
        href = elem.get_attribute("href") or ""
        elem_type = elem.get_attribute("type") or ""

        # Visibility.
        is_visible = elem.is_visible()

        # Bounding box.
        try:
            rect = elem.bounding_box()  # {x, y, width, height} or None
            if rect:
                bounding_box = {
                    "x": rect.get("x", 0),
                    "y": rect.get("y", 0),
                    "width": rect.get("width", 0),
                    "height": rect.get("height", 0),
                }
            else:
                bounding_box = {"x": 0, "y": 0, "width": 0, "height": 0}
        except Exception:
            bounding_box = {"x": 0, "y": 0, "width": 0, "height": 0}

        # CSS selector.
        try:
            handle = elem.element_handle()
            css_sel = self._page.evaluate(_JS_CSS_SELECTOR, handle) or ""
        except Exception:
            css_sel = ""

        # XPath.
        try:
            handle = elem.element_handle()
            xpath = self._page.evaluate(_JS_XPATH_SELECTOR, handle) or ""
        except Exception:
            xpath = ""

        return {
            "tag": tag,
            "id": elem_id,
            "classes": classes,
            "text": text,
            "href": href,
            "type": elem_type,
            "selector": css_sel,
            "xpath": xpath,
            "is_visible": is_visible,
            "bounding_box": bounding_box,
        }


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------

def _truncate(value: str, max_len: int = 80) -> str:
    """Truncate a string for log display."""
    if len(value) <= max_len:
        return value
    return value[:max_len] + "..."


def _css_escape(value: str) -> str:
    """Escape a string for use in a CSS selector (simplified)."""
    return re.sub(r"([\"'\\#.:;,!?@\[\](){}=<>+~^$|/])", r"\\\1", value)


def _safe_attr(elem: Locator, attr: str) -> str:
    """Safely get an attribute from a Playwright Locator, returning '' on failure."""
    try:
        if attr == "tagName":
            return elem.evaluate("el => el.tagName.toLowerCase()") or ""
        return elem.get_attribute(attr) or ""
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# JavaScript helpers used by methods above
# ---------------------------------------------------------------------------

# Playwright's page.evaluate() passes the element as a function argument,
# so we use arrow functions with an `el` parameter instead of `arguments[0]`.

_JS_CSS_SELECTOR = """
(el) => {
    if (!el) return '';
    if (el.id) return '#' + CSS.escape(el.id);
    var path = [];
    while (el && el.nodeType === Node.ELEMENT_NODE) {
        var sel = el.tagName.toLowerCase();
        if (el.id) {
            path.unshift('#' + CSS.escape(el.id));
            break;
        }
        var sib = el, nth = 1;
        while (sib = sib.previousElementSibling) {
            if (sib.tagName === el.tagName) nth++;
        }
        if (nth > 1) sel += ':nth-of-type(' + nth + ')';
        path.unshift(sel);
        el = el.parentElement;
    }
    return path.join(' > ');
}
"""

_JS_XPATH_SELECTOR = """
(el) => {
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
"""
