"""Action recorder for capturing user interactions in the iDRAC web UI.

This module provides functionality to record user interactions (clicks, inputs,
navigation, etc.) in the Dell iDRAC browser interface. Recorded sessions can be
saved to disk and later replayed via the ActionReplayer.
"""

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path

from ..browser.driver import BrowserDriver
from ..config import AppConfig

logger = logging.getLogger(__name__)


class ActionType(Enum):
    """Types of user interactions that can be recorded."""

    CLICK = "click"
    INPUT = "input"
    SELECT = "select"
    NAVIGATE = "navigate"
    SCROLL = "scroll"
    WAIT = "wait"
    KEYBOARD = "keyboard"
    HOVER = "hover"
    SCREENSHOT = "screenshot"
    ASSERT = "assert"


@dataclass
class RecordedAction:
    """A single recorded user interaction.

    Captures comprehensive information about the target element, its location
    in the DOM, the action performed, and the page state at the time of the
    action.

    Attributes:
        action_type: The type of interaction (click, input, navigate, etc.).
        timestamp: ISO-format timestamp of when the action occurred.
        target_selector: CSS selector for the target element.
        target_xpath: XPath expression for the target element.
        target_id: The DOM id attribute of the target element.
        target_tag: The HTML tag name of the target element.
        target_text: Visible text content of the target element.
        target_classes: List of CSS class names on the target element.
        value: The value associated with the action (e.g., text typed into an input).
        coordinates: Screen coordinates where the action occurred (x, y).
        url: The page URL at the time of the action.
        page_title: The page title at the time of the action.
        screenshot_path: Path to a screenshot captured at the time of the action.
        dom_snapshot_path: Path to a DOM snapshot captured at the time of the action.
        metadata: Additional context or data associated with the action.
    """

    action_type: ActionType
    timestamp: str
    target_selector: str = ""
    target_xpath: str = ""
    target_id: str = ""
    target_tag: str = ""
    target_text: str = ""
    target_classes: list[str] = field(default_factory=list)
    value: str = ""
    coordinates: dict = field(default_factory=dict)
    url: str = ""
    page_title: str = ""
    screenshot_path: str = ""
    dom_snapshot_path: str = ""
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        """Serialize this action to a plain dictionary.

        Converts the ActionType enum to its string value so the result is
        JSON-serializable.
        """
        data = asdict(self)
        data["action_type"] = self.action_type.value
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "RecordedAction":
        """Deserialize a RecordedAction from a plain dictionary.

        Args:
            data: Dictionary with action fields. The ``action_type`` key should
                  be the string value of an ActionType enum member.
        """
        data = dict(data)
        data["action_type"] = ActionType(data["action_type"])
        return cls(**data)


@dataclass
class RecordingSession:
    """Container for a complete recording session.

    Holds all recorded actions along with metadata describing the session
    context (browser, screen size, iDRAC host, etc.).

    Attributes:
        name: Human-readable name for this recording session.
        start_time: ISO-format timestamp when the session started.
        end_time: ISO-format timestamp when the session ended.
        idrac_host: Hostname or IP of the iDRAC being automated.
        actions: Ordered list of recorded actions in this session.
        metadata: Additional session metadata (browser info, screen size, etc.).
    """

    name: str
    start_time: str
    end_time: str = ""
    idrac_host: str = ""
    actions: list[RecordedAction] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        """Serialize the entire session to a JSON-compatible dictionary."""
        return {
            "name": self.name,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "idrac_host": self.idrac_host,
            "actions": [action.to_dict() for action in self.actions],
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "RecordingSession":
        """Deserialize a RecordingSession from a plain dictionary."""
        actions = [RecordedAction.from_dict(a) for a in data.get("actions", [])]
        return cls(
            name=data["name"],
            start_time=data["start_time"],
            end_time=data.get("end_time", ""),
            idrac_host=data.get("idrac_host", ""),
            actions=actions,
            metadata=data.get("metadata", {}),
        )


# ---------------------------------------------------------------------------
# JavaScript snippet injected into the browser to capture DOM events
# ---------------------------------------------------------------------------
_JS_RECORDER = """
(function() {
    if (window.__idracRecorder) return;

    window.__idracRecorder = {
        actions: [],
        recording: true
    };

    function getSelector(el) {
        if (el.id) return '#' + el.id;
        if (!el.parentElement) return el.tagName.toLowerCase();
        var idx = Array.from(el.parentElement.children)
                       .filter(function(c){ return c.tagName === el.tagName; })
                       .indexOf(el) + 1;
        return getSelector(el.parentElement) + ' > ' +
               el.tagName.toLowerCase() + ':nth-of-type(' + idx + ')';
    }

    function getXPath(el) {
        if (el.id) return '//*[@id="' + el.id + '"]';
        if (el === document.body) return '/html/body';
        var idx = 0;
        var siblings = el.parentNode ? el.parentNode.childNodes : [];
        for (var i = 0; i < siblings.length; i++) {
            if (siblings[i] === el) {
                return getXPath(el.parentNode) + '/' +
                       el.tagName.toLowerCase() + '[' + (idx + 1) + ']';
            }
            if (siblings[i].nodeType === 1 && siblings[i].tagName === el.tagName) {
                idx++;
            }
        }
        return '';
    }

    function buildAction(type, el, extra) {
        var action = {
            action_type: type,
            timestamp: new Date().toISOString(),
            target_selector: el ? getSelector(el) : '',
            target_xpath: el ? getXPath(el) : '',
            target_id: el ? (el.id || '') : '',
            target_tag: el ? el.tagName.toLowerCase() : '',
            target_text: el ? (el.innerText || '').substring(0, 200) : '',
            target_classes: el ? Array.from(el.classList || []) : [],
            value: '',
            coordinates: {},
            url: window.location.href,
            page_title: document.title,
            metadata: {}
        };
        if (extra) {
            for (var k in extra) { action[k] = extra[k]; }
        }
        return action;
    }

    document.addEventListener('click', function(e) {
        if (!window.__idracRecorder.recording) return;
        window.__idracRecorder.actions.push(
            buildAction('click', e.target, {
                coordinates: {x: e.clientX, y: e.clientY}
            })
        );
    }, true);

    document.addEventListener('change', function(e) {
        if (!window.__idracRecorder.recording) return;
        var type = (e.target.tagName || '').toLowerCase() === 'select' ? 'select' : 'input';
        window.__idracRecorder.actions.push(
            buildAction(type, e.target, {value: e.target.value})
        );
    }, true);

    document.addEventListener('keydown', function(e) {
        if (!window.__idracRecorder.recording) return;
        if (['Enter', 'Escape', 'Tab'].indexOf(e.key) !== -1) {
            window.__idracRecorder.actions.push(
                buildAction('keyboard', e.target, {
                    value: e.key,
                    metadata: {ctrlKey: e.ctrlKey, altKey: e.altKey, shiftKey: e.shiftKey}
                })
            );
        }
    }, true);

    document.addEventListener('scroll', function() {
        if (!window.__idracRecorder.recording) return;
        window.__idracRecorder.actions.push(
            buildAction('scroll', null, {
                coordinates: {x: window.scrollX, y: window.scrollY}
            })
        );
    }, true);
})();
"""


class ActionRecorder:
    """Records user interactions in the iDRAC web UI.

    Injects a small JavaScript event listener into the browser page that
    captures clicks, inputs, selects, keyboard events, and scrolls. The
    recorder periodically polls the browser for new events, converts them
    to ``RecordedAction`` objects, and optionally takes screenshots and DOM
    snapshots for each action.

    Args:
        browser_driver: An active ``BrowserDriver`` instance controlling Chrome.
        config: Application configuration (``AppConfig``). Relevant settings
                include ``recording.output_dir``, ``recording.capture_screenshots``,
                ``recording.capture_dom``, and ``idrac.host``.
    """

    def __init__(self, browser_driver: BrowserDriver, config: AppConfig) -> None:
        self.driver = browser_driver
        self.config = config
        self.recording_active: bool = False
        self.current_session: RecordingSession | None = None
        self._session_dir: Path | None = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def start_recording(self, name: str) -> None:
        """Begin a new recording session.

        Creates an output directory for the session artifacts (screenshots,
        DOM snapshots, final JSON), injects the JavaScript recorder into the
        current page, and marks recording as active.

        Args:
            name: A human-readable name for this recording session. Used as
                  the subdirectory name under the recordings output directory.
        """
        output_root = Path(self.config.recording.output_dir)
        timestamp_slug = datetime.now().strftime("%Y%m%d_%H%M%S")
        self._session_dir = output_root / f"{name}_{timestamp_slug}"
        self._session_dir.mkdir(parents=True, exist_ok=True)

        # Inject the JS event recorder into the page
        self.driver.execute_script(_JS_RECORDER)

        start_time = datetime.now().isoformat()
        current_url = self.driver.get_current_url()
        idrac_host = self.config.idrac.host

        self.current_session = RecordingSession(
            name=name,
            start_time=start_time,
            idrac_host=idrac_host,
            metadata={
                "browser": self.driver.get_browser_info(),
                "screen_size": self.driver.get_window_size(),
                "initial_url": current_url,
            },
        )

        self.recording_active = True
        logger.info("Recording started: %s (dir=%s)", name, self._session_dir)

    def stop_recording(self) -> RecordingSession:
        """Stop the current recording session and return the result.

        Performs a final poll to collect any remaining actions from the
        browser, marks the session end time, and deactivates recording.

        Returns:
            The completed ``RecordingSession`` containing all captured actions.

        Raises:
            RuntimeError: If no recording session is currently active.
        """
        if not self.recording_active or self.current_session is None:
            raise RuntimeError("No active recording session to stop.")

        # Final poll to collect any remaining events
        self.poll_actions()

        # Stop the JS-side recorder
        self.driver.execute_script(
            "if (window.__idracRecorder) window.__idracRecorder.recording = false;"
        )

        self.current_session.end_time = datetime.now().isoformat()
        self.recording_active = False

        session = self.current_session
        logger.info(
            "Recording stopped: %s (%d actions captured)",
            session.name,
            len(session.actions),
        )
        return session

    def poll_actions(self) -> list[RecordedAction]:
        """Collect new actions from the browser's JavaScript recorder.

        Retrieves any events accumulated in the browser since the last poll,
        converts them to ``RecordedAction`` objects, and appends them to the
        current session. Optionally captures a screenshot and/or DOM snapshot
        for each new action.

        When a click on a file input element is detected and ``PLUGIN_PATH``
        is configured, the path is automatically sent to the input element
        via ``set_input_files()`` so the user does not need to interact with
        the native OS file dialog. Recording continues normally afterwards.

        This method is safe to call repeatedly (e.g., from a polling loop) and
        clears the browser-side action buffer after each collection so that
        events are not duplicated.

        Returns:
            List of newly collected ``RecordedAction`` objects (may be empty).
        """
        if not self.recording_active or self.current_session is None:
            return []

        # Pull raw events from the browser and clear the JS buffer
        raw_actions = self.driver.execute_script(
            "if (!window.__idracRecorder) return [];"
            "var a = window.__idracRecorder.actions.slice();"
            "window.__idracRecorder.actions = [];"
            "return a;"
        )

        if not raw_actions:
            return []

        capture_screenshots = self.config.recording.capture_screenshots
        capture_dom = self.config.recording.capture_dom

        new_actions: list[RecordedAction] = []
        for raw in raw_actions:
            action_index = len(self.current_session.actions)

            # Convert the raw JS object into a RecordedAction
            try:
                action_type = ActionType(raw.get("action_type", "click"))
            except ValueError:
                logger.warning("Unknown action type '%s', skipping.", raw.get("action_type"))
                continue

            action = RecordedAction(
                action_type=action_type,
                timestamp=raw.get("timestamp", datetime.now().isoformat()),
                target_selector=raw.get("target_selector", ""),
                target_xpath=raw.get("target_xpath", ""),
                target_id=raw.get("target_id", ""),
                target_tag=raw.get("target_tag", ""),
                target_text=raw.get("target_text", ""),
                target_classes=raw.get("target_classes", []),
                value=raw.get("value", ""),
                coordinates=raw.get("coordinates", {}),
                url=raw.get("url", ""),
                page_title=raw.get("page_title", ""),
                metadata=raw.get("metadata", {}),
            )

            # Auto-fill file inputs with PLUGIN_PATH during recording
            if action_type == ActionType.CLICK:
                self._auto_fill_file_input(action)

            # Optional artifacts
            if capture_screenshots:
                action.screenshot_path = self._capture_screenshot(action_index)
            if capture_dom:
                action.dom_snapshot_path = self._capture_dom_snapshot(action_index)

            self.current_session.actions.append(action)
            new_actions.append(action)

        logger.debug("Polled %d new actions from browser.", len(raw_actions))
        return new_actions

    def _auto_fill_file_input(self, action: RecordedAction) -> None:
        """Auto-populate a file input element with ``PLUGIN_PATH`` if configured.

        Called during recording when a click action is detected. If the
        target element is a file-related ``<input>`` on a firmware/plugin
        page, the configured plugin path is sent to the element via
        ``set_input_files()`` so the user can continue recording subsequent
        steps without interacting with the native file dialog.
        """
        plugin_path = getattr(self.config, "plugin", None) and self.config.plugin.path
        if not plugin_path:
            return

        # Only handle <input> clicks on update/plugin pages
        if action.target_tag != "input":
            return

        url = action.url or ""
        if not any(kw in url for kw in ("manual-update", "system-update", "firmware", "plugin")):
            return

        # Skip if the input already has text/value (e.g. username/password fields)
        if action.target_text or action.value:
            return

        try:
            locator = None

            # Try to find the element by ID first, then CSS selector
            if action.target_id:
                try:
                    locator = self.driver.driver.locator(f"#{action.target_id}")
                    locator.wait_for(timeout=2000)
                except Exception:
                    locator = None
            if locator is None and action.target_selector:
                try:
                    locator = self.driver.driver.locator(action.target_selector)
                    locator.wait_for(timeout=2000)
                except Exception:
                    locator = None

            if locator is None:
                return

            # Check if it's a file-type or text-type input
            input_type = (locator.get_attribute("type") or "").lower()
            if input_type not in ("file", "text", ""):
                return

            if input_type == "file":
                locator.set_input_files(plugin_path)
            else:
                locator.fill(plugin_path)

            logger.info("Auto-filled file input with plugin path: %s", plugin_path)
        except Exception:
            logger.debug("Failed to auto-fill file input.", exc_info=True)

    # ------------------------------------------------------------------
    # Artifact capture helpers
    # ------------------------------------------------------------------

    def _capture_screenshot(self, action_index: int) -> str:
        """Take a screenshot and save it to the session directory.

        Args:
            action_index: Zero-based index of the action, used in the filename.

        Returns:
            Relative path (from the session directory) to the saved PNG file,
            or an empty string if the screenshot could not be captured.
        """
        if self._session_dir is None:
            return ""

        screenshots_dir = self._session_dir / "screenshots"
        screenshots_dir.mkdir(parents=True, exist_ok=True)
        filename = f"action_{action_index:04d}.png"
        filepath = screenshots_dir / filename

        try:
            self.driver.take_screenshot(str(filepath))
            return str(filepath)
        except Exception:
            logger.warning("Failed to capture screenshot for action %d.", action_index, exc_info=True)
            return ""

    def _capture_dom_snapshot(self, action_index: int) -> str:
        """Capture the current DOM state and save it as a JSON file.

        Args:
            action_index: Zero-based index of the action, used in the filename.

        Returns:
            Relative path (from the session directory) to the saved JSON file,
            or an empty string if the snapshot could not be captured.
        """
        if self._session_dir is None:
            return ""

        dom_dir = self._session_dir / "dom_snapshots"
        dom_dir.mkdir(parents=True, exist_ok=True)
        filename = f"action_{action_index:04d}.json"
        filepath = dom_dir / filename

        try:
            dom_html = self.driver.execute_script("return document.documentElement.outerHTML;")
            snapshot = {
                "action_index": action_index,
                "timestamp": datetime.now().isoformat(),
                "url": self.driver.get_current_url(),
                "html": dom_html,
            }
            filepath.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
            return str(filepath)
        except Exception:
            logger.warning("Failed to capture DOM snapshot for action %d.", action_index, exc_info=True)
            return ""

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    @staticmethod
    def save_recording(session: RecordingSession, filepath: str | Path) -> None:
        """Save a recording session to a JSON file on disk.

        Args:
            session: The ``RecordingSession`` to persist.
            filepath: Destination path for the JSON file. Parent directories
                      are created automatically if they do not exist.
        """
        filepath = Path(filepath)
        filepath.parent.mkdir(parents=True, exist_ok=True)
        filepath.write_text(json.dumps(session.to_dict(), indent=2), encoding="utf-8")
        logger.info("Recording saved to %s", filepath)

    @staticmethod
    def load_recording(filepath: str | Path) -> RecordingSession:
        """Load a recording session from a JSON file.

        Args:
            filepath: Path to the JSON file previously saved by
                      ``save_recording``.

        Returns:
            The deserialized ``RecordingSession``.
        """
        filepath = Path(filepath)
        data = json.loads(filepath.read_text(encoding="utf-8"))
        session = RecordingSession.from_dict(data)
        logger.info(
            "Recording loaded from %s (%d actions)", filepath, len(session.actions)
        )
        return session
