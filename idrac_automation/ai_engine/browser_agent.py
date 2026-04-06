"""Core multi-turn LLM browser agent for exploratory iDRAC automation.

This module implements a goal-driven agent that uses OpenAI-compatible LLMs
to drive Playwright MCP, interpreting accessibility-tree snapshots to decide
which UI actions to take in the Dell iDRAC web console.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import httpx
from openai import OpenAI

from idrac_automation.ai_engine.action_analyzer import IDRAC_SYSTEM_PROMPT
from idrac_automation.browser.mcp_driver import MCPBrowserDriver
from idrac_automation.config import AppConfig
from idrac_automation.recorder.action_recorder import (
    ActionType,
    RecordedAction,
    RecordingSession,
)
from idrac_automation.utils.logger import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Destructive-action keywords used to gate confirmation prompts
# ---------------------------------------------------------------------------
DESTRUCTIVE_KEYWORDS: list[str] = [
    "reboot",
    "reset",
    "shutdown",
    "power off",
    "power cycle",
    "format disk",
    "delete",
    "remove",
    "erase",
    "factory default",
    "factory reset",
    "clear log",
    "wipe",
    "firmware update",
    "flash firmware",
    "initialize raid",
    "destroy",
]

# ---------------------------------------------------------------------------
# JavaScript to extract real DOM metadata from an element.
# Passed the element directly via MCP's browser_evaluate(ref=...) so
# we get the exact DOM node the AI interacted with — no guesswork.
# ---------------------------------------------------------------------------
_DOM_METADATA_JS = """(el) => {
    if (!el) return JSON.stringify(null);

    function getSelector(e) {
        if (!e || e === document.body || e === document.documentElement) return '';
        if (e.id) return '#' + e.id;
        if (!e.parentElement) return e.tagName.toLowerCase();
        var idx = Array.from(e.parentElement.children)
                       .filter(c => c.tagName === e.tagName)
                       .indexOf(e) + 1;
        var parent = getSelector(e.parentElement);
        var seg = e.tagName.toLowerCase() + ':nth-of-type(' + idx + ')';
        return parent ? parent + ' > ' + seg : seg;
    }

    function getXPath(e) {
        if (!e) return '';
        if (e.id) return '//*[@id=\"' + e.id + '\"]';
        if (e === document.body) return '/html/body';
        var idx = 0;
        var siblings = e.parentNode ? e.parentNode.childNodes : [];
        for (var i = 0; i < siblings.length; i++) {
            if (siblings[i] === e) {
                return getXPath(e.parentNode) + '/' +
                       e.tagName.toLowerCase() + '[' + (idx + 1) + ']';
            }
            if (siblings[i].nodeType === 1 && siblings[i].tagName === e.tagName) {
                idx++;
            }
        }
        return '';
    }

    var text = '';
    if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT') {
        text = '';
    } else {
        text = (el.innerText || el.textContent || '').trim().substring(0, 200);
    }

    return JSON.stringify({
        selector: getSelector(el),
        id: el.id || '',
        xpath: getXPath(el),
        tag: el.tagName.toLowerCase(),
        classes: Array.from(el.classList || []),
        text: text,
        aria_label: el.getAttribute('aria-label') || '',
        name_attr: el.getAttribute('name') || '',
        placeholder: el.getAttribute('placeholder') || '',
        role: el.getAttribute('role') || '',
        type: el.getAttribute('type') || '',
        data_testid: el.getAttribute('data-testid') || el.getAttribute('data-test') || ''
    });
}"""

# ---------------------------------------------------------------------------
# Agent-specific system prompt (prepended with iDRAC domain knowledge)
# ---------------------------------------------------------------------------
_AGENT_SYSTEM_PROMPT = f"""{IDRAC_SYSTEM_PROMPT}

--- BROWSER AGENT INSTRUCTIONS ---

You are controlling a web browser via accessibility-tree snapshots.
Each interactive element in the snapshot has a [ref=eXX] identifier you can
use to target it for click, type, hover, etc.

**Response format — respond with ONLY a JSON object:**

{{
  "action": "click|type|navigate|select_option|press_key|hover|wait|file_upload|screenshot|done",
  "ref": "e12",
  "text": "value to type (for type action)",
  "url": "https://... (for navigate action)",
  "value": "option value (for select_option) or seconds (for wait)",
  "key": "Enter (for press_key action)",
  "paths": ["/path/to/file (for file_upload)"],
  "reasoning": "Brief explanation of why you chose this action"
}}

**Rules:**
- Use "done" ONLY when the goal is fully accomplished and you can see the
  result on the current page. If the goal asks you to "check" or "find"
  something, you must navigate to the page that shows the information and
  confirm it is visible in the snapshot before saying done.
- Do NOT say "done" right after login — login is just a prerequisite. Navigate
  to the relevant page and verify the requested information is visible.
- Only include the fields relevant to the chosen action (always include "action" and "reasoning").
- Use element refs exactly as shown in the snapshot (e.g. "e5", "e42").
- If a page is loading or unchanged, use {{"action": "wait", "value": "2", "reasoning": "..."}}.
- If you are stuck, try a different approach — do NOT repeat the same failing action.
- For login: type the username, then type the password, then click the submit button.
- When navigating menus, click the parent menu item first, wait for the submenu, then click the child.
- After any action that triggers navigation, take a fresh look at the new snapshot before acting.
"""


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------
@dataclass
class AgentAction:
    """A single action decided by the LLM browser agent."""

    step_number: int
    action_type: str  # navigate, click, type, select_option, press_key,
    #                   hover, wait, file_upload, screenshot, done
    ref: str = ""
    url: str = ""
    text: str = ""
    value: str = ""
    key: str = ""
    paths: list[str] = field(default_factory=list)
    element_description: str = ""
    element_role: str = ""
    element_name: str = ""
    llm_reasoning: str = ""
    snapshot_before: str = ""
    snapshot_after: str = ""
    page_url: str = ""
    timestamp: str = ""
    success: bool = True
    error_message: str = ""
    # Real DOM metadata captured post-action via JavaScript injection.
    # These provide deterministic selectors for workflow replay.
    dom_selector: str = ""
    dom_id: str = ""
    dom_xpath: str = ""
    dom_tag: str = ""
    dom_classes: list[str] = field(default_factory=list)
    dom_text: str = ""
    dom_aria_label: str = ""
    dom_name_attr: str = ""
    dom_placeholder: str = ""
    dom_role: str = ""
    dom_type: str = ""
    dom_data_testid: str = ""


@dataclass
class AgentSession:
    """Complete LLM agent session."""

    name: str
    goal: str
    idrac_host: str
    start_time: str
    end_time: str = ""
    actions: list[AgentAction] = field(default_factory=list)
    status: str = ""  # completed, failed, max_steps_reached, stuck
    total_steps: int = 0
    model: str = ""
    final_summary: str = ""
    metadata: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# BrowserAgent
# ---------------------------------------------------------------------------
class BrowserAgent:
    """Multi-turn LLM agent that drives a browser via Playwright MCP.

    The agent repeatedly: takes a snapshot of the page, asks the LLM what to
    do next, executes the chosen action, and loops until the goal is met, a
    step limit is reached, or the agent detects it is stuck.
    """

    def __init__(self, mcp_driver: MCPBrowserDriver, config: AppConfig) -> None:
        self._driver = mcp_driver
        self._config = config
        self._settings = config.agent
        self._model = config.ai.model

        # Build OpenAI client (mirrors pattern used by ActionAnalyzer et al.)
        client_kwargs: dict = {"api_key": config.ai.openai_api_key or "not-needed"}
        base_url = getattr(config.ai, "base_url", None)
        if base_url:
            client_kwargs["base_url"] = base_url
            client_kwargs["http_client"] = httpx.Client(verify=False)
        self._client = OpenAI(**client_kwargs)

        self._messages: list[dict] = []

        logger.info(
            "BrowserAgent initialised  model=%s  max_steps=%d  window=%d",
            self._model,
            self._settings.max_steps,
            self._settings.sliding_window_size,
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def run(
        self,
        goal: str,
        start_url: str,
        login_first: bool = True,
        username: str = "",
        password: str = "",
    ) -> AgentSession:
        """Execute the agent loop until the goal is achieved or limits are hit.

        Parameters
        ----------
        goal:
            Natural-language description of what the agent should accomplish.
        start_url:
            The URL to open before starting (typically the iDRAC login page).
        login_first:
            If ``True``, the agent is instructed to log in before pursuing the
            main goal.
        username / password:
            Credentials injected into the goal prompt when *login_first* is set.

        Returns
        -------
        AgentSession
            A structured record of every action taken and the final outcome.
        """
        session = AgentSession(
            name=f"agent_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}",
            goal=goal,
            idrac_host=self._config.idrac.host,
            start_time=datetime.now(timezone.utc).isoformat(),
            model=self._model,
        )

        # Augment the goal with login instructions when requested
        effective_goal = goal
        if login_first and username:
            effective_goal = (
                f"First, log in to iDRAC using username '{username}' and "
                f"password '{password}'. After login, {goal}"
            )

        logger.info("Agent run started  goal=%s  url=%s", effective_goal, start_url)

        actions: list[AgentAction] = []
        snapshots: list[str] = []

        try:
            # 1. Navigate to the starting URL
            logger.info("Navigating to %s", start_url)
            self._driver.navigate(start_url)
            time.sleep(2)  # allow initial page load

            # 2. Capture initial snapshot
            current_snapshot = self._take_snapshot()
            snapshots.append(current_snapshot)

            # 3. Agent loop
            for step in range(1, self._settings.max_steps + 1):
                logger.info("--- Step %d / %d ---", step, self._settings.max_steps)

                # a. Build LLM messages
                messages = self._build_messages(
                    effective_goal, current_snapshot, actions
                )

                # b. Call LLM
                llm_response = self._call_llm(messages)
                logger.debug("LLM response: %s", llm_response[:500])

                # c. Parse the action
                action = self._parse_action(llm_response, current_snapshot)
                action.step_number = step
                action.snapshot_before = current_snapshot[
                    : self._settings.max_snapshot_chars
                ]
                action.timestamp = datetime.now(timezone.utc).isoformat()

                # d. Destructive-action gate
                if (
                    self._settings.require_confirmation
                    and self._is_destructive(action, current_snapshot)
                ):
                    if not self._confirm_action(action):
                        action.success = False
                        action.error_message = "User declined destructive action"
                        actions.append(action)
                        logger.warning("User declined action at step %d", step)
                        continue

                # e. Check for "done"
                if action.action_type == "done":
                    action.success = True
                    actions.append(action)
                    session.status = "completed"
                    logger.info("Agent signalled done at step %d", step)
                    break

                # f. Execute the action
                try:
                    new_snapshot = self._execute_action(action)
                    action.success = True
                except Exception as exc:  # noqa: BLE001
                    logger.error("Action failed at step %d: %s", step, exc)
                    action.success = False
                    action.error_message = str(exc)
                    # Take a fresh snapshot so the LLM can recover
                    new_snapshot = self._take_snapshot()

                action.snapshot_after = new_snapshot[
                    : self._settings.max_snapshot_chars
                ]
                actions.append(action)
                current_snapshot = new_snapshot
                snapshots.append(current_snapshot)

                # g. Stuck detection
                if self._detect_stuck(snapshots):
                    logger.warning("Agent appears stuck — last %d snapshots identical",
                                   self._settings.stuck_threshold)
                    session.status = "stuck"
                    break
            else:
                # Exhausted max_steps without finishing
                session.status = "max_steps_reached"
                logger.warning("Agent hit max_steps (%d)", self._settings.max_steps)

        except Exception as exc:  # noqa: BLE001
            logger.exception("Agent run failed with exception: %s", exc)
            session.status = "failed"
            session.metadata["error"] = str(exc)

        # 4. Ask LLM for a final summary
        session.actions = actions
        session.total_steps = len(actions)
        session.final_summary = self._generate_summary(effective_goal, actions)
        session.end_time = datetime.now(timezone.utc).isoformat()

        if not session.status:
            session.status = "completed"

        logger.info(
            "Agent run finished  status=%s  steps=%d",
            session.status,
            session.total_steps,
        )
        return session

    # ------------------------------------------------------------------
    # Message construction
    # ------------------------------------------------------------------
    def _build_messages(
        self,
        goal: str,
        current_snapshot: str,
        action_history: list[AgentAction],
    ) -> list[dict]:
        """Build the LLM conversation with a sliding window over history.

        Layout
        ------
        1. System message  (always present)
        2. First user message — the goal  (always present)
        3. Older turns (outside window) — compressed one-liner summaries
        4. Recent turns (inside window) — full snapshots + actions
        5. Current turn — latest snapshot + "What should I do next?"
        """
        window = self._settings.sliding_window_size
        max_chars = self._settings.max_snapshot_chars
        messages: list[dict] = []

        # --- system ---
        messages.append({"role": "system", "content": _AGENT_SYSTEM_PROMPT})

        # --- goal ---
        messages.append({
            "role": "user",
            "content": f"**Goal:** {goal}",
        })

        # --- history turns ---
        if action_history:
            boundary = max(0, len(action_history) - window)

            # Older turns → compressed
            if boundary > 0:
                summaries: list[str] = []
                for a in action_history[:boundary]:
                    desc = a.element_description or a.ref
                    summaries.append(
                        f"Step {a.step_number}: {a.action_type} "
                        f"'{desc}' [ref={a.ref}]"
                        + (f" — {a.llm_reasoning}" if a.llm_reasoning else "")
                        + (" (FAILED)" if not a.success else "")
                    )
                messages.append({
                    "role": "assistant",
                    "content": (
                        "Earlier actions summary:\n" + "\n".join(summaries)
                    ),
                })

            # Recent turns → full detail
            for a in action_history[boundary:]:
                # Assistant turn: the action taken
                action_json = {
                    "action": a.action_type,
                    "ref": a.ref,
                    "reasoning": a.llm_reasoning,
                }
                if a.text:
                    action_json["text"] = a.text
                if a.url:
                    action_json["url"] = a.url
                if a.value:
                    action_json["value"] = a.value
                if a.key:
                    action_json["key"] = a.key
                messages.append({
                    "role": "assistant",
                    "content": json.dumps(action_json),
                })

                # User turn: result + snapshot after the action
                result_note = "Action succeeded." if a.success else (
                    f"Action FAILED: {a.error_message}"
                )
                snap_text = (a.snapshot_after or a.snapshot_before or "")[:max_chars]
                messages.append({
                    "role": "user",
                    "content": (
                        f"{result_note}\n\n"
                        f"Page snapshot after step {a.step_number}:\n```\n"
                        f"{snap_text}\n```"
                    ),
                })

        # --- current turn ---
        truncated = current_snapshot[:max_chars]
        messages.append({
            "role": "user",
            "content": (
                f"Current page snapshot:\n```\n{truncated}\n```\n\n"
                "What should I do next to achieve the goal? "
                "Respond with a JSON action object."
            ),
        })

        return messages

    # ------------------------------------------------------------------
    # LLM interaction
    # ------------------------------------------------------------------
    def _call_llm(self, messages: list[dict]) -> str:
        """Send messages to the LLM and return the text response."""
        try:
            response = self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                temperature=self._config.ai.temperature,
            )
            content = response.choices[0].message.content or ""
            return content.strip()
        except Exception:
            logger.exception("LLM call failed")
            raise

    def _generate_summary(
        self, goal: str, actions: list[AgentAction]
    ) -> str:
        """Ask the LLM for a concise summary of the completed session."""
        if not actions:
            return "No actions were taken."

        action_lines = []
        for a in actions:
            status = "OK" if a.success else f"FAIL({a.error_message})"
            desc = a.element_description or a.ref or ""
            line = (
                f"  Step {a.step_number}: {a.action_type} "
                f"'{desc}' [{status}]"
            )
            if a.llm_reasoning:
                line += f" — {a.llm_reasoning}"
            action_lines.append(line)

        prompt = (
            f"Goal: {goal}\n\n"
            f"Actions taken:\n" + "\n".join(action_lines) + "\n\n"
            "Provide a concise 2-4 sentence summary of what was accomplished, "
            "whether the goal was met, and any issues encountered."
        )

        try:
            resp = self._client.chat.completions.create(
                model=self._model,
                messages=[
                    {"role": "system", "content": "You are a concise technical summariser."},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.3,
            )
            return (resp.choices[0].message.content or "").strip()
        except Exception:
            logger.warning("Summary generation failed; returning fallback")
            return f"Completed {len(actions)} steps towards: {goal}"

    # ------------------------------------------------------------------
    # Action execution
    # ------------------------------------------------------------------
    def _execute_action(self, action: AgentAction) -> str:
        """Execute a single action via the MCP driver and return a new snapshot.

        Raises on MCP/driver errors so the caller can mark the action as failed.
        """
        atype = action.action_type
        logger.info(
            "Executing  step=%d  action=%s  ref=%s  text=%s",
            action.step_number,
            atype,
            action.ref,
            action.text[:60] if action.text else "",
        )

        if atype == "click":
            self._capture_dom_metadata(action)
            self._driver.click(action.ref)
        elif atype == "type":
            self._capture_dom_metadata(action)
            self._driver.type(action.ref, action.text)
        elif atype == "navigate":
            self._driver.navigate(action.url)
        elif atype == "select_option":
            self._capture_dom_metadata(action)
            self._driver.select_option(action.ref, action.value)
        elif atype == "press_key":
            self._driver.press_key(action.key)
        elif atype == "hover":
            self._capture_dom_metadata(action)
            self._driver.hover(action.ref)
        elif atype == "wait":
            seconds = float(action.value) if action.value else 2.0
            self._driver.wait(seconds)
        elif atype == "file_upload":
            self._driver.file_upload(action.paths)
        elif atype == "screenshot":
            self._driver.screenshot()
        elif atype == "done":
            pass  # no-op; handled by caller
        else:
            raise ValueError(f"Unknown action type: {atype}")

        # Small delay for the page to react, then snapshot
        # Longer delay after wait/click actions — iDRAC pages can be slow
        delay = 2.0 if atype in ("wait", "click") else 0.5
        time.sleep(delay)
        return self._take_snapshot()

    def _capture_dom_metadata(self, action: AgentAction) -> None:
        """Capture real DOM selectors for the element the AI is about to act on.

        Called **before** executing the action so the MCP ref is still valid.
        Uses MCP's ``browser_evaluate(ref=...)`` to pass the exact DOM
        element to a JS function that extracts id, selector, xpath, etc.
        The extracted metadata is written directly onto *action*.
        """
        if not action.ref:
            return

        try:
            raw = self._driver.evaluate(_DOM_METADATA_JS, ref=action.ref)
            if not raw:
                return
            # The MCP response may include markdown around the JSON.
            # Extract the first JSON object string from the result.
            json_str = _extract_json_from_evaluate(raw)
            if not json_str:
                return
            data = json.loads(json_str)
            if not isinstance(data, dict):
                logger.debug("DOM metadata: unexpected type %s", type(data))
                return
            action.dom_selector = data.get("selector", "")
            action.dom_id = data.get("id", "")
            action.dom_xpath = data.get("xpath", "")
            action.dom_tag = data.get("tag", "")
            action.dom_classes = data.get("classes", [])
            action.dom_text = data.get("text", "")
            action.dom_aria_label = data.get("aria_label", "")
            action.dom_name_attr = data.get("name_attr", "")
            action.dom_placeholder = data.get("placeholder", "")
            action.dom_role = data.get("role", "")
            action.dom_type = data.get("type", "")
            action.dom_data_testid = data.get("data_testid", "")
            if action.dom_selector:
                logger.info(
                    "Captured DOM selector for step %d: %s",
                    action.step_number,
                    action.dom_selector,
                )
        except Exception as exc:
            logger.warning(
                "DOM metadata capture failed for step %d (non-fatal): %s",
                action.step_number, exc,
            )

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------
    def _parse_action(self, llm_response: str, snapshot: str) -> AgentAction:
        """Parse the LLM's JSON response into an AgentAction."""
        data = _parse_json_response(llm_response)

        action = AgentAction(
            step_number=0,  # filled by caller
            action_type=data.get("action", "wait"),
            ref=str(data.get("ref", "")),
            url=data.get("url", ""),
            text=data.get("text", ""),
            value=str(data.get("value", "")),
            key=data.get("key", ""),
            paths=data.get("paths", []),
            llm_reasoning=data.get("reasoning", ""),
        )

        # Enrich with element metadata extracted from the snapshot
        if action.ref:
            desc, role, name = _extract_element_info(action.ref, snapshot)
            action.element_description = desc
            action.element_role = role
            action.element_name = name

        return action

    # ------------------------------------------------------------------
    # Safety helpers
    # ------------------------------------------------------------------
    def _is_destructive(self, action: AgentAction, snapshot: str) -> bool:
        """Return ``True`` if the action targets something potentially destructive."""
        haystack = " ".join([
            action.element_description,
            action.element_name,
            action.llm_reasoning,
            action.text,
        ]).lower()
        return any(kw in haystack for kw in DESTRUCTIVE_KEYWORDS)

    @staticmethod
    def _confirm_action(action: AgentAction) -> bool:
        """Prompt the operator to approve a destructive action.

        Falls back to *deny* if stdin is unavailable (e.g. in CI).
        """
        print(
            f"\n{'=' * 60}\n"
            f"DESTRUCTIVE ACTION — confirmation required\n"
            f"  Step:    {action.step_number}\n"
            f"  Action:  {action.action_type} {action.ref}\n"
            f"  Element: {action.element_description}\n"
            f"  Reason:  {action.llm_reasoning}\n"
            f"{'=' * 60}"
        )
        try:
            answer = input("Allow this action? [y/N] ").strip().lower()
            return answer in ("y", "yes")
        except (EOFError, KeyboardInterrupt):
            return False

    # ------------------------------------------------------------------
    # Stuck detection
    # ------------------------------------------------------------------
    def _detect_stuck(self, snapshots: list[str]) -> bool:
        """Return ``True`` if the last *stuck_threshold* snapshots are identical."""
        n = self._settings.stuck_threshold
        if len(snapshots) < n:
            return False
        recent = snapshots[-n:]
        hashes = [hashlib.md5(s.encode()).hexdigest() for s in recent]  # noqa: S324
        return len(set(hashes)) == 1

    # ------------------------------------------------------------------
    # Snapshot helper
    # ------------------------------------------------------------------
    def _take_snapshot(self) -> str:
        """Retrieve the current accessibility-tree snapshot from the driver."""
        try:
            snap = self._driver.snapshot()
            logger.debug("Snapshot length: %d chars", len(snap))
            return snap
        except Exception:
            logger.exception("Failed to take snapshot")
            return ""


# ======================================================================
# Module-level helpers
# ======================================================================

def _parse_json_response(text: str, fallback: Optional[dict] = None) -> dict:
    """Strip markdown code fences and parse a JSON object.

    Mirrors the pattern used in ``ActionAnalyzer._parse_json_response``.
    """
    if fallback is None:
        fallback = {"action": "wait", "value": "2", "reasoning": "Failed to parse LLM response"}

    cleaned = text.strip()
    # Strip ```json ... ``` or ``` ... ```
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    cleaned = cleaned.strip()

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # Attempt to find the first JSON object in the text
        match = re.search(r"\{[\s\S]*\}", cleaned)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass
        logger.warning("Could not parse LLM response as JSON: %s", cleaned[:200])
        return fallback


def _extract_json_from_evaluate(text: str) -> Optional[str]:
    """Extract a JSON string from an MCP ``browser_evaluate`` response.

    The response typically looks like::

        ### Result
        "{\"tag\":\"input\",\"id\":\"clr-form-control-1\",...}"
        ### Ran Playwright code
        ```js
        ...
        ```

    The value after ``### Result`` is a JSON-encoded string (the JS return
    value serialised by the MCP server), so we need two rounds of JSON
    decoding: once to unwrap the outer quotes, once to parse the object.
    """
    if not text:
        return None

    # Strategy 1: extract the value between ### Result and ### Ran,
    # then json.loads to unwrap the outer quoting.
    m = re.search(r"### Result\n(.*?)(?:\n### |\Z)", text, re.DOTALL)
    if m:
        content = m.group(1).strip()
        try:
            # Unwrap outer JSON string encoding
            inner = json.loads(content)
            if isinstance(inner, str):
                # Verify it's valid JSON
                json.loads(inner)
                return inner
        except (json.JSONDecodeError, TypeError):
            pass

    # Strategy 2: find a raw JSON object anywhere in the text
    m = re.search(r"\{[^{}]*\}", text)
    if m:
        try:
            json.loads(m.group(0))
            return m.group(0)
        except json.JSONDecodeError:
            pass

    return None


def _extract_element_info(
    ref: str, snapshot: str
) -> tuple[str, str, str]:
    """Extract element description, ARIA role, and accessible name from a snapshot.

    Snapshot lines typically look like::

        link "Dashboard" [ref=e5]
        textbox "Username" [ref=e12]
        button "Submit" [ref=e20]

    Returns
    -------
    (description, role, name)
        e.g. ``('textbox "Username"', 'textbox', 'Username')``
    """
    if not ref:
        return ("", "", "")

    # Normalise ref to just the id (strip leading 'e' for the regex)
    ref_pattern = re.escape(ref)
    pattern = rf'^(.*?)\[ref={ref_pattern}\]'

    for line in snapshot.splitlines():
        match = re.search(pattern, line)
        if match:
            description = match.group(1).strip()
            # Parse 'role "name"'
            role_match = re.match(r'^(\w+)\s*"([^"]*)"', description)
            if role_match:
                return (description, role_match.group(1), role_match.group(2))
            # Role without quoted name
            role_match2 = re.match(r'^(\w+)', description)
            if role_match2:
                return (description, role_match2.group(1), "")
            return (description, "", "")

    return ("", "", "")


# ======================================================================
# Conversion utilities
# ======================================================================

# Mapping from agent action types to RecordedAction ActionType enum
_ACTION_TYPE_MAP: dict[str, ActionType] = {
    "click": ActionType.CLICK,
    "type": ActionType.INPUT,
    "navigate": ActionType.NAVIGATE,
    "select_option": ActionType.SELECT,
    "press_key": ActionType.KEYBOARD,
    "hover": ActionType.HOVER,
    "wait": ActionType.WAIT,
    "screenshot": ActionType.SCREENSHOT,
    "scroll": ActionType.SCROLL,
    "done": ActionType.ASSERT,  # closest semantic match
    "file_upload": ActionType.CLICK,  # no direct equivalent
}

# Best-effort mapping from ARIA roles to HTML tags
_ROLE_TAG_MAP: dict[str, str] = {
    "button": "button",
    "link": "a",
    "textbox": "input",
    "checkbox": "input",
    "radio": "input",
    "combobox": "select",
    "listbox": "select",
    "option": "option",
    "heading": "h2",
    "img": "img",
    "navigation": "nav",
    "table": "table",
    "row": "tr",
    "cell": "td",
    "tab": "button",
    "menuitem": "a",
    "dialog": "div",
}


def _build_attr_selector(action: AgentAction) -> str:
    """Build a deterministic CSS selector from DOM attributes.

    When the primary ``dom_selector`` is a long positional path (e.g.
    ``div > div:nth-of-type(2) > button:nth-of-type(1)``), an
    attribute-based selector like ``input[name='username']`` is often
    more stable across UI versions.

    Returns an attribute-based CSS selector string, or ``""`` if no
    suitable attributes are available.
    """
    tag = action.dom_tag or ""
    # Prefer data-testid — the most stable selector
    if action.dom_data_testid:
        prefix = tag or "*"
        return f"{prefix}[data-testid='{action.dom_data_testid}']"
    # name attribute — very stable on form elements
    if action.dom_name_attr:
        prefix = tag or "*"
        return f"{prefix}[name='{action.dom_name_attr}']"
    # aria-label — good for buttons, links, interactive elements
    if action.dom_aria_label:
        prefix = tag or "*"
        return f"{prefix}[aria-label='{action.dom_aria_label}']"
    # placeholder — useful for text inputs
    if action.dom_placeholder:
        prefix = tag or "input"
        return f"{prefix}[placeholder='{action.dom_placeholder}']"
    return ""


def agent_session_to_recording(session: AgentSession) -> RecordingSession:
    """Convert an :class:`AgentSession` to a :class:`RecordingSession`.

    This allows agent-generated sessions to be fed into the existing
    workflow-analysis and code-generation pipelines.
    """
    recorded_actions: list[RecordedAction] = []

    for action in session.actions:
        action_type = _ACTION_TYPE_MAP.get(action.action_type, ActionType.CLICK)

        # Prefer real DOM metadata captured via JS injection.
        # Fall back to ARIA-role-guessed tag and ephemeral MCP refs only
        # when DOM capture was unavailable.
        has_dom = bool(action.dom_selector or action.dom_id)
        target_tag = (
            action.dom_tag
            if action.dom_tag
            else _ROLE_TAG_MAP.get(action.element_role, "div")
        )

        # Build the best possible CSS selector:
        # 1. If we have an ID, use it directly.
        # 2. Try an attribute-based selector (name, aria-label, etc.).
        # 3. Fall back to the positional DOM selector.
        # 4. Last resort: ephemeral MCP ref (will be filtered later).
        if has_dom and action.dom_id:
            target_selector = f"#{action.dom_id}"
        elif has_dom:
            attr_sel = _build_attr_selector(action)
            target_selector = attr_sel or action.dom_selector
        else:
            target_selector = f"[ref={action.ref}]" if action.ref else ""

        target_xpath = action.dom_xpath or ""
        target_id = action.dom_id if has_dom else action.ref
        target_classes = action.dom_classes if has_dom else []

        # Prefer DOM-captured visible text over ARIA accessible name.
        target_text = action.dom_text if action.dom_text else action.element_name

        recorded = RecordedAction(
            action_type=action_type,
            timestamp=action.timestamp or datetime.now(timezone.utc).isoformat(),
            target_selector=target_selector,
            target_xpath=target_xpath,
            target_id=target_id,
            target_tag=target_tag,
            target_text=target_text,
            target_classes=target_classes,
            value=action.text or action.value or action.url,
            coordinates=None,
            url=action.page_url,
            page_title="",
            screenshot_path="",
            dom_snapshot_path="",
            metadata={
                "ref": action.ref,
                "reasoning": action.llm_reasoning,
                "element_description": action.element_description,
                "agent_step": action.step_number,
                "success": action.success,
                "dom_aria_label": action.dom_aria_label,
                "dom_name_attr": action.dom_name_attr,
                "dom_placeholder": action.dom_placeholder,
                "dom_role": action.dom_role,
                "dom_type": action.dom_type,
                "dom_data_testid": action.dom_data_testid,
            },
        )
        recorded_actions.append(recorded)

    return RecordingSession(
        name=session.name,
        start_time=session.start_time,
        end_time=session.end_time,
        idrac_host=session.idrac_host,
        actions=recorded_actions,
        metadata={
            "goal": session.goal,
            "model": session.model,
            "status": session.status,
            "total_steps": session.total_steps,
            "final_summary": session.final_summary,
        },
    )


def save_agent_session(session: AgentSession, filepath: str) -> None:
    """Serialise an :class:`AgentSession` to a JSON file."""
    path = Path(filepath)
    path.parent.mkdir(parents=True, exist_ok=True)

    data = asdict(session)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, default=str)

    logger.info("Agent session saved to %s", path)


def load_agent_session(filepath: str) -> AgentSession:
    """Deserialise an :class:`AgentSession` from a JSON file."""
    with open(filepath, "r", encoding="utf-8") as fh:
        data = json.load(fh)

    actions_raw = data.pop("actions", [])
    actions = [AgentAction(**a) for a in actions_raw]

    return AgentSession(**data, actions=actions)
