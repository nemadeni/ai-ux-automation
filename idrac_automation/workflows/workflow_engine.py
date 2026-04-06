"""
Workflow execution engine for iDRAC automation.

Loads workflow definitions from YAML files and executes them
step-by-step using the browser driver and page models.
Supports parameterization, conditional logic, and error recovery.
"""

import json as _json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Union

import yaml
from playwright.sync_api import Locator, Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Result dataclasses
# ---------------------------------------------------------------------------

@dataclass
class StepResult:
    """Result of a single workflow step execution."""

    step_name: str
    action: str
    status: str  # "success", "failed", "skipped"
    error_message: str = ""
    duration_seconds: float = 0.0
    screenshot_path: str = ""


@dataclass
class WorkflowResult:
    """Aggregate result of a full workflow execution."""

    workflow_name: str
    status: str  # "completed", "failed", "partial"
    total_steps: int
    completed_steps: int
    failed_steps: int
    skipped_steps: int
    step_results: list = field(default_factory=list)
    duration_seconds: float = 0.0
    parameters_used: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

_VALID_ACTIONS = frozenset({
    "navigate",
    "click",
    "input",
    "select",
    "wait",
    "screenshot",
    "assert",
    "conditional",
    "script",
})

_VALID_ON_FAILURE = frozenset({"skip", "abort", "retry"})

_VALID_PARAM_TYPES = frozenset({"string", "int", "bool", "file"})


def _coerce_param(value: Any, param_type: str) -> Any:
    """Coerce a raw parameter value to the declared type."""
    if param_type == "int":
        return int(value)
    if param_type == "bool":
        if isinstance(value, bool):
            return value
        return str(value).lower() in ("true", "1", "yes")
    if param_type == "file":
        path = str(value)
        if not os.path.isfile(path):
            raise FileNotFoundError(f"Parameter file not found: {path}")
        return path
    # Default: string
    return str(value)


# ---------------------------------------------------------------------------
# MCP element adapter (Locator-compatible wrapper for MCP ref / JS calls)
# ---------------------------------------------------------------------------

class _MCPElement:
    """Lightweight wrapper that mimics the Playwright ``Locator`` interface.

    When a *ref* is available (from an accessibility-tree snapshot), every
    operation is routed through the MCP driver's native tools (``click``,
    ``type``, ``select_option``).  When only a CSS *selector* is available,
    operations fall back to ``driver.evaluate()`` with JavaScript.
    """

    def __init__(
        self,
        driver: Any,
        *,
        selector: str = "",
        ref: str = "",
        description: str = "",
    ) -> None:
        self._driver = driver
        self._selector = selector
        self._ref = ref
        self._description = description

    # -- JS helper --------------------------------------------------------

    def _eval(self, js_body: str) -> str:
        """Run *js_body* against ``document.querySelector(selector)``."""
        if not self._selector:
            raise RuntimeError("No CSS selector available for JS fallback")
        escaped = self._selector.replace("\\", "\\\\").replace("'", "\\'")
        return self._driver.evaluate(
            f"(() => {{ const el = document.querySelector('{escaped}');"
            f" if (!el) throw new Error('Not found: {escaped}');"
            f" {js_body} }})()"
        )

    # -- Locator-compatible API -------------------------------------------

    def click(self, force: bool = False) -> None:  # noqa: ARG002
        if self._ref:
            self._driver.click(self._ref)
        else:
            self._eval("el.click();")

    def fill(self, value: str) -> None:
        if self._ref:
            self._driver.type(self._ref, value)
        else:
            v = value.replace("\\", "\\\\").replace("'", "\\'")
            self._eval(
                "el.focus();"
                " var s = Object.getOwnPropertyDescriptor("
                "   window.HTMLInputElement.prototype, 'value'"
                " ).set; s.call(el, '" + v + "');"
                " el.dispatchEvent(new Event('input', {bubbles:true}));"
                " el.dispatchEvent(new Event('change', {bubbles:true}));"
            )

    def select_option(self, *, label: str = "", value: str = "") -> None:
        target = label or value
        if self._ref:
            self._driver.select_option(self._ref, target)
        else:
            t = target.replace("\\", "\\\\").replace("'", "\\'")
            self._eval(
                f"for(var i=0;i<el.options.length;i++){{"
                f"if(el.options[i].text==='{t}'||el.options[i].value==='{t}')"
                f"{{el.selectedIndex=i;"
                f"el.dispatchEvent(new Event('change',{{bubbles:true}}));"
                f"return;}}"
                f"}} throw new Error('Option not found: {t}');"
            )

    def set_input_files(self, paths: Any) -> None:
        if isinstance(paths, (str, Path)):
            paths = [str(paths)]
        self._driver.file_upload(paths)

    def is_visible(self) -> bool:
        try:
            r = self._eval(
                "return !!(el.offsetParent||el.offsetWidth||el.offsetHeight);"
            )
            return "true" in r.lower()
        except Exception:
            return False

    def text_content(self) -> Optional[str]:
        try:
            return self._eval("return el.textContent||'';")
        except Exception:
            return self._description

    def wait_for(self, **kwargs: Any) -> None:  # noqa: ARG002
        pass  # MCP actions auto-wait

    def evaluate(self, expression: str) -> str:
        return self._eval(f"return ({expression})(el);")

    def count(self) -> int:
        return 1

    @property
    def first(self) -> "_MCPElement":
        return self


# ---------------------------------------------------------------------------
# WorkflowEngine
# ---------------------------------------------------------------------------

class WorkflowEngine:
    """Load and execute YAML-defined workflows against an iDRAC web UI.

    Parameters
    ----------
    browser_driver : BrowserDriver
        A BrowserDriver wrapper whose ``.driver`` attribute exposes the
        Playwright ``Page`` object.
    element_locator : object
        Helper that provides element-location utilities.  Must expose at
        minimum a ``find_element(selector, timeout)`` method that returns
        a Locator.
    config : dict
        Runtime configuration.  Recognised keys:

        * ``screenshot_dir`` -- directory for saving screenshots
          (defaults to the current working directory).
        * ``default_timeout`` -- global fallback timeout in seconds
          (defaults to 30).
    """

    def __init__(self, browser_driver, element_locator, config=None,
                 mcp_element_resolver=None):
        # Store the BrowserDriver wrapper; the Playwright Page is at
        # self.driver.driver (i.e. browser_driver.driver).
        self.driver = browser_driver
        self.locator = element_locator
        self.config = config or {}
        self._mcp_resolver = mcp_element_resolver
        # Support both dict-style and Pydantic config objects
        if hasattr(self.config, "get"):
            self._screenshot_dir = self.config.get("screenshot_dir", os.getcwd())
            self._default_timeout = int(self.config.get("default_timeout", 30))
        else:
            self._screenshot_dir = getattr(
                getattr(self.config, "recording", None), "output_dir", os.getcwd()
            ) or os.getcwd()
            self._default_timeout = getattr(
                getattr(self.config, "browser", None), "timeout", 30
            ) or 30

    # ------------------------------------------------------------------
    # Convenience properties
    # ------------------------------------------------------------------

    @property
    def _is_mcp(self) -> bool:
        """``True`` when the driver is an ``MCPBrowserDriver``."""
        return hasattr(self.driver, "_call_tool")

    @property
    def _page(self) -> Page:
        """Return the underlying Playwright Page object.

        Raises ``RuntimeError`` in MCP mode where no ``Page`` exists.
        """
        if self._is_mcp:
            raise RuntimeError(
                "Direct Playwright Page access is not available in MCP mode."
            )
        return self.driver.driver

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def load_workflow(self, filepath: str) -> dict:
        """Load a YAML workflow file, validate its structure, and return it.

        Parameters
        ----------
        filepath : str
            Absolute or relative path to a ``.yaml`` / ``.yml`` file.

        Returns
        -------
        dict
            Parsed and validated workflow definition.

        Raises
        ------
        FileNotFoundError
            If *filepath* does not exist.
        ValueError
            If the workflow fails structural validation.
        """
        filepath = os.path.abspath(filepath)
        if not os.path.isfile(filepath):
            raise FileNotFoundError(f"Workflow file not found: {filepath}")

        with open(filepath, "r", encoding="utf-8") as fh:
            workflow = yaml.safe_load(fh)

        self._validate_workflow(workflow, filepath)
        return workflow

    def execute_workflow(
        self,
        workflow: dict,
        params: dict | None = None,
    ) -> WorkflowResult:
        """Execute a loaded workflow with the supplied parameters.

        Parameters
        ----------
        workflow : dict
            A validated workflow definition (as returned by
            :meth:`load_workflow`).
        params : dict, optional
            Runtime parameter values.  Keys must match the names declared
            in the workflow's ``parameters`` section.

        Returns
        -------
        WorkflowResult
            Detailed results for the entire workflow execution.
        """
        params = dict(params) if params else {}
        workflow_name = workflow.get("name", "unnamed")
        logger.info("Starting workflow: %s", workflow_name)

        # -- resolve defaults and validate required parameters -------------
        resolved_params = self._prepare_params(workflow, params)

        steps = workflow.get("steps", [])
        result = WorkflowResult(
            workflow_name=workflow_name,
            status="completed",
            total_steps=len(steps),
            completed_steps=0,
            failed_steps=0,
            skipped_steps=0,
            step_results=[],
            parameters_used={
                k: ("***" if k in ("password",) else v)
                for k, v in resolved_params.items()
            },
        )

        start = time.time()

        for step in steps:
            step_result = self.execute_step(step, resolved_params)
            result.step_results.append(step_result)

            if step_result.status == "success":
                result.completed_steps += 1
            elif step_result.status == "skipped":
                result.skipped_steps += 1
            else:
                result.failed_steps += 1
                on_failure = step.get("on_failure", "abort")
                if on_failure == "abort":
                    logger.error(
                        "Step '%s' failed and on_failure=abort -- stopping workflow.",
                        step.get("name", "?"),
                    )
                    result.status = "failed"
                    break
                if on_failure == "skip":
                    logger.warning(
                        "Step '%s' failed and on_failure=skip -- continuing.",
                        step.get("name", "?"),
                    )

        if result.failed_steps > 0 and result.status != "failed":
            result.status = "partial"

        result.duration_seconds = round(time.time() - start, 3)
        logger.info(
            "Workflow '%s' finished with status=%s in %.1fs",
            workflow_name,
            result.status,
            result.duration_seconds,
        )
        return result

    def execute_step(self, step: dict, params: dict) -> StepResult:
        """Execute a single workflow step.

        Parameters
        ----------
        step : dict
            Step definition from the workflow YAML.
        params : dict
            Resolved parameter values.

        Returns
        -------
        StepResult
        """
        step_name = step.get("name", "unnamed_step")
        action = step.get("action", "")
        logger.debug("Executing step: %s (action=%s)", step_name, action)

        # -- optional condition gate ---------------------------------------
        condition = step.get("condition")
        if condition and not self._evaluate_condition(condition, params):
            logger.info("Condition not met for step '%s' -- skipping.", step_name)
            return StepResult(
                step_name=step_name,
                action=action,
                status="skipped",
            )

        handler = self._get_handler(action)
        if handler is None:
            return StepResult(
                step_name=step_name,
                action=action,
                status="failed",
                error_message=f"Unknown action: {action}",
            )

        retry_count = int(step.get("retry_count", 1))
        on_failure = step.get("on_failure", "abort")
        if on_failure == "retry":
            retry_count = max(retry_count, 2)

        retry_delay = float(step.get("retry_delay", 1))
        retry_refresh = step.get("retry_refresh", False)

        last_error = ""
        start = time.time()

        for attempt in range(1, retry_count + 1):
            try:
                extra = handler(step, params)
                duration = round(time.time() - start, 3)
                sr = StepResult(
                    step_name=step_name,
                    action=action,
                    status="success",
                    duration_seconds=duration,
                )
                if isinstance(extra, dict) and "screenshot_path" in extra:
                    sr.screenshot_path = extra["screenshot_path"]
                logger.debug("Step '%s' succeeded (attempt %d).", step_name, attempt)
                return sr
            except Exception as exc:
                last_error = str(exc)
                logger.warning(
                    "Step '%s' attempt %d/%d failed: %s",
                    step_name,
                    attempt,
                    retry_count,
                    last_error,
                )
                if attempt < retry_count:
                    if retry_refresh:
                        logger.info("Refreshing page before retry...")
                        try:
                            if self._is_mcp:
                                self.driver.evaluate("location.reload()")
                                self.driver.wait(3)
                            else:
                                page = self._page
                                page.reload()
                                page.wait_for_load_state(
                                    "domcontentloaded",
                                    timeout=self._default_timeout * 1000,
                                )
                        except Exception:
                            pass
                    time.sleep(retry_delay)

        duration = round(time.time() - start, 3)
        return StepResult(
            step_name=step_name,
            action=action,
            status="failed",
            error_message=last_error,
            duration_seconds=duration,
        )

    def list_workflows(self, directory: str) -> list[dict]:
        """List available workflow files in *directory* with metadata.

        Parameters
        ----------
        directory : str
            Path to a folder containing ``.yaml`` / ``.yml`` files.

        Returns
        -------
        list[dict]
            Each entry contains ``path``, ``name``, ``description``,
            ``version``, ``author``, and ``idrac_versions``.
        """
        results: list[dict] = []
        directory = os.path.abspath(directory)

        if not os.path.isdir(directory):
            logger.warning("Workflow directory does not exist: %s", directory)
            return results

        for entry in sorted(Path(directory).rglob("*.y*ml")):
            if entry.suffix not in (".yaml", ".yml"):
                continue
            try:
                with open(entry, "r", encoding="utf-8") as fh:
                    data = yaml.safe_load(fh)
                if not isinstance(data, dict):
                    continue
                results.append({
                    "path": str(entry),
                    "name": data.get("name", entry.stem),
                    "description": data.get("description", ""),
                    "version": data.get("version", ""),
                    "author": data.get("author", ""),
                    "idrac_versions": data.get("idrac_versions", []),
                })
            except Exception as exc:  # noqa: BLE001
                logger.debug("Skipping %s: %s", entry, exc)

        return results

    # ------------------------------------------------------------------
    # Step handlers
    # ------------------------------------------------------------------

    def _handle_navigate(self, step: dict, params: dict) -> None:
        """Navigate the browser to a URL.

        The ``url`` or ``value`` field of the step may contain parameter
        placeholders (e.g. ``https://{idrac_host}/``).

        If an ``alt_url`` is provided, it is tried when the primary URL
        navigation fails (e.g. different URL schemes across iDRAC versions).
        """
        url = self._resolve_params(step.get("url") or step.get("value", ""), params)
        alt_url = self._resolve_params(step.get("alt_url", ""), params)
        timeout = int(step.get("timeout", self._default_timeout))
        logger.info("Navigating to: %s", url)
        if self._is_mcp:
            try:
                self.driver.navigate(url)
            except Exception:
                if alt_url:
                    logger.info("Primary URL failed; trying alt_url: %s", alt_url)
                    self.driver.navigate(alt_url)
                else:
                    raise
            return
        page = self._page
        try:
            page.goto(url)
            page.wait_for_load_state("domcontentloaded", timeout=timeout * 1000)
        except Exception:
            if alt_url:
                logger.info("Primary URL failed; trying alt_url: %s", alt_url)
                page.goto(alt_url)
                page.wait_for_load_state("domcontentloaded", timeout=timeout * 1000)
            else:
                raise

    def _handle_click(self, step: dict, params: dict) -> None:
        """Locate an element and click it.

        If the element is an ``<input type="file">``, the click is
        skipped (it would open a native OS dialog) and a flag is set
        so the next ``input`` step can locate the element quickly
        without the overlay-wait that may trigger a DOM re-render.

        Supports both ``selector`` and ``intent`` fields.  When both are
        present, the selector is tried first with intent as fallback.
        """
        self._wait_for_overlay()
        selector = self._resolve_params(step.get("selector", ""), params)
        timeout = int(step.get("timeout", self._default_timeout))

        locator = self._find_element_for_step(step, params)

        if self._is_file_input(locator):
            logger.info("File input detected (selector=%s).", selector)
            if self._is_mcp:
                # MCP: click to trigger the file-chooser event, then
                # the next input step calls driver.file_upload().
                locator.click()
                self._pending_file_selector = "__mcp_file_upload__"
            else:
                self._pending_file_selector = selector
            return
        try:
            locator.click()
        except Exception:
            # Fallback: force-click when element is obscured
            locator.click(force=True)
        self._wait_for_overlay()

    def _handle_input(self, step: dict, params: dict) -> None:
        """Locate an input element, clear it, and type a value.

        For ``<input type="file">`` elements the Playwright
        ``set_input_files`` API is used instead of ``fill``.

        When a preceding click step flagged a file input, the
        overlay-wait is skipped and the element is re-located
        immediately to avoid stale-reference or DOM-change issues.

        Supports both ``selector`` and ``intent`` fields.
        """
        pending = getattr(self, "_pending_file_selector", None)
        selector = self._resolve_params(step.get("selector", ""), params)
        value = self._resolve_params(step.get("value", ""), params)

        if pending is not None:
            self._pending_file_selector = None
            if pending == "__mcp_file_upload__":
                # MCP mode: file-chooser was triggered by the prior click.
                self.driver.file_upload([value])
                logger.info("Sent file path via MCP file_upload.")
            else:
                # Re-find immediately — no overlay wait (it can trigger a re-render)
                locator = self._find_element(pending, 5)
                locator.set_input_files(value)
                logger.info("Sent file path to file input (via pending selector).")
            return

        self._wait_for_overlay()

        locator = self._find_element_for_step(step, params)

        if self._is_file_input(locator):
            logger.info("Detected file input — sending file path directly.")
            if self._is_mcp:
                locator.click()
                self.driver.file_upload([value])
            else:
                locator.set_input_files(value)
            return

        locator.fill(value)

    def _handle_select(self, step: dict, params: dict) -> None:
        """Locate a ``<select>`` element and choose an option by visible text.

        Supports both ``selector`` and ``intent`` fields.
        """
        value = self._resolve_params(step.get("value", ""), params)
        locator = self._find_element_for_step(step, params)
        locator.select_option(label=value)

    def _handle_wait(self, step: dict, params: dict) -> None:
        """Wait for an element to appear or for a fixed duration.

        If ``selector`` is provided, waits until the element is present.
        If ``intent`` is provided, uses the cascade
        via ``_find_element_for_step``.
        If ``value`` is a number (and no selector/intent), sleeps for that many
        seconds.
        """
        selector = step.get("selector", "")
        intent = step.get("intent", "")
        timeout = int(step.get("timeout", self._default_timeout))

        if selector or intent:
            self._find_element_for_step(step, params)
        else:
            duration = float(step.get("seconds", step.get("value", timeout)))
            logger.debug("Sleeping for %.1f seconds.", duration)
            time.sleep(duration)

    def _handle_screenshot(self, step: dict, params: dict) -> dict:
        """Take a screenshot and save it to the configured directory.

        Returns
        -------
        dict
            Contains a ``screenshot_path`` key.
        """
        filename = self._resolve_params(
            step.get("value", "screenshot.png"), params,
        )
        if not filename.endswith(".png"):
            filename += ".png"
        filepath = os.path.join(self._screenshot_dir, filename)
        os.makedirs(os.path.dirname(filepath) or ".", exist_ok=True)
        if self._is_mcp:
            self.driver.screenshot(path=str(filepath))
        else:
            self._page.screenshot(path=str(filepath))
        logger.info("Screenshot saved: %s", filepath)
        return {"screenshot_path": filepath}

    def _handle_assert(self, step: dict, params: dict) -> None:
        """Assert that an element exists, is visible, or contains text.

        Supported ``assert_type`` values (set via the ``type`` sub-key):

        * ``exists`` -- element is present in the DOM (default).
        * ``visible`` -- element is displayed.
        * ``text_contains`` -- element text includes ``value``.
        * ``text_equals`` -- element text equals ``value`` exactly.

        Supports both ``selector`` and ``intent`` fields.
        """
        selector = self._resolve_params(step.get("selector", ""), params)
        assert_type = step.get("type", "exists")
        value = self._resolve_params(step.get("value", ""), params)

        locator = self._find_element_for_step(step, params)

        if assert_type == "visible":
            if not locator.is_visible():
                raise AssertionError(
                    f"Element '{selector}' exists but is not visible."
                )
        elif assert_type == "text_contains":
            text = locator.text_content() or ""
            if value not in text:
                raise AssertionError(
                    f"Element '{selector}' text '{text}' does not contain '{value}'."
                )
        elif assert_type == "text_equals":
            text = locator.text_content() or ""
            if text != value:
                raise AssertionError(
                    f"Element '{selector}' text '{text}' does not equal '{value}'."
                )
        # "exists" -- finding the element is sufficient.

    def _handle_conditional(self, step: dict, params: dict) -> None:
        """Evaluate a condition and execute nested ``then`` / ``else`` steps.

        The ``condition`` field is evaluated using :meth:`_evaluate_condition`.
        If truthy, steps listed under ``then`` are executed; otherwise
        steps under ``else`` (if present) are executed.
        """
        condition = step.get("condition", "true")
        then_steps = step.get("then", [])
        else_steps = step.get("else", [])

        branch = then_steps if self._evaluate_condition(condition, params) else else_steps

        for sub_step in branch:
            sub_result = self.execute_step(sub_step, params)
            if sub_result.status == "failed":
                raise RuntimeError(
                    f"Sub-step '{sub_result.step_name}' in conditional failed: "
                    f"{sub_result.error_message}"
                )

    def _handle_script(self, step: dict, params: dict) -> None:
        """Execute arbitrary JavaScript in the browser context."""
        script = self._resolve_params(step.get("value", ""), params)
        if self._is_mcp:
            self.driver.evaluate(script)
        else:
            self._page.evaluate(script)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _is_file_input(self, locator: Union[Locator, "_MCPElement"]) -> bool:
        """Return True if *locator* points to an ``<input type="file">``."""
        if isinstance(locator, _MCPElement):
            try:
                result = locator._eval(
                    "return el.tagName.toLowerCase()+'/'"
                    "+(el.type||'').toLowerCase();"
                )
                return result.strip() == "input/file"
            except Exception:
                return False
        try:
            tag = (locator.evaluate("el => el.tagName") or "").lower()
            input_type = (locator.evaluate("el => el.type") or "").lower()
            return tag == "input" and input_type == "file"
        except Exception:
            return False

    def _wait_for_overlay(self, timeout: int = 10) -> None:
        """Wait for any spinner overlay to disappear before interacting."""
        if self._is_mcp:
            # Poll via JS — check every 500 ms.
            for _ in range(timeout * 2):
                try:
                    r = self.driver.evaluate(
                        "(() => {"
                        "  const s = document.querySelector('.spinner_overlay');"
                        "  return !!(s && s.offsetParent !== null);"
                        "})()"
                    )
                    if "true" not in r.lower():
                        break
                except Exception:
                    break
                time.sleep(0.5)
            return
        page = self._page
        try:
            page.locator(".spinner_overlay").wait_for(
                state="hidden", timeout=timeout * 1000
            )
        except PlaywrightTimeoutError:
            pass

    def _get_handler(self, action: str):
        """Return the handler method for *action*, or ``None``."""
        mapping = {
            "navigate": self._handle_navigate,
            "click": self._handle_click,
            "input": self._handle_input,
            "select": self._handle_select,
            "wait": self._handle_wait,
            "screenshot": self._handle_screenshot,
            "assert": self._handle_assert,
            "conditional": self._handle_conditional,
            "script": self._handle_script,
        }
        return mapping.get(action)

    def _resolve_params(self, text: str, params: dict) -> str:
        """Replace ``{param}`` placeholders in *text* with values from *params*.

        Parameters
        ----------
        text : str
            String potentially containing ``{name}`` references.
        params : dict
            Resolved parameter mapping.

        Returns
        -------
        str
            Text with all known placeholders substituted.
        """
        if not text:
            return text

        def _replacer(match: re.Match) -> str:
            key = match.group(1)
            if key in params:
                return str(params[key])
            logger.warning("Unresolved parameter reference: {%s}", key)
            return match.group(0)

        return re.sub(r"\{(\w+)\}", _replacer, text)

    def _to_playwright_selector(self, selector: str) -> str:
        """Convert a raw selector to a Playwright-compatible selector string.

        XPath selectors (starting with ``/`` or ``(``) get the ``xpath=``
        prefix.  CSS selectors with dot-containing IDs (e.g. ``#foo.bar``)
        are rewritten to an attribute selector to avoid escaping issues.
        Plain CSS selectors are returned unchanged.
        """
        if selector.startswith(("/", "(")):
            return f"xpath={selector}"
        if selector.startswith("#") and "." in selector:
            raw_id = selector[1:]
            return f'[id="{raw_id}"]'
        return selector

    # ------------------------------------------------------------------
    # 7-strategy element finding cascade
    # ------------------------------------------------------------------

    def _find_element_for_step(
        self, step: dict, params: dict,
    ) -> Union[Locator, "_MCPElement"]:
        """Locate an element for a workflow step using a 7-strategy cascade.

        Each strategy is tried in order; the first successful match wins.
        The cascade is identical in spirit to the replay engine so that
        ``run`` and ``replay`` share the same resilience guarantees.

        A polling loop re-runs strategies 1-6 until the step ``timeout``
        expires (similar to the ``ActionReplayer``).  This handles slow-
        loading iDRAC SPA pages where elements appear after an initial
        render delay.

        Strategy cascade:
            1. **ID** — extracted from ``id`` field or from ``selector``
               (e.g. ``#btnLogin`` → ``btnLogin``).  Dynamic IDs that end
               in digits are skipped.
            2. **CSS selector** — the ``selector`` field verbatim.
            3. **XPath** — the ``xpath`` field, or ``selector`` when it
               looks like XPath (starts with ``/`` or ``(``).
            4. **Stable parent + text** — find a stable ancestor by ID
               (extracted from selector/xpath) and search descendants
               whose text matches ``text``.
            5. **Tag + text** — match an element by HTML ``tag`` and
               visible ``text`` (both from step fields or inferred).
            6. **Broad text search** — XPath ``normalize-space(text())``
               exact match, then ``contains()`` fallback (deepest wins).
            7. **Intent (LLM)** — MCP accessibility-snapshot + LLM
               resolution.  Only attempted when an ``intent`` field is
               present and an MCP resolver is configured.

        YAML step fields consumed::

            selector  : CSS selector (strategies 1-4)
            id        : explicit element ID (strategy 1)
            xpath     : explicit XPath expression (strategy 3)
            text      : visible text content of the element (4-6)
            tag       : HTML tag name, e.g. ``button`` (4-5)
            intent    : natural-language element description (7)
            timeout   : per-step timeout in seconds

        Returns
        -------
        Locator or _MCPElement
        """
        selector = self._resolve_params(step.get("selector", ""), params)
        intent = step.get("intent", "")
        timeout = int(step.get("timeout", self._default_timeout))
        step_name = step.get("name", "")
        action = step.get("action", "click")

        # Resolve optional metadata fields (explicit or inferred).
        elem_id = self._resolve_params(step.get("id", ""), params)
        xpath = self._resolve_params(step.get("xpath", ""), params)
        text = self._resolve_params(step.get("text", ""), params)
        tag = step.get("tag", "")

        # Track whether the ID was explicit in the YAML or auto-extracted.
        explicit_id = bool(step.get("id", ""))

        # Auto-extract ID from selector when not provided explicitly.
        if not elem_id and selector:
            elem_id = self._extract_id_from_selector(selector)

        # Auto-extract tag from selector (e.g. "button#foo" → "button").
        if not tag and selector:
            tag = self._extract_tag_from_selector(selector)

        xpath_sel = xpath or (selector if selector.startswith(("/", "(")) else "")
        stable_id = (
            self._extract_stable_id(selector)
            or self._extract_stable_id(xpath_sel)
        )

        # --- Polling loop: retry deterministic strategies until timeout ---
        poll_interval = 0.5
        deadline = time.time() + timeout
        first_pass = True

        while True:
            # On the first pass, each strategy gets up to 5 s internally
            # (via _try_strategy's timeout cap).  On subsequent passes,
            # we use a shorter per-strategy timeout to cycle quickly.
            strat_timeout = timeout if first_pass else min(2, timeout)

            # --- Strategy 1: ID ---
            if elem_id:
                is_dynamic = (
                    not explicit_id
                    and self._is_dynamic_id(elem_id)
                )
                if not is_dynamic:
                    result = self._try_strategy(
                        f"#{elem_id}", strat_timeout, "id", step_name,
                    )
                    if result is not None:
                        return result

            # --- Strategy 2: CSS selector ---
            if selector and not selector.startswith(("/", "(")):
                result = self._try_strategy(selector, strat_timeout, "css", step_name)
                if result is not None:
                    return result

            # --- Strategy 3: XPath ---
            if xpath_sel:
                result = self._try_strategy(
                    xpath_sel, strat_timeout, "xpath", step_name,
                )
                if result is not None:
                    return result

            # --- Strategy 4: Stable parent ID + descendant text ---
            if stable_id and text:
                result = self._try_parent_text(
                    stable_id, text, tag, strat_timeout, step_name,
                )
                if result is not None:
                    return result

            # --- Strategy 5: Tag + visible text match (exact) ---
            if text and tag:
                result = self._try_tag_text(tag, text, strat_timeout, step_name)
                if result is not None:
                    return result

            # --- Strategy 6: Broad text search ---
            if text and len(text.strip()) >= 3:
                result = self._try_broad_text(text, strat_timeout, step_name)
                if result is not None:
                    return result

            # Check if we should keep polling.
            if time.time() >= deadline:
                break

            if first_pass:
                first_pass = False
                logger.debug(
                    "Cascade (pass 1) failed for step '%s'; "
                    "entering poll loop (%.0fs remaining).",
                    step_name, deadline - time.time(),
                )

            time.sleep(poll_interval)

        # --- Strategy 7: Intent-based MCP/LLM resolution (no polling) ---
        if intent and self._mcp_resolver is not None:
            logger.info(
                "Strategies 1-6 exhausted; falling back to intent resolution: %s",
                intent,
            )
            return self._intent_find_element(
                intent, action, step_name, timeout,
                failed_selector=selector,
            )

        # Nothing worked — build a useful error message.
        tried = []
        if elem_id:
            tried.append(f"id='{elem_id}'")
        if selector:
            tried.append(f"selector='{selector}'")
        if xpath_sel:
            tried.append(f"xpath='{xpath_sel}'")
        if text:
            tried.append(f"text='{text}'")
        if intent and not self._mcp_resolver:
            tried.append(f"intent='{intent}' (no MCP resolver)")

        raise ValueError(
            f"Step '{step_name}': element not found after all strategies. "
            f"Tried: {', '.join(tried) or '(no locator fields provided)'}."
        )

    # ------------------------------------------------------------------
    # Strategy helpers (used by _find_element_for_step cascade)
    # ------------------------------------------------------------------

    def _try_strategy(
        self, selector: str, timeout: int, strategy: str, step_name: str,
    ) -> Union[Locator, "_MCPElement", None]:
        """Try a single selector-based strategy. Return element or None."""
        try:
            elem = self._find_element(selector, timeout=min(timeout, 5))
            logger.info(
                "Strategy '%s' matched for step '%s': %s",
                strategy, step_name, selector,
            )
            return elem
        except Exception as exc:
            logger.debug(
                "Strategy '%s' failed for step '%s' (selector='%s'): %s",
                strategy, step_name, selector, exc,
            )
            return None

    def _try_parent_text(
        self, parent_id: str, text: str, tag: str,
        timeout: int, step_name: str,
    ) -> Union[Locator, "_MCPElement", None]:
        """Strategy 4: Find a stable parent by ID and search descendants by text."""
        if self._is_mcp:
            return self._try_parent_text_mcp(parent_id, text, tag, timeout, step_name)
        page = self._page
        target_text = text.strip()
        try:
            parent = page.locator(f"#{parent_id}")
            if parent.count() == 0:
                return None
            tags_to_try = ([tag] if tag else []) + ["*"]
            for t in tags_to_try:
                candidates = (
                    parent.locator("xpath=.//*") if t == "*"
                    else parent.locator(t)
                )
                count = candidates.count()
                for i in range(count):
                    el = candidates.nth(i)
                    try:
                        if el.is_visible():
                            el_text = (el.text_content() or "").strip()
                            if el_text.lower() == target_text.lower():
                                logger.info(
                                    "Strategy 'parent_text' matched for step '%s': "
                                    "parent=#%s, text='%s'",
                                    step_name, parent_id, target_text,
                                )
                                return el
                    except Exception:
                        continue
        except Exception as exc:
            logger.debug("Strategy 'parent_text' failed for step '%s': %s", step_name, exc)
        return None

    def _try_parent_text_mcp(
        self, parent_id: str, text: str, tag: str,
        timeout: int, step_name: str,
    ) -> Union["_MCPElement", None]:
        """Strategy 4 in MCP mode: JS querySelector inside a parent element.

        Tags the *actual* matching descendant with a temporary
        ``data-mcp-id`` attribute so the returned :class:`_MCPElement`
        targets the correct element (not just the first child of the
        parent).
        """
        target_text = text.strip().replace("\\", "\\\\").replace("'", "\\'")
        tag_filter = tag or "*"
        tag_id = f"__mcp_pt_{id(text) & 0xFFFF:04x}__"
        js = (
            f"(() => {{"
            f" const p = document.getElementById('{parent_id}');"
            f" if (!p) return 'false';"
            f" const els = p.querySelectorAll('{tag_filter}');"
            f" for (const el of els) {{"
            f"   if ((el.textContent||'').trim().toLowerCase()"
            f"       === '{target_text.lower()}') {{"
            f"     el.setAttribute('data-mcp-id', '{tag_id}');"
            f"     return 'true';"
            f"   }}"
            f" }}"
            f" return 'false';"
            f"}})()"
        )
        try:
            result = self.driver.evaluate(js)
            if "true" in result.lower():
                logger.info(
                    "Strategy 'parent_text' matched (MCP) for step '%s'", step_name,
                )
                css = f"[data-mcp-id='{tag_id}']"
                elem = _MCPElement(self.driver, selector=css)
                self._try_attach_ref(elem, css)
                return elem
        except Exception as exc:
            logger.debug("Strategy 'parent_text' MCP failed for '%s': %s", step_name, exc)
        return None

    def _try_tag_text(
        self, tag: str, text: str, timeout: int, step_name: str,
    ) -> Union[Locator, "_MCPElement", None]:
        """Strategy 5: Match by tag name + exact visible text."""
        if self._is_mcp:
            return self._try_tag_text_mcp(tag, text, timeout, step_name)
        page = self._page
        target_text = text.strip()
        try:
            candidates = page.locator(tag)
            count = candidates.count()
            for i in range(count):
                el = candidates.nth(i)
                try:
                    if el.is_visible():
                        el_text = (el.text_content() or "").strip()
                        if el_text.lower() == target_text.lower():
                            logger.info(
                                "Strategy 'tag_text' matched for step '%s': "
                                "<%s> with text '%s'",
                                step_name, tag, target_text,
                            )
                            return el
                except Exception:
                    continue
        except Exception as exc:
            logger.debug("Strategy 'tag_text' failed for step '%s': %s", step_name, exc)
        return None

    def _try_tag_text_mcp(
        self, tag: str, text: str, timeout: int, step_name: str,
    ) -> Union["_MCPElement", None]:
        """Strategy 5 in MCP mode: JS querySelectorAll by tag, match text.

        Tags the matching element with a ``data-mcp-id`` attribute for
        precise targeting.
        """
        target_text = text.strip().replace("\\", "\\\\").replace("'", "\\'")
        tag_id = f"__mcp_tt_{id(text) & 0xFFFF:04x}__"
        js = (
            f"(() => {{"
            f" const els = document.querySelectorAll('{tag}');"
            f" for (const el of els) {{"
            f"   if ((el.textContent||'').trim().toLowerCase()"
            f"       === '{target_text.lower()}') {{"
            f"     el.setAttribute('data-mcp-id', '{tag_id}');"
            f"     return 'true';"
            f"   }}"
            f" }}"
            f" return 'false';"
            f"}})()"
        )
        try:
            result = self.driver.evaluate(js)
            if "true" in result.lower():
                logger.info(
                    "Strategy 'tag_text' matched (MCP) for step '%s'", step_name,
                )
                css = f"[data-mcp-id='{tag_id}']"
                elem = _MCPElement(self.driver, selector=css)
                self._try_attach_ref(elem, css)
                return elem
        except Exception as exc:
            logger.debug("Strategy 'tag_text' MCP failed for '%s': %s", step_name, exc)
        return None

    def _try_broad_text(
        self, text: str, timeout: int, step_name: str,
    ) -> Union[Locator, "_MCPElement", None]:
        """Strategy 6: Broad text search across all visible elements."""
        if self._is_mcp:
            return self._try_broad_text_mcp(text, timeout, step_name)

        page = self._page
        target_text = text.strip()

        # 6a: XPath exact text() match
        try:
            xp_text = self._xpath_escape(target_text)
            xpath_exact = f"xpath=//*[normalize-space(text())={xp_text}]"
            locator = page.locator(xpath_exact)
            count = locator.count()
            for i in range(count):
                el = locator.nth(i)
                try:
                    if el.is_visible():
                        logger.info(
                            "Strategy 'broad_text' (exact) matched for step '%s': '%s'",
                            step_name, target_text,
                        )
                        return el
                except Exception:
                    continue
        except Exception:
            pass

        # 6b: contains-based search (deepest/smallest element wins)
        try:
            xp_text = self._xpath_escape(target_text)
            xpath_contains = f"xpath=//*[contains(normalize-space(.), {xp_text})]"
            locator = page.locator(xpath_contains)
            count = locator.count()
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
                logger.info(
                    "Strategy 'broad_text' (contains) matched for step '%s': '%s'",
                    step_name, target_text,
                )
                return best
        except Exception:
            pass

        return None

    def _try_broad_text_mcp(
        self, text: str, timeout: int, step_name: str,
    ) -> Union["_MCPElement", None]:
        """Strategy 6 in MCP mode: JS text search across visible elements.

        Mirrors the direct-Playwright approach: tries exact text match
        first (6a), then a contains-based search picking the deepest /
        smallest element (6b).  The matching element is tagged with a
        ``data-mcp-id`` attribute for precise interaction.
        """
        target_text = text.strip().replace("\\", "\\\\").replace("'", "\\'")
        tag_id = f"__mcp_bt_{id(text) & 0xFFFF:04x}__"

        # 6a: exact text match (prefer leaf nodes / smallest textContent)
        js_exact = (
            f"(() => {{"
            f" const walker = document.createTreeWalker("
            f"   document.body, NodeFilter.SHOW_ELEMENT);"
            f" let best = null, bestLen = Infinity;"
            f" while (walker.nextNode()) {{"
            f"   const el = walker.currentNode;"
            f"   const t = (el.textContent||'').trim();"
            f"   if (t === '{target_text}'"
            f"       && el.offsetParent !== null"
            f"       && t.length < bestLen) {{"
            f"     best = el; bestLen = t.length;"
            f"   }}"
            f" }}"
            f" if (best) {{ best.setAttribute('data-mcp-id', '{tag_id}'); return 'true'; }}"
            f" return 'false';"
            f"}})()"
        )
        try:
            result = self.driver.evaluate(js_exact)
            if "true" in result.lower():
                logger.info(
                    "Strategy 'broad_text' (exact, MCP) matched for step '%s': '%s'",
                    step_name, target_text,
                )
                css = f"[data-mcp-id='{tag_id}']"
                elem = _MCPElement(self.driver, selector=css)
                self._try_attach_ref(elem, css)
                return elem
        except Exception:
            pass

        # 6b: contains-based match (deepest/smallest element wins)
        tag_id_b = f"__mcp_btc_{id(text) & 0xFFFF:04x}__"
        js_contains = (
            f"(() => {{"
            f" const walker = document.createTreeWalker("
            f"   document.body, NodeFilter.SHOW_ELEMENT);"
            f" let best = null, bestLen = Infinity;"
            f" while (walker.nextNode()) {{"
            f"   const el = walker.currentNode;"
            f"   const t = (el.textContent||'').trim();"
            f"   if (t.includes('{target_text}')"
            f"       && el.offsetParent !== null"
            f"       && t.length < bestLen) {{"
            f"     best = el; bestLen = t.length;"
            f"   }}"
            f" }}"
            f" if (best) {{ best.setAttribute('data-mcp-id', '{tag_id_b}'); return 'true'; }}"
            f" return 'false';"
            f"}})()"
        )
        try:
            result = self.driver.evaluate(js_contains)
            if "true" in result.lower():
                logger.info(
                    "Strategy 'broad_text' (contains, MCP) matched for step '%s': '%s'",
                    step_name, target_text,
                )
                css = f"[data-mcp-id='{tag_id_b}']"
                elem = _MCPElement(self.driver, selector=css)
                self._try_attach_ref(elem, css)
                return elem
        except Exception as exc:
            logger.debug("Strategy 'broad_text' MCP failed for '%s': %s", step_name, exc)
        return None

    # ------------------------------------------------------------------
    # Metadata extraction helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _xpath_escape(text: str) -> str:
        """Escape *text* for safe use inside an XPath expression.

        XPath has no backslash-escape mechanism.  If the text contains
        only single quotes, wrap it in double quotes; if only double
        quotes, wrap in single quotes.  If it contains both, build a
        ``concat(...)`` expression.

        Returns the quoted string ready for embedding, e.g.::

            "Log In"        → "'Log In'"
            "it's here"     → '"it' "'" 's here"'  (concat form)
        """
        if "'" not in text:
            return f"'{text}'"
        if '"' not in text:
            return f'"{text}"'
        # Contains both quote types — use concat().
        parts: list[str] = []
        for segment in text.split("'"):
            parts.append(f"'{segment}'")
        return "concat(" + ",\"'\",".join(parts) + ")"

    @staticmethod
    def _is_dynamic_id(elem_id: str) -> bool:
        """Return ``True`` if *elem_id* looks like a framework-generated dynamic ID.

        Patterns treated as dynamic:

        * Purely numeric IDs (``"42"``).
        * Short prefix + high numeric suffix, commonly emitted by
          Angular/Clarity (``clr-id-12``, ``_ngcontent-42``).

        Patterns treated as **stable** (not dynamic):

        * Descriptive IDs that happen to end in a small digit used for
          form positioning (``clr-form-control-1``, ``tab-panel-2``).
        * IDs without trailing digits.
        """
        if not elem_id:
            return False
        # Purely numeric -> always dynamic.
        if elem_id.isdigit():
            return True
        m = re.search(r"(\d+)$", elem_id)
        if not m:
            return False
        numeric_suffix = m.group(1)
        prefix = elem_id[: m.start()]
        # Known framework-generated patterns (Clarity, Angular, etc.).
        if re.match(r"^(clr-id-|_ngcontent-|_nghost-|cdk-|mat-)", elem_id):
            return True
        # Long numeric suffix (>=3 digits) is almost certainly auto-generated.
        if len(numeric_suffix) >= 3:
            return True
        # Two-digit suffix with a very short/generic prefix -> likely dynamic.
        if len(numeric_suffix) >= 2 and len(prefix.rstrip("-_")) <= 4:
            return True
        return False

    @staticmethod
    def _extract_id_from_selector(selector: str) -> str:
        """Extract an element ID from a CSS selector.

        Examples::

            "#btnLogin"           → "btnLogin"
            "button#login-btn"    → "login-btn"
            ".some-class"         → ""
            "#user"               → "user"
        """
        m = re.search(r"#([\w-]+)", selector)
        return m.group(1) if m else ""

    @staticmethod
    def _extract_tag_from_selector(selector: str) -> str:
        """Extract a tag name from the beginning of a CSS selector.

        Examples::

            "button#login-btn"   → "button"
            "#user"              → ""
            "a[href*='settings']"→ "a"
            "input.form-control" → "input"
        """
        m = re.match(r"^([a-zA-Z][\w-]*)", selector)
        return m.group(1).lower() if m else ""

    @staticmethod
    def _extract_stable_id(selector: str) -> str | None:
        """Find a non-dynamic ID within a selector (for parent-based search).

        Skips IDs that look like framework-generated dynamic identifiers
        and very short IDs (<=3 chars).
        """
        if not selector:
            return None
        ids = re.findall(r"#([\w-]+)", selector)
        for id_val in ids:
            if WorkflowEngine._is_dynamic_id(id_val):
                continue
            if len(id_val) <= 3:
                continue
            return id_val
        return None

    def _intent_find_element(
        self, intent: str, action_type: str = "click",
        step_name: str = "", timeout: int = 30,
        failed_selector: str = "",
    ) -> Union[Locator, _MCPElement]:
        """Use the MCP element resolver to find an element by intent.

        The resolver takes an accessibility snapshot, sends it to the LLM
        with the intent description, and returns the matching ``ref`` ID.
        In MCP mode an :class:`_MCPElement` with that ref is returned
        directly.  In Playwright mode the ref is converted to a Locator.
        """
        ref, description = self._mcp_resolver.resolve_by_intent(
            intent=intent,
            action_type=action_type,
            step_name=step_name,
            timeout=timeout,
        )
        logger.info(
            "Intent resolution found ref=%s (%s) for intent: %s",
            ref, description, intent,
        )
        # Store the resolved ref so handlers can use MCP-based interaction
        # if the page object doesn't support direct locator access.
        self._last_resolved_ref = ref
        self._last_resolved_description = description

        # In MCP mode, return an _MCPElement directly — no Playwright Page.
        if self._is_mcp:
            return _MCPElement(
                self.driver, ref=ref, description=description,
            )

        # Try to build a Playwright locator from the description.
        # The description looks like 'textbox "Username"' or 'button "Log in"'.
        # We attempt to use Playwright's role-based locator.
        page = self._page
        try:
            parts = description.strip().split(" ", 1)
            role = parts[0] if parts else ""
            name = parts[1].strip('"\'') if len(parts) > 1 else ""
            if role and name:
                locator = page.get_by_role(role, name=name)
                if locator.count() > 0:
                    return locator.first
        except Exception:
            pass

        # Fallback: if we can't create a proper locator, use a broad text
        # search based on the element's accessible name.
        try:
            name_part = description.split('"')[1] if '"' in description else ""
            if name_part:
                locator = page.get_by_text(name_part, exact=True)
                if locator.count() > 0:
                    return locator.first
        except Exception:
            pass

        # Last resort: return a locator that may not resolve but lets
        # the caller proceed — the MCP ref is stored for MCP-aware handlers.
        logger.warning(
            "Could not build Playwright locator from intent resolution. "
            "MCP ref=%s is available via self._last_resolved_ref.",
            ref,
        )
        return page.locator(f"text={description}")

    def _find_element(self, selector: str, timeout: int) -> Union[Locator, _MCPElement]:
        """Locate a single element using CSS or XPath.

        In MCP mode, elements are located via JavaScript ``querySelector``
        and returned as :class:`_MCPElement` wrappers.

        If *selector* starts with ``/`` or ``(`` it is treated as XPath;
        otherwise CSS selector is assumed.  When a CSS selector that looks
        like an ID with dots (e.g. ``#foo.bar.baz``) is encountered, the
        selector is rewritten to an attribute selector ``[id="foo.bar.baz"]``
        to avoid escaping issues.

        Returns
        -------
        playwright.sync_api.Locator or _MCPElement
        """
        if self._is_mcp:
            return self._mcp_find_element(selector, timeout)
        page = self._page
        sel = self._to_playwright_selector(selector)
        locator = page.locator(sel)
        locator.wait_for(timeout=timeout * 1000)
        return locator

    def _mcp_find_element(self, selector: str, timeout: int) -> _MCPElement:
        """Locate an element in MCP mode using JS ``querySelector``.

        Waits up to *timeout* seconds for the element to appear in the
        DOM, then optionally tries to resolve an accessibility-tree ref
        for more reliable interaction.  Returns an :class:`_MCPElement`.
        """
        # Rewrite selectors that need special handling.
        sel = self._to_playwright_selector(selector)
        # For querySelector we need plain CSS — strip any Playwright prefix.
        css_sel = sel
        if css_sel.startswith("xpath="):
            # XPath: use document.evaluate instead of querySelector.
            xpath = css_sel[len("xpath="):]
            return self._mcp_find_element_xpath(xpath, timeout)
        # Attribute-selector rewrite already produces valid CSS.

        escaped = css_sel.replace("\\", "\\\\").replace("'", "\\'")

        deadline = time.time() + timeout
        while True:
            try:
                result = self.driver.evaluate(
                    f"!!document.querySelector('{escaped}')"
                )
                if "true" in result.lower():
                    elem = _MCPElement(self.driver, selector=css_sel)
                    # Try to attach an MCP ref for better interaction.
                    self._try_attach_ref(elem, css_sel)
                    return elem
            except Exception:
                pass
            if time.time() >= deadline:
                raise TimeoutError(
                    f"Element not found within {timeout}s: {selector}"
                )
            time.sleep(0.5)

    def _mcp_find_element_xpath(self, xpath: str, timeout: int) -> _MCPElement:
        """Locate an element in MCP mode using an XPath expression."""
        escaped = xpath.replace("\\", "\\\\").replace("'", "\\'")
        js_check = (
            f"!!document.evaluate('{escaped}', document, null, "
            "XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue"
        )
        deadline = time.time() + timeout
        while True:
            try:
                result = self.driver.evaluate(js_check)
                if "true" in result.lower():
                    # Build a CSS selector approximation for interaction.
                    # Fall back to a JS-based click via custom attribute.
                    tag_id = f"__mcp_xpath_{id(xpath) & 0xFFFF:04x}__"
                    self.driver.evaluate(
                        f"(() => {{ const n = document.evaluate('{escaped}',"
                        f" document, null, XPathResult.FIRST_ORDERED_NODE_TYPE,"
                        f" null).singleNodeValue;"
                        f" if (n) n.setAttribute('data-mcp-id', '{tag_id}');"
                        f" }})()"
                    )
                    return _MCPElement(
                        self.driver,
                        selector=f"[data-mcp-id='{tag_id}']",
                    )
            except Exception:
                pass
            if time.time() >= deadline:
                raise TimeoutError(
                    f"XPath element not found within {timeout}s: {xpath}"
                )
            time.sleep(0.5)

    def _try_attach_ref(self, elem: _MCPElement, css_sel: str) -> None:
        """Best-effort: look up an accessibility ref for *css_sel*."""
        try:
            info_json = self.driver.evaluate(
                f"(() => {{ const el = document.querySelector("
                f"'{css_sel.replace(chr(92), chr(92)*2).replace(chr(39), chr(92)+chr(39))}');"
                f" if (!el) return 'null';"
                f" const labels = el.labels"
                f"   ? Array.from(el.labels).map(l => l.textContent.trim())"
                f"   : [];"
                f" return JSON.stringify({{"
                f"   tag: el.tagName.toLowerCase(),"
                f"   type: (el.type||'').toLowerCase(),"
                f"   text: (el.textContent||'').trim().substring(0,200),"
                f"   ariaLabel: el.getAttribute('aria-label')||'',"
                f"   placeholder: el.placeholder||'',"
                f"   name: el.name||'',"
                f"   labels: labels"
                f" }}); }})()"
            )
            info = _json.loads(info_json) if info_json and info_json != "null" else {}
        except Exception:
            return

        snapshot = self.driver.snapshot()
        # Try finding a ref by various attributes.
        for text in [
            info.get("ariaLabel"),
            info.get("placeholder"),
            *(info.get("labels") or []),
            info.get("text", "")[:60],
        ]:
            if text:
                ref = self.driver.find_ref_by_text(text.strip(), snapshot)
                if ref:
                    elem._ref = ref
                    return

    def _try_selector(self, sel: str) -> Optional[Union[Locator, _MCPElement]]:
        """Try to find a visible element by CSS/XPath with dot-ID handling.

        Returns the Locator / _MCPElement or ``None``.
        """
        if not sel:
            return None
        if self._is_mcp:
            pw_sel = self._to_playwright_selector(sel)
            css_sel = pw_sel
            if css_sel.startswith("xpath="):
                return None  # XPath not supported in quick-check mode
            escaped = css_sel.replace("\\", "\\\\").replace("'", "\\'")
            try:
                result = self.driver.evaluate(
                    f"!!document.querySelector('{escaped}')"
                )
                if "true" in result.lower():
                    return _MCPElement(self.driver, selector=css_sel)
            except Exception:
                pass
            return None
        page = self._page
        pw_sel = self._to_playwright_selector(sel)
        try:
            locator = page.locator(pw_sel)
            if locator.is_visible():
                return locator
        except Exception:
            pass
        return None

    def _evaluate_condition(self, condition: str, params: dict) -> bool:
        """Evaluate a simple condition expression.

        Supported forms:

        * ``"true"`` / ``"false"`` -- literal booleans.
        * ``"{param}"`` -- truthy check on a parameter value.
        * ``"{param} == value"`` -- equality check.
        * ``"{param} != value"`` -- inequality check.

        Parameters
        ----------
        condition : str
            The raw condition string from the workflow YAML.
        params : dict
            Resolved parameter mapping.

        Returns
        -------
        bool
        """
        resolved = self._resolve_params(condition.strip(), params)

        if resolved.lower() == "true":
            return True
        if resolved.lower() == "false":
            return False

        for op, fn in (("!=", lambda a, b: a != b), ("==", lambda a, b: a == b)):
            if op in resolved:
                lhs, rhs = (s.strip() for s in resolved.split(op, 1))
                return fn(lhs, rhs)

        # Bare value -- truthy check.
        return bool(resolved)

    def _prepare_params(self, workflow: dict, user_params: dict) -> dict:
        """Merge user-supplied parameters with workflow defaults.

        Validates that all required parameters are present and coerces
        values to their declared types.

        Parameters
        ----------
        workflow : dict
            The full workflow definition.
        user_params : dict
            Parameters supplied at runtime.

        Returns
        -------
        dict
            Fully resolved and type-coerced parameter mapping.

        Raises
        ------
        ValueError
            If a required parameter is missing.
        """
        declared = workflow.get("parameters", {}) or {}
        resolved: dict[str, Any] = {}

        for name, spec in declared.items():
            spec = spec or {}
            required = spec.get("required", False)
            default = spec.get("default")
            param_type = spec.get("type", "string")

            if name in user_params:
                raw = user_params[name]
            elif default is not None:
                raw = default
            elif required:
                raise ValueError(
                    f"Required parameter '{name}' not provided and has no default."
                )
            else:
                continue

            resolved[name] = _coerce_param(raw, param_type)

        # Pass through any extra user parameters not declared in the schema.
        for name, value in user_params.items():
            if name not in resolved:
                resolved[name] = value

        return resolved

    @staticmethod
    def _validate_workflow(workflow: dict, filepath: str = "<unknown>") -> None:
        """Validate the top-level structure of a parsed workflow.

        Raises
        ------
        ValueError
            On any structural problem.
        """
        if not isinstance(workflow, dict):
            raise ValueError(
                f"Workflow file '{filepath}' did not parse to a mapping."
            )

        if "name" not in workflow:
            raise ValueError(
                f"Workflow file '{filepath}' is missing a 'name' field."
            )

        steps = workflow.get("steps")
        if not steps or not isinstance(steps, list):
            raise ValueError(
                f"Workflow file '{filepath}' must contain a non-empty 'steps' list."
            )

        for idx, step in enumerate(steps):
            action = step.get("action", "")
            if action not in _VALID_ACTIONS:
                raise ValueError(
                    f"Step {idx} ('{step.get('name', '?')}') in '{filepath}' "
                    f"has invalid action '{action}'. "
                    f"Must be one of: {', '.join(sorted(_VALID_ACTIONS))}."
                )
            on_failure = step.get("on_failure", "abort")
            if on_failure not in _VALID_ON_FAILURE:
                raise ValueError(
                    f"Step {idx} ('{step.get('name', '?')}') in '{filepath}' "
                    f"has invalid on_failure '{on_failure}'. "
                    f"Must be one of: {', '.join(sorted(_VALID_ON_FAILURE))}."
                )

        for name, spec in (workflow.get("parameters") or {}).items():
            if spec and spec.get("type") and spec["type"] not in _VALID_PARAM_TYPES:
                raise ValueError(
                    f"Parameter '{name}' in '{filepath}' has invalid type "
                    f"'{spec['type']}'. Must be one of: "
                    f"{', '.join(sorted(_VALID_PARAM_TYPES))}."
                )
