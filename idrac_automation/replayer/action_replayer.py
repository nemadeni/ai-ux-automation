"""Action replayer for reproducing recorded iDRAC UI interactions.

This module takes a ``RecordingSession`` (produced by the ``ActionRecorder``)
and replays each captured action against a live iDRAC web interface. It uses
multiple element-location strategies with graceful fallback and detailed
per-action result reporting.
"""

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from playwright.sync_api import Locator, Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from ..browser.driver import BrowserDriver
from ..recorder.action_recorder import ActionType, RecordedAction, RecordingSession

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Result dataclasses
# ---------------------------------------------------------------------------

@dataclass
class ActionResult:
    """Outcome of replaying a single recorded action.

    Attributes:
        action_index: Zero-based position of the action within its session.
        action_type: String name of the action type that was replayed.
        status: One of ``"success"``, ``"failed"``, or ``"skipped"``.
        error_message: Human-readable description of any error that occurred.
        screenshot_path: Path to a screenshot taken after the action completed
                         (or after it failed).
        element_found_by: Description of the strategy that successfully located
                          the target element (e.g., ``"css_selector"``,
                          ``"xpath"``, ``"id"``).
    """

    action_index: int
    action_type: str
    status: str  # "success", "failed", "skipped"
    error_message: str = ""
    screenshot_path: str = ""
    element_found_by: str = ""


@dataclass
class ReplayResult:
    """Aggregate result of replaying an entire recording session.

    Attributes:
        session_name: Name of the replayed recording session.
        total_actions: Total number of actions in the session.
        successful: Count of actions that replayed successfully.
        failed: Count of actions that failed during replay.
        skipped: Count of actions that were skipped.
        action_results: Per-action results in session order.
        duration_seconds: Wall-clock time taken to replay the session.
    """

    session_name: str
    total_actions: int
    successful: int = 0
    failed: int = 0
    skipped: int = 0
    action_results: list[ActionResult] = field(default_factory=list)
    duration_seconds: float = 0.0


# ---------------------------------------------------------------------------
# Key name mapping (recorded key names -> Playwright key names)
# ---------------------------------------------------------------------------

_KEY_MAP: dict[str, str] = {
    "Enter": "Enter",
    "Escape": "Escape",
    "Tab": "Tab",
    "Backspace": "Backspace",
    "Delete": "Delete",
    "ArrowUp": "ArrowUp",
    "ArrowDown": "ArrowDown",
    "ArrowLeft": "ArrowLeft",
    "ArrowRight": "ArrowRight",
    "Home": "Home",
    "End": "End",
    "PageUp": "PageUp",
    "PageDown": "PageDown",
}

# Modifier key mapping (metadata flag names -> Playwright modifier names)
_MODIFIER_MAP: dict[str, str] = {
    "ctrlKey": "Control",
    "altKey": "Alt",
    "shiftKey": "Shift",
    "metaKey": "Meta",
}


class ActionReplayer:
    """Replays a recorded sequence of iDRAC UI interactions.

    Each action in the recording is located by trying several strategies in
    order (ID, CSS selector, XPath, text matching). If an element cannot be
    found by any strategy the action is marked as failed and replay continues
    with the next action.

    Args:
        browser_driver: An active ``BrowserDriver`` instance controlling the browser.
        element_locator: An ``ElementLocator`` instance used for advanced
                         element discovery when simple selectors fail.
        config: Application configuration object.  Relevant keys include
                ``recording_output_dir``.
    """

    def __init__(self, browser_driver: BrowserDriver, element_locator, config) -> None:
        self.driver = browser_driver
        self.element_locator = element_locator
        self.config = config
        self._session_dead: bool = False

    # ------------------------------------------------------------------
    # Session-level replay
    # ------------------------------------------------------------------

    def replay_session(
        self,
        session: RecordingSession,
        speed: float = 1.0,
    ) -> ReplayResult:
        """Replay all actions from a recording session.

        Actions are replayed in their original order.  The timing between
        consecutive actions mirrors the original recording, scaled by the
        *speed* multiplier.

        Args:
            session: The ``RecordingSession`` to replay.
            speed: Playback speed multiplier.  ``1.0`` replays at original
                   speed, ``2.0`` at double speed, ``0.5`` at half speed, etc.
                   Values less than or equal to zero are clamped to ``0.1``.

        Returns:
            A ``ReplayResult`` summarising the outcome of every action.
        """
        speed = max(speed, 0.1)

        result = ReplayResult(
            session_name=session.name,
            total_actions=len(session.actions),
        )

        validation_warnings = self.validate_session(session)
        if validation_warnings:
            for warning in validation_warnings:
                logger.warning("Validation: %s", warning)

        # Pre-process: collapse consecutive scrolls and filter noise
        actions = self._deduplicate_actions(session.actions)

        logger.info(
            "Replaying session '%s' (%d actions, %d after dedup, speed=%.1fx)",
            session.name,
            len(session.actions),
            len(actions),
            speed,
        )

        result.total_actions = len(actions)
        replay_start = time.monotonic()

        for idx, action in enumerate(actions):
            # Insert realistic timing gaps between actions
            if idx > 0:
                self._wait_between_actions(
                    actions[idx - 1], action, speed
                )

            # Detect dead browser session early to avoid wasting time
            if self._session_dead:
                action_result = self._failed_result(
                    action, "Browser session lost (skipped).", "none"
                )
                action_result.action_index = idx
                action_result.status = "skipped"
                result.action_results.append(action_result)
                result.skipped += 1
                logger.info(
                    "  Action %d/%d [%s] SKIPPED: browser session lost",
                    idx + 1, len(actions), action.action_type.value,
                )
                continue

            action_result = self.replay_action(action)
            action_result.action_index = idx

            result.action_results.append(action_result)
            if action_result.status == "success":
                result.successful += 1
            elif action_result.status == "failed":
                result.failed += 1
                # Check if the failure was due to a dead session
                if action_result.error_message and any(
                    phrase in action_result.error_message.lower()
                    for phrase in (
                        "invalid session",
                        "browser has been closed",
                        "target page",
                        "target closed",
                        "connection refused",
                    )
                ):
                    self._session_dead = True
            else:
                result.skipped += 1

            logger.info(
                "  Action %d/%d [%s] %s: %s%s",
                idx + 1,
                len(actions),
                action.action_type.value,
                action_result.status.upper(),
                action_result.element_found_by or "",
                f" -- {action_result.error_message}" if action_result.error_message else "",
            )

        result.duration_seconds = time.monotonic() - replay_start

        logger.info(
            "Replay complete: %d succeeded, %d failed, %d skipped (%.1fs)",
            result.successful,
            result.failed,
            result.skipped,
            result.duration_seconds,
        )

        return result

    # ------------------------------------------------------------------
    # Action deduplication / filtering
    # ------------------------------------------------------------------

    @staticmethod
    def _deduplicate_actions(
        actions: list["RecordedAction"],
    ) -> list["RecordedAction"]:
        """Collapse consecutive duplicate actions to reduce replay noise.

        Currently handles:
        * Consecutive ``scroll`` actions -> keep only the last one.
        * Consecutive ``navigate`` actions to the **same** URL -> keep one.
        """
        if not actions:
            return actions

        result: list[RecordedAction] = []
        for action in actions:
            if not result:
                result.append(action)
                continue
            prev = result[-1]
            # Collapse consecutive scrolls - keep only the latest position
            if (
                action.action_type == ActionType.SCROLL
                and prev.action_type == ActionType.SCROLL
            ):
                result[-1] = action  # replace with latest scroll
                continue
            # Collapse consecutive navigates to the same URL
            if (
                action.action_type == ActionType.NAVIGATE
                and prev.action_type == ActionType.NAVIGATE
                and action.url == prev.url
            ):
                continue
            result.append(action)
        return result

    # ------------------------------------------------------------------
    # Single-action replay
    # ------------------------------------------------------------------

    def replay_action(self, action: RecordedAction) -> ActionResult:
        """Replay a single recorded action.

        The method delegates to the appropriate handler based on the
        ``action.action_type`` and returns an ``ActionResult`` describing
        the outcome.

        Args:
            action: The ``RecordedAction`` to replay.

        Returns:
            An ``ActionResult`` with status, error info, and element-location
            strategy used.
        """
        handler_map = {
            ActionType.CLICK: self._replay_click,
            ActionType.INPUT: self._replay_input,
            ActionType.SELECT: self._replay_select,
            ActionType.NAVIGATE: self._replay_navigate,
            ActionType.SCROLL: self._replay_scroll,
            ActionType.WAIT: self._replay_wait,
            ActionType.KEYBOARD: self._replay_keyboard,
            ActionType.HOVER: self._replay_hover,
            ActionType.SCREENSHOT: self._replay_screenshot,
            ActionType.ASSERT: self._replay_assert,
        }

        handler = handler_map.get(action.action_type)
        if handler is None:
            return ActionResult(
                action_index=0,
                action_type=action.action_type.value,
                status="skipped",
                error_message=f"No handler for action type '{action.action_type.value}'.",
            )

        try:
            return handler(action)
        except Exception as exc:
            logger.error(
                "Unhandled error replaying %s: %s",
                action.action_type.value,
                exc,
                exc_info=True,
            )
            return ActionResult(
                action_index=0,
                action_type=action.action_type.value,
                status="failed",
                error_message=str(exc),
            )

    # ------------------------------------------------------------------
    # Action handlers
    # ------------------------------------------------------------------

    def _replay_click(self, action: RecordedAction) -> ActionResult:
        """Find the target element, wait until clickable, and click it.

        Playwright's ``click()`` already performs auto-waiting for the element
        to become visible, stable, and enabled before clicking.  If the
        standard click fails (e.g. element is obscured by an overlay),
        fallback strategies are tried in order:

        1. ``click(force=True)`` - bypasses actionability checks.
        2. Re-find the element and ``click(force=True)``.
        3. Pure JS ``el.click()`` as a last resort.
        """
        self._wait_for_overlay()
        locator, found_by = self._find_element(action)
        if locator is None:
            return self._failed_result(action, "Element not found for click.", found_by)

        # Intercept clicks on file input elements: instead of clicking
        # (which opens a native OS file dialog that automation cannot control),
        # send the configured plugin file path directly via set_input_files().
        if self._is_file_input(locator, action):
            return self._handle_file_input(locator, action, found_by)

        try:
            locator.click(timeout=5000)
        except Exception as click_exc:
            # Force-click fallback (bypasses actionability checks)
            try:
                locator.click(force=True, timeout=5000)
                logger.debug(
                    "Used force click for [%s]",
                    action.target_text or action.target_selector,
                )
            except Exception:
                # Re-find the element in case the DOM shifted during click attempt
                retry_locator, retry_by = self._try_find_element_once(action)
                if retry_locator is not None:
                    try:
                        retry_locator.click(force=True, timeout=5000)
                        logger.debug(
                            "Used force click (re-found) for [%s]",
                            action.target_text or action.target_selector,
                        )
                        self._wait_for_overlay(timeout=10)
                        return self._success_result(action, retry_by)
                    except Exception:
                        pass
                # Last resort: JS click on the original locator
                try:
                    locator.evaluate("el => el.click()")
                    logger.debug(
                        "Used JS click fallback for [%s]",
                        action.target_text or action.target_selector,
                    )
                except Exception:
                    return self._failed_result(
                        action, f"Click failed: {click_exc}", found_by
                    )

        # Post-click: wait for any spinners/overlays triggered by the click
        self._wait_for_overlay(timeout=10)
        return self._success_result(action, found_by)

    def _wait_for_overlay(self, timeout: int = 15) -> None:
        """Wait for any spinner overlay to disappear before interacting."""
        page: Page = self.driver.driver
        try:
            page.locator(".spinner_overlay").wait_for(
                state="hidden", timeout=timeout * 1000
            )
        except PlaywrightTimeoutError:
            pass
        except Exception:
            pass

    # ------------------------------------------------------------------
    # File input handling
    # ------------------------------------------------------------------

    @staticmethod
    def _is_file_input(locator: Locator, action: RecordedAction) -> bool:
        """Return True if the element is a file input or related to file selection.

        Detects ``<input type="file">`` elements as well as regular
        ``<input>`` elements on firmware/plugin update pages that are
        used for file path entry.
        """
        try:
            tag = (locator.evaluate("el => el.tagName") or "").lower()
            input_type = (locator.get_attribute("type") or "").lower()
            if tag == "input" and input_type == "file":
                return True
        except Exception:
            pass

        # Heuristic: an <input> click on a manual-update / plugin page
        # with no text and no value is likely a file path field.
        if action.target_tag == "input" and not action.target_text and not action.value:
            url = getattr(action, "url", "") or ""
            if any(kw in url for kw in ("manual-update", "system-update", "firmware", "plugin")):
                return True

        return False

    def _handle_file_input(
        self,
        locator: Locator,
        action: RecordedAction,
        found_by: str,
    ) -> ActionResult:
        """Send the configured plugin/firmware file path to a file input element.

        Instead of clicking (which opens a native OS file dialog that
        automation cannot interact with), this method uses Playwright's
        ``set_input_files()`` for ``<input type="file">`` elements or
        ``fill()`` for regular text inputs.

        The path is read from ``config.plugin.path`` (env var
        ``PLUGIN_PATH``).
        """
        plugin_path = getattr(self.config, "plugin", None) and self.config.plugin.path
        if not plugin_path:
            logger.warning(
                "File input detected but PLUGIN_PATH is not set in .env. "
                "Falling back to normal click."
            )
            # Fall through to normal click behaviour
            try:
                locator.click(timeout=5000)
            except Exception:
                try:
                    locator.click(force=True, timeout=5000)
                except Exception as exc:
                    return self._failed_result(
                        action, f"File input click failed: {exc}", found_by
                    )
            return self._success_result(action, found_by)

        # Determine input type to choose the right Playwright API
        try:
            input_type = (locator.get_attribute("type") or "").lower()
        except Exception:
            input_type = ""

        try:
            if input_type == "file":
                # set_input_files handles hidden file inputs without needing
                # any visibility hacks - Playwright sends the path directly.
                locator.set_input_files(plugin_path)
            else:
                locator.fill(plugin_path)
            logger.info("Sent plugin path '%s' to file input element.", plugin_path)
            return self._success_result(action, f"{found_by}+plugin_path")
        except Exception as exc:
            return self._failed_result(
                action,
                f"Failed to send plugin path to file input: {exc}",
                found_by,
            )

    def _replay_input(self, action: RecordedAction) -> ActionResult:
        """Clear the target input element and type the recorded value.

        Uses Playwright's ``fill()`` which clears the field and types the
        new value in one atomic operation.
        """
        # Skip browser-generated fake file paths - the real file was already
        # sent via _handle_file_input on the preceding click action.
        val = action.value or ""
        if val.startswith("C:\\fakepath\\") or val.startswith("C:\\fakepath/"):
            logger.info("Skipping fakepath input value: %s", val)
            return self._success_result(action, "skipped-fakepath")
        self._wait_for_overlay()
        locator, found_by = self._find_element(action)
        if locator is None:
            return self._failed_result(action, "Element not found for input.", found_by)
        locator.fill(action.value or "")
        return self._success_result(action, found_by)

    def _replay_select(self, action: RecordedAction) -> ActionResult:
        """Select an option in a <select> element by value, falling back to visible text."""
        self._wait_for_overlay()
        locator, found_by = self._find_element(action)
        if locator is None:
            return self._failed_result(action, "Element not found for select.", found_by)
        try:
            locator.select_option(value=action.value)
        except Exception:
            try:
                locator.select_option(label=action.value)
            except Exception as exc:
                return self._failed_result(
                    action,
                    f"Could not select value '{action.value}': {exc}",
                    found_by,
                )
        return self._success_result(action, found_by)

    def _replay_navigate(self, action: RecordedAction) -> ActionResult:
        """Navigate the browser to the recorded URL."""
        url = action.url or action.value
        if not url:
            return self._failed_result(action, "No URL provided for navigation.")
        self.driver.navigate(url)
        return self._success_result(action, "direct_url")

    def _replay_scroll(self, action: RecordedAction) -> ActionResult:
        """Scroll the page to the recorded coordinates."""
        page: Page = self.driver.driver
        x = action.coordinates.get("x", 0)
        y = action.coordinates.get("y", 0)
        page.evaluate(f"window.scrollTo({x}, {y})")
        return self._success_result(action, "js_scroll")

    def _replay_wait(self, action: RecordedAction) -> ActionResult:
        """Pause execution for the duration stored in the action value."""
        try:
            duration = float(action.value) if action.value else 1.0
        except (ValueError, TypeError):
            duration = 1.0
        time.sleep(duration)
        return self._success_result(action, "sleep")

    def _replay_keyboard(self, action: RecordedAction) -> ActionResult:
        """Send a keyboard event to the currently focused element or page body.

        Uses Playwright's keyboard API.  For modifier combinations (e.g.
        Ctrl+C) builds a combo string like ``"Control+c"`` and sends it
        via ``page.keyboard.press()``.
        """
        page: Page = self.driver.driver
        locator, found_by = self._find_element(action)

        key_value = _KEY_MAP.get(action.value, action.value)

        # Collect modifier keys from metadata
        meta = action.metadata or {}
        modifiers: list[str] = []
        for meta_key, pw_key in _MODIFIER_MAP.items():
            if meta.get(meta_key):
                modifiers.append(pw_key)

        if modifiers:
            # Build modifier string like "Control+Shift+a"
            key_combo = "+".join(modifiers + [key_value])
            page.keyboard.press(key_combo)
        elif locator is not None:
            # Send key to the found element (focuses it first)
            locator.press(key_value)
        else:
            # No element found; send key at the page level
            page.keyboard.press(key_value)
            found_by = "body_fallback"

        if locator is None and not modifiers:
            found_by = "body_fallback"

        return self._success_result(action, found_by or "body_fallback")

    def _replay_hover(self, action: RecordedAction) -> ActionResult:
        """Move the mouse over the target element."""
        self._wait_for_overlay()
        locator, found_by = self._find_element(action)
        if locator is None:
            return self._failed_result(action, "Element not found for hover.", found_by)
        locator.hover()
        return self._success_result(action, found_by)

    def _replay_screenshot(self, action: RecordedAction) -> ActionResult:
        """Capture a screenshot (informational action during replay)."""
        page: Page = self.driver.driver
        output_dir = Path(
            getattr(self.config, "recording", None)
            and self.config.recording.output_dir
            or "recordings"
        )
        output_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = output_dir / f"replay_screenshot_{ts}.png"
        try:
            page.screenshot(path=str(path))
        except Exception as exc:
            return self._failed_result(action, f"Screenshot failed: {exc}")
        return ActionResult(
            action_index=0,
            action_type=action.action_type.value,
            status="success",
            screenshot_path=str(path),
            element_found_by="screenshot",
        )

    def _replay_assert(self, action: RecordedAction) -> ActionResult:
        """Verify that the target element exists and optionally contains expected text."""
        locator, found_by = self._find_element(action)
        if locator is None:
            return self._failed_result(
                action, "Assertion failed: element not found.", found_by
            )

        expected_text = action.value
        if expected_text:
            actual_text = locator.text_content() or ""
            if expected_text not in actual_text:
                return self._failed_result(
                    action,
                    f"Assertion failed: expected text '{expected_text}' "
                    f"not found in '{actual_text[:200]}'.",
                    found_by,
                )

        return self._success_result(action, found_by)

    # ------------------------------------------------------------------
    # Element location strategies
    # ------------------------------------------------------------------

    def _find_element(self, action: RecordedAction, timeout: float = 20.0):
        """Attempt to locate a DOM element using multiple strategies with retry.

        All strategies are attempted in a polling loop for up to *timeout*
        seconds, which allows the page to finish rendering after navigation
        or SPA route changes.

        Strategies are tried in order of specificity on each poll iteration:
        1. By DOM ``id`` attribute.
        2. By CSS selector.
        3. By XPath.
        4. By stable parent ID + descendant text match.
        5. By tag name + visible text (exact match).
        6. Broad text search across all visible elements.

        Args:
            action: The recorded action whose target element we need to find.
            timeout: Maximum seconds to keep retrying before giving up.

        Returns:
            A tuple ``(locator, strategy_name)`` where *locator* is a
            Playwright ``Locator`` or ``None``, and *strategy_name* describes
            which strategy succeeded (or ``"none"`` if all failed).
        """
        deadline = time.monotonic() + timeout
        poll_interval = 0.5

        while True:
            result = self._try_find_element_once(action)
            if result[0] is not None:
                return result

            # Check if we still have time to retry
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break

            logger.debug(
                "Element not found yet for [%s] '%s', retrying (%.1fs remaining)...",
                action.action_type.value,
                action.target_text or action.target_selector or action.target_id or "",
                remaining,
            )
            time.sleep(min(poll_interval, remaining))

        return None, "none"

    @staticmethod
    def _extract_stable_id(selector: str) -> str | None:
        """Extract a stable parent ID from a CSS selector.

        Dynamic IDs that contain digits (e.g. ``#clr-id-8``,
        ``#def-dg-row12``) are skipped because they change between sessions.
        Returns the first ``#some-id`` portion that looks stable, or ``None``.
        """
        ids = re.findall(r"#([\w-]+)", selector or "")
        for id_val in ids:
            # Skip IDs that end with a number or look auto-generated
            if re.search(r"\d+$", id_val):
                continue
            # Skip very short IDs that are likely generated
            if len(id_val) <= 3:
                continue
            return id_val
        return None

    def _try_find_element_once(self, action: RecordedAction):
        """Single attempt to locate an element using all strategies.

        Unlike the Selenium version there is no need to toggle implicit waits
        -- Playwright locator queries resolve immediately (they are lazy
        references evaluated on demand).

        Returns:
            A tuple ``(locator, strategy_name)`` or ``(None, "none")``.
        """
        page: Page = self.driver.driver

        # Strategy 1: ID (skip dynamic IDs that contain trailing digits)
        if action.target_id:
            is_dynamic = bool(re.search(r"\d+$", action.target_id))
            if not is_dynamic:
                try:
                    locator = page.locator(f"#{action.target_id}")
                    if locator.count() > 0 and locator.first.is_visible():
                        return locator.first, "id"
                except Exception:
                    pass

        # Strategy 2: CSS selector
        if action.target_selector:
            try:
                locator = page.locator(action.target_selector)
                if locator.count() > 0 and locator.first.is_visible():
                    return locator.first, "css_selector"
            except Exception:
                pass

        # Strategy 3: XPath
        if action.target_xpath:
            try:
                locator = page.locator(f"xpath={action.target_xpath}")
                if locator.count() > 0 and locator.first.is_visible():
                    return locator.first, "xpath"
            except Exception:
                pass

        # Strategy 4: Stable parent ID + descendant text/tag search
        # When the full CSS selector fails (SPA re-renders change the tree),
        # find a stable ancestor by ID and search within it.
        stable_id = (
            self._extract_stable_id(action.target_selector)
            or self._extract_stable_id(action.target_xpath)
        )
        if stable_id and action.target_text:
            try:
                parent = page.locator(f"#{stable_id}")
                if parent.count() > 0:
                    target_text = action.target_text.strip()
                    # Search descendants by tag first, then any element
                    tags_to_try = (
                        [action.target_tag] if action.target_tag else []
                    ) + ["*"]
                    for tag in tags_to_try:
                        if tag == "*":
                            candidates = parent.locator("xpath=.//*")
                        else:
                            candidates = parent.locator(tag)
                        count = candidates.count()
                        for i in range(count):
                            el = candidates.nth(i)
                            try:
                                if el.is_visible():
                                    el_text = (el.text_content() or "").strip()
                                    if el_text.lower() == target_text.lower():
                                        return el, "parent_id_text"
                            except Exception:
                                continue
            except Exception:
                pass

        # Strategy 5: Tag + visible text match (exact)
        if action.target_text and action.target_tag:
            target_text = action.target_text.strip()
            try:
                candidates = page.locator(action.target_tag)
                count = candidates.count()
                for i in range(count):
                    el = candidates.nth(i)
                    try:
                        if el.is_visible():
                            el_text = (el.text_content() or "").strip()
                            if el_text.lower() == target_text.lower():
                                return el, "text_match"
                    except Exception:
                        continue
            except Exception:
                pass

        # Strategy 6: Broad text search across ALL visible elements
        # (last-resort DOM-wide search when tag-specific search fails)
        if action.target_text:
            target_text = action.target_text.strip()
            if target_text and len(target_text) >= 3:
                # Use XPath text() search for efficiency instead of iterating all elements
                try:
                    xpath_exact = f"xpath=//*[normalize-space(text())='{target_text}']"
                    locator = page.locator(xpath_exact)
                    count = locator.count()
                    for i in range(count):
                        el = locator.nth(i)
                        try:
                            if el.is_visible():
                                return el, "xpath_text_search"
                        except Exception:
                            continue
                except Exception:
                    pass

                # Fallback: contains-based search for partial text matches
                try:
                    xpath_contains = f"xpath=//*[contains(normalize-space(.), '{target_text}')]"
                    locator = page.locator(xpath_contains)
                    count = locator.count()
                    # Prefer the most specific (deepest / smallest) element
                    best = None
                    best_len = float("inf")
                    for i in range(count):
                        el = locator.nth(i)
                        try:
                            if el.is_visible():
                                ctext = (el.text_content() or "").strip()
                                if len(ctext) < best_len:
                                    best = el
                                    best_len = len(ctext)
                        except Exception:
                            continue
                    if best is not None:
                        return best, "xpath_contains_search"
                except Exception:
                    pass

        return None, "none"

    # ------------------------------------------------------------------
    # Timing
    # ------------------------------------------------------------------

    @staticmethod
    def _wait_between_actions(
        prev_action: RecordedAction,
        next_action: RecordedAction,
        speed: float,
    ) -> None:
        """Sleep between actions to approximate the original recording pace.

        Calculates the time delta between the two actions' timestamps and
        divides by *speed*.  The resulting delay is clamped to a maximum of
        10 seconds to avoid excessively long pauses.

        Args:
            prev_action: The action that just finished replaying.
            next_action: The action about to be replayed.
            speed: Playback speed multiplier.
        """
        try:
            t1 = datetime.fromisoformat(prev_action.timestamp)
            t2 = datetime.fromisoformat(next_action.timestamp)
            delta = (t2 - t1).total_seconds()
        except (ValueError, TypeError):
            delta = 0.5

        if delta <= 0:
            delta = 0.1

        delay = min(delta / speed, 10.0)
        time.sleep(delay)

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    @staticmethod
    def validate_session(session: RecordingSession) -> list[str]:
        """Pre-validate a recording session before replay.

        Checks for common issues that would cause replay failures, such as
        missing selectors, unknown action types, or empty sessions.

        Args:
            session: The ``RecordingSession`` to validate.

        Returns:
            A list of human-readable warning strings.  An empty list indicates
            no issues were detected.
        """
        warnings: list[str] = []

        if not session.actions:
            warnings.append("Session contains no actions.")
            return warnings

        element_action_types = {
            ActionType.CLICK,
            ActionType.INPUT,
            ActionType.SELECT,
            ActionType.HOVER,
            ActionType.ASSERT,
        }

        valid_types = {t for t in ActionType}

        for idx, action in enumerate(session.actions):
            prefix = f"Action {idx}"

            if action.action_type not in valid_types:
                warnings.append(f"{prefix}: Unknown action type '{action.action_type}'.")

            if action.action_type in element_action_types:
                has_locator = any([
                    action.target_id,
                    action.target_selector,
                    action.target_xpath,
                ])
                if not has_locator:
                    warnings.append(
                        f"{prefix} ({action.action_type.value}): No element locator "
                        f"(id, selector, or xpath) recorded."
                    )

            if action.action_type == ActionType.INPUT and not action.value:
                warnings.append(f"{prefix} (input): No input value recorded.")

            if action.action_type == ActionType.NAVIGATE:
                if not action.url and not action.value:
                    warnings.append(f"{prefix} (navigate): No URL recorded.")

            if not action.timestamp:
                warnings.append(f"{prefix}: Missing timestamp.")

        return warnings

    # ------------------------------------------------------------------
    # Result helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _success_result(action: RecordedAction, found_by: str = "") -> ActionResult:
        """Create a successful ``ActionResult``."""
        return ActionResult(
            action_index=0,
            action_type=action.action_type.value,
            status="success",
            element_found_by=found_by,
        )

    @staticmethod
    def _failed_result(
        action: RecordedAction,
        error_message: str,
        found_by: str = "",
    ) -> ActionResult:
        """Create a failed ``ActionResult``."""
        return ActionResult(
            action_index=0,
            action_type=action.action_type.value,
            status="failed",
            error_message=error_message,
            element_found_by=found_by,
        )
