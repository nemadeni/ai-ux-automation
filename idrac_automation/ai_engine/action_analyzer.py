"""
AI-powered action analyzer that learns from recorded iDRAC UI interactions.

Uses LLM to:
1. Understand what the user was trying to accomplish
2. Identify repeatable patterns and workflows
3. Generate descriptive summaries of action sequences
4. Suggest optimizations (e.g., combining steps)
"""

import json
import logging
from dataclasses import dataclass
from typing import Any

import httpx
from openai import OpenAI

from ..config import AppConfig
from ..recorder.action_recorder import RecordingSession

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# iDRAC UI system prompt -- provides the LLM with domain knowledge
# ---------------------------------------------------------------------------

IDRAC_SYSTEM_PROMPT = """\
You are an expert on Dell iDRAC (Integrated Dell Remote Access Controller) web UI.
Your task is to analyze recorded user interactions with the iDRAC web interface
and identify the workflow being performed, the user's intent, and the logical
steps involved.

iDRAC Web UI Structure:
-----------------------
The iDRAC web UI is organised into the following major sections and pages:

* Login Page
  - Username and password fields, login button.

* Dashboard
  - System health overview: overall health status indicator.
  - Component summaries: temperatures, fans, voltages, power supply status.
  - Quick-launch links to key subsystems.
  - Recent event log entries.

* System
  - Overview: server model, service tag, BIOS version, iDRAC firmware version.
  - Details: detailed hardware inventory (processors, memory DIMMs, PCIe slots).
  - Host OS: operating system information reported by the OS collector.

* Storage
  - Physical Disks: list of all physical drives, health, capacity, media type.
  - Virtual Disks: RAID virtual disk configuration, status, layout.
  - Controllers: storage controller details, firmware, cache status.
  - Enclosures: external enclosure information (if present).

* Network
  - NICs: network interface details, link status, MAC addresses.
  - iDRAC Network Settings: iDRAC IP configuration, VLAN, DNS settings.

* BIOS Settings
  - Boot order, boot mode (UEFI/BIOS), processor settings, memory settings,
    integrated devices, serial communication, system profile/performance.

* Firmware Update
  - Current firmware inventory for all components.
  - Upload and install firmware file workflow.
  - Scheduled updates and job queue.

* Configuration
  - Users: local user account management (create, modify, delete).
  - Alerts: email alerts, SNMP traps, IPMI alerts configuration.
  - SNMP: SNMP community strings, trap destinations.
  - Syslog: remote syslog server settings.
  - System lockdown mode, power management policies.

* Maintenance
  - Export/Import Server Configuration Profile (SCP).
  - Diagnostics: remote diagnostics, TSR collection.
  - Lifecycle Log: complete lifecycle event history.
  - Reset iDRAC, reset to defaults.

* Power Management
  - Power Configuration: power cap, power supply redundancy policy.
  - Power Monitoring: real-time and historical power consumption graphs.
  - Power control actions: power on, graceful shutdown, hard reset.

Common Workflows:
-----------------
- Firmware update (BIOS, iDRAC, NIC, storage controller, etc.)
- RAID configuration (create/delete virtual disks)
- User management (add/modify iDRAC user accounts)
- Network configuration (change iDRAC IP, configure NIC teaming)
- Power management (change power cap, redundancy policy)
- Export/Import Server Configuration Profile
- Check system health and review event logs
- Configure alerts and monitoring

When analyzing action sequences, identify:
1. Which section/page of iDRAC the user navigated to.
2. What form fields were filled in and what values were used.
3. What buttons or links were clicked and their purpose.
4. The overall goal the user was trying to accomplish.
5. Any parameters that could be made variable for reuse (hostnames, filenames,
   usernames, firmware versions, IP addresses, etc.).
"""


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class AnalysisResult:
    """Result of analyzing a recorded action sequence."""

    workflow_name: str
    """Short descriptive name, e.g. 'Update BIOS Firmware'."""

    workflow_description: str
    """Human-readable paragraph describing the workflow."""

    intent: str
    """What the user was trying to accomplish."""

    steps_summary: list[str]
    """Summary of each logical step in plain language."""

    key_pages: list[str]
    """iDRAC pages visited during the workflow."""

    parameters: dict[str, Any]
    """Extracted parameters (firmware version, settings changed, etc.)."""

    confidence: float
    """0.0 - 1.0 confidence in the analysis."""

    suggested_optimizations: list[str]
    """Ways to improve or streamline the workflow."""

    tags: list[str]
    """Categorization tags (e.g. 'firmware', 'storage', 'network')."""


# ---------------------------------------------------------------------------
# ActionAnalyzer
# ---------------------------------------------------------------------------

class ActionAnalyzer:
    """Analyze recorded iDRAC sessions using an LLM.

    The analyzer sends structured action data to the configured LLM and
    receives back a structured analysis of the workflow, intent, steps,
    and parameters.

    Parameters
    ----------
    config:
        Application configuration.  The ``config.ai`` section is used to
        initialise the OpenAI-compatible client (supports LiteLLM gateways
        and Ollama via ``base_url``).
    """

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._model = config.ai.model
        self._temperature = config.ai.temperature

        # Build OpenAI client kwargs.  When a base_url is configured
        # (e.g. for LiteLLM proxy or Ollama) it is passed through so
        # that the standard openai SDK talks to the right endpoint.
        client_kwargs: dict[str, Any] = {
            "api_key": config.ai.openai_api_key or "not-needed",
        }
        base_url = getattr(config.ai, "base_url", None)
        if base_url:
            client_kwargs["base_url"] = base_url
            # Internal gateways often use self-signed certificates.
            client_kwargs["http_client"] = httpx.Client(verify=False)

        self._client = OpenAI(**client_kwargs)
        logger.info(
            "ActionAnalyzer initialised (model=%s, base_url=%s)",
            self._model,
            base_url or "default",
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def analyze_recording(self, session: RecordingSession) -> AnalysisResult:
        """Analyze a recorded session and return a structured result.

        Sends the action sequence to the LLM along with iDRAC domain
        context.  The LLM identifies the workflow, intent, logical steps,
        key pages, extracted parameters, and suggested optimizations.

        Parameters
        ----------
        session:
            A completed ``RecordingSession`` containing recorded actions.

        Returns
        -------
        AnalysisResult
            Structured analysis of the recording.
        """
        actions_data = self._format_actions_for_prompt(session)

        user_prompt = (
            "Analyze the following recorded iDRAC UI interaction sequence.\n\n"
            f"Session name: {session.name}\n"
            f"iDRAC host: {session.idrac_host}\n"
            f"Start time: {session.start_time}\n"
            f"End time: {session.end_time}\n"
            f"Number of actions: {len(session.actions)}\n\n"
            "Recorded actions (JSON):\n"
            f"```json\n{actions_data}\n```\n\n"
            "Return your analysis as a JSON object with exactly these keys:\n"
            "- workflow_name (string): short descriptive name\n"
            "- workflow_description (string): paragraph description\n"
            "- intent (string): what the user was trying to accomplish\n"
            "- steps_summary (array of strings): each logical step described\n"
            "- key_pages (array of strings): iDRAC pages visited\n"
            "- parameters (object): extracted parameters that could be "
            "made variable\n"
            "- confidence (number 0.0-1.0): your confidence in this analysis\n"
            "- suggested_optimizations (array of strings): ways to improve "
            "the workflow\n"
            "- tags (array of strings): categorization tags\n\n"
            "Return ONLY the JSON object, no surrounding text or markdown."
        )

        logger.debug("Sending analysis request to LLM (%d actions)", len(session.actions))

        response = self._client.chat.completions.create(
            model=self._model,
            temperature=self._temperature,
            messages=[
                {"role": "system", "content": IDRAC_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        )

        raw_content = response.choices[0].message.content or ""
        logger.debug("LLM response length: %d characters", len(raw_content))

        return self._parse_analysis_response(raw_content)

    def compare_recordings(
        self, sessions: list[RecordingSession]
    ) -> dict[str, Any]:
        """Compare multiple recordings to find common patterns.

        Sends summaries of all sessions to the LLM and asks it to identify
        commonalities, variations, and a suggested template that covers
        all the recordings.

        Parameters
        ----------
        sessions:
            Two or more completed ``RecordingSession`` objects.

        Returns
        -------
        dict
            Dictionary with keys ``common_steps``, ``variations``, and
            ``suggested_template``.
        """
        session_summaries = []
        for idx, session in enumerate(sessions):
            actions_data = self._format_actions_for_prompt(session)
            session_summaries.append(
                f"--- Session {idx + 1}: {session.name} ---\n"
                f"iDRAC host: {session.idrac_host}\n"
                f"Actions ({len(session.actions)} total):\n"
                f"{actions_data}\n"
            )

        user_prompt = (
            "Compare the following recorded iDRAC UI sessions and identify "
            "common patterns.\n\n"
            + "\n".join(session_summaries)
            + "\n\n"
            "Return a JSON object with exactly these keys:\n"
            "- common_steps (array of strings): steps that appear in all "
            "sessions\n"
            "- variations (array of objects with keys 'step' and "
            "'differences'): where sessions diverge\n"
            "- suggested_template (object): a template workflow that "
            "covers all sessions, with parameterized steps. Keys: 'name', "
            "'description', 'parameters' (object of param definitions), "
            "'steps' (array of step objects with 'name', 'action', and "
            "optional 'selector', 'value' keys)\n\n"
            "Return ONLY the JSON object, no surrounding text or markdown."
        )

        logger.debug("Sending comparison request for %d sessions", len(sessions))

        response = self._client.chat.completions.create(
            model=self._model,
            temperature=self._temperature,
            messages=[
                {"role": "system", "content": IDRAC_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        )

        raw_content = response.choices[0].message.content or ""
        return self._parse_json_response(raw_content, fallback={
            "common_steps": [],
            "variations": [],
            "suggested_template": {},
        })

    def generate_workflow_template(
        self,
        analysis: AnalysisResult,
        session: RecordingSession,
    ) -> dict[str, Any]:
        """Generate a reusable workflow template from an analysis.

        Combines the LLM analysis with the raw recorded actions to produce
        a parameterized workflow template that can be saved as YAML and
        replayed with different parameter values.

        Parameters
        ----------
        analysis:
            The ``AnalysisResult`` from a prior call to ``analyze_recording``.
        session:
            The original ``RecordingSession`` that was analyzed.

        Returns
        -------
        dict
            A workflow template dictionary suitable for YAML serialization.
            Contains keys: ``name``, ``description``, ``tags``,
            ``parameters``, ``steps``.
        """
        actions_data = self._format_actions_for_prompt(session)

        analysis_json = json.dumps({
            "workflow_name": analysis.workflow_name,
            "workflow_description": analysis.workflow_description,
            "intent": analysis.intent,
            "steps_summary": analysis.steps_summary,
            "key_pages": analysis.key_pages,
            "parameters": analysis.parameters,
            "tags": analysis.tags,
        }, indent=2)

        user_prompt = (
            "Generate a reusable workflow template from this analysis and "
            "recorded actions.\n\n"
            f"Analysis:\n```json\n{analysis_json}\n```\n\n"
            f"Recorded actions:\n```json\n{actions_data}\n```\n\n"
            "Return a JSON workflow template with these keys:\n"
            "- name (string): workflow name\n"
            "- description (string): workflow description\n"
            "- tags (array of strings)\n"
            "- parameters (object): each key is a parameter name, value is "
            "an object with 'type', 'required' (bool), 'description', and "
            "optionally 'default'\n"
            "- steps (array of objects): each with 'name' (string), "
            "'action' (one of: navigate, click, input, select, wait, "
            "assert), and additional keys depending on action type:\n"
            "  - navigate: 'url'\n"
            "  - click: 'selector'\n"
            "  - input: 'selector', 'value'\n"
            "  - select: 'selector', 'value'\n"
            "  - wait: 'selector' or 'seconds'\n"
            "  - assert: 'selector', 'expected'\n"
            "Use {parameter_name} syntax for parameterized values.\n\n"
            "Return ONLY the JSON object, no surrounding text or markdown."
        )

        logger.debug("Requesting workflow template generation from LLM")

        response = self._client.chat.completions.create(
            model=self._model,
            temperature=self._temperature,
            messages=[
                {"role": "system", "content": IDRAC_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        )

        raw_content = response.choices[0].message.content or ""
        return self._parse_json_response(raw_content, fallback={
            "name": analysis.workflow_name,
            "description": analysis.workflow_description,
            "tags": analysis.tags,
            "parameters": {},
            "steps": [],
        })

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _format_actions_for_prompt(session: RecordingSession) -> str:
        """Serialize session actions to a compact JSON string for the LLM.

        Strips bulky fields (screenshot paths, DOM snapshot paths) and
        limits very long values to keep the prompt within token budgets.
        """
        compact_actions = []
        for action in session.actions:
            entry = action.to_dict()
            # Remove binary/path fields that are not useful for analysis.
            entry.pop("screenshot_path", None)
            entry.pop("dom_snapshot_path", None)
            # Truncate very long values (e.g., pasted text).
            if len(entry.get("value", "")) > 500:
                entry["value"] = entry["value"][:500] + "...(truncated)"
            compact_actions.append(entry)
        return json.dumps(compact_actions, indent=2)

    def _parse_analysis_response(self, raw: str) -> AnalysisResult:
        """Parse the LLM's JSON response into an AnalysisResult.

        Handles common issues like markdown code fences wrapping the JSON.
        Falls back to sensible defaults when individual fields are missing.
        """
        data = self._parse_json_response(raw, fallback={})
        return AnalysisResult(
            workflow_name=data.get("workflow_name", "Unknown Workflow"),
            workflow_description=data.get("workflow_description", ""),
            intent=data.get("intent", ""),
            steps_summary=data.get("steps_summary", []),
            key_pages=data.get("key_pages", []),
            parameters=data.get("parameters", {}),
            confidence=float(data.get("confidence", 0.0)),
            suggested_optimizations=data.get("suggested_optimizations", []),
            tags=data.get("tags", []),
        )

    @staticmethod
    def _parse_json_response(raw: str, fallback: dict) -> dict:
        """Extract a JSON object from raw LLM output.

        Strips markdown code fences if present and attempts JSON parsing.
        Returns *fallback* on failure.
        """
        text = raw.strip()

        # Strip markdown code fences (```json ... ``` or ``` ... ```).
        if text.startswith("```"):
            first_newline = text.index("\n") if "\n" in text else 3
            text = text[first_newline + 1:]
        if text.endswith("```"):
            text = text[:-3]

        text = text.strip()

        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
            logger.warning("LLM returned non-dict JSON; using fallback.")
            return fallback
        except json.JSONDecodeError as exc:
            logger.error("Failed to parse LLM response as JSON: %s", exc)
            logger.debug("Raw LLM output:\n%s", raw)
            return fallback
