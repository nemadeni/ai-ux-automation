"""MCP Element Resolver — find page elements via accessibility snapshots + LLM."""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
from openai import OpenAI

from idrac_automation.browser.mcp_driver import MCPBrowserDriver
from idrac_automation.config import AppConfig
from idrac_automation.utils.logger import get_logger

logger = get_logger(__name__)

_CONFIDENCE_THRESHOLD = 0.3

_RESOLVE_PROMPT = """\
Given this accessibility tree of a Dell iDRAC web page:

{snapshot}

I need to find the element that matches this description:
Intent: {intent}
Action to perform: {action_type}
Step context: {step_name}

Respond with ONLY a JSON object:
{{
  "ref": "eXX",
  "confidence": 0.0-1.0,
  "reasoning": "why this element matches",
  "element_description": "what the element is"
}}

If no element matches, set ref to "" and confidence to 0."""

_EMPTY_RESULT: dict[str, Any] = {
    "ref": "",
    "confidence": 0.0,
    "reasoning": "",
    "element_description": "",
}


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _parse_json(raw: str, fallback: dict) -> dict:
    """Parse a JSON string, stripping optional code-fence wrappers."""
    text = raw.strip()
    if text.startswith("```"):
        first_newline = text.index("\n") if "\n" in text else 3
        text = text[first_newline + 1:]
    if text.endswith("```"):
        text = text[:-3]
    text = text.strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else fallback
    except json.JSONDecodeError:
        return fallback


class ElementNotFoundError(Exception):
    """Raised when intent-based element resolution fails."""

    def __init__(self, intent: str, reason: str = ""):
        self.intent = intent
        self.reason = reason
        super().__init__(f"Could not find element for intent: {intent}. {reason}")


# ------------------------------------------------------------------
# Main resolver
# ------------------------------------------------------------------

class MCPElementResolver:
    """Resolve elements by intent description using MCP accessibility snapshots + LLM."""

    def __init__(self, mcp_driver: MCPBrowserDriver, config: AppConfig) -> None:
        self._driver = mcp_driver

        # Build OpenAI client (same pattern as other AI modules)
        client_kwargs: dict[str, Any] = {
            "api_key": config.ai.openai_api_key or "not-needed",
        }
        base_url = getattr(config.ai, "base_url", None)
        if base_url:
            client_kwargs["base_url"] = base_url
            client_kwargs["http_client"] = httpx.Client(verify=False)

        self._client = OpenAI(**client_kwargs)
        self._model = config.ai.model
        self._temperature = config.ai.temperature

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def resolve_by_intent(
        self,
        intent: str,
        action_type: str = "click",
        step_name: str = "",
        timeout: int = 30,
    ) -> tuple[str, str]:
        """Find an element matching the *intent* description.

        Takes a snapshot, sends it to the LLM with the intent, and returns
        the ref ID of the matching element.

        Parameters
        ----------
        intent:
            Natural language description of the target element.
        action_type:
            The action to be performed (click, input, select, etc.).
        step_name:
            Human-readable step name for context.
        timeout:
            Max seconds to retry finding the element.

        Returns
        -------
        tuple[str, str]
            ``(ref_id, element_description)`` — e.g. ``("e12", 'textbox "Username"')``.

        Raises
        ------
        ElementNotFoundError
            If the element cannot be found within the timeout.
        """
        deadline = time.monotonic() + timeout
        last_reason = ""

        while True:
            snapshot = self._driver.snapshot()
            if not snapshot:
                logger.warning("Empty accessibility snapshot — retrying")
            else:
                result = self._ask_llm(intent, action_type, step_name, snapshot)
                ref = result.get("ref", "")
                confidence = float(result.get("confidence", 0.0))
                description = result.get("element_description", "")
                reasoning = result.get("reasoning", "")

                if ref and confidence >= _CONFIDENCE_THRESHOLD:
                    logger.info(
                        "Resolved intent %r -> ref=%s (confidence=%.2f): %s",
                        intent, ref, confidence, description,
                    )
                    return ref, description

                last_reason = (
                    f"confidence={confidence:.2f}, reasoning={reasoning}"
                    if ref
                    else "no matching element returned by LLM"
                )
                logger.debug("Low-confidence result for %r: %s", intent, last_reason)

            if time.monotonic() >= deadline:
                break
            time.sleep(1)

        raise ElementNotFoundError(intent, reason=last_reason)

    def resolve_with_fallback(
        self,
        selector: str,
        intent: str,
        page: Any,
        action_type: str = "click",
        timeout: int = 30,
    ) -> Any:
        """Try CSS selector first (direct Playwright), fall back to MCP intent resolution.

        Parameters
        ----------
        selector:
            CSS/XPath selector to try first.
        intent:
            Natural language fallback description.
        page:
            Direct Playwright ``Page`` for selector-first approach.
        action_type:
            Action being performed.
        timeout:
            Total timeout in seconds.

        Returns
        -------
        Either a Playwright ``Locator`` (if selector worked) or a
        ``tuple[str, str]`` *(ref, description)* if MCP intent resolution
        was needed.
        """
        try:
            locator = page.locator(selector)
            locator.wait_for(timeout=timeout * 1000)
            logger.debug("Selector %r matched directly via Playwright", selector)
            return locator
        except Exception:
            logger.info(
                "Selector %r failed — falling back to MCP intent resolution", selector,
            )

        return self.resolve_by_intent(
            intent, action_type=action_type, timeout=timeout,
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _ask_llm(
        self, intent: str, action_type: str, step_name: str, snapshot: str,
    ) -> dict[str, Any]:
        """Send snapshot + intent to the LLM and return parsed result."""
        prompt = _RESOLVE_PROMPT.format(
            snapshot=snapshot,
            intent=intent,
            action_type=action_type,
            step_name=step_name or "(none)",
        )
        try:
            response = self._client.chat.completions.create(
                model=self._model,
                temperature=self._temperature,
                messages=[{"role": "user", "content": prompt}],
            )
            raw = response.choices[0].message.content or ""
            return _parse_json(raw, dict(_EMPTY_RESULT))
        except Exception:
            logger.exception("LLM call failed during intent resolution")
            return dict(_EMPTY_RESULT)
