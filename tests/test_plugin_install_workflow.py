"""Tests for the iDRAC plugin installation workflow.

Exercises the WorkflowEngine against the real
``idrac_plugin_installation.yaml`` with mocked Playwright objects,
covering navigation, clicks, file uploads, JS execution, waits,
retry logic, parameter resolution, and selector conversion.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from idrac_automation.workflows.workflow_engine import (
    WorkflowEngine,
    WorkflowResult,
)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

BUILTIN_DIR = (
    Path(__file__).resolve().parent.parent
    / "idrac_automation"
    / "workflows"
    / "builtin"
)
PLUGIN_YAML = BUILTIN_DIR / "idrac_plugin_installation.yaml"


# ---------------------------------------------------------------------------
# Mock helpers
# ---------------------------------------------------------------------------

def _make_mock_page(file_input_selectors=None):
    """Create a mock Playwright Page with per-selector Locator caching.

    Args:
        file_input_selectors: set of CSS selectors whose locators behave
            as ``<input type="file">`` (tagName=INPUT, type=file).
    """
    file_input_selectors = file_input_selectors or set()
    page = MagicMock()
    page.url = "https://10.236.74.172/restgui/start.html"
    page.goto = MagicMock()
    page.wait_for_load_state = MagicMock()
    page.reload = MagicMock()
    page.evaluate = MagicMock(return_value=None)
    page.screenshot = MagicMock()

    _locator_cache: dict[str, MagicMock] = {}

    def _make_locator(selector):
        if selector in _locator_cache:
            return _locator_cache[selector]

        loc = MagicMock()
        loc.wait_for = MagicMock()
        loc.click = MagicMock()
        loc.fill = MagicMock()
        loc.set_input_files = MagicMock()
        loc.select_option = MagicMock()
        loc.is_visible = MagicMock(return_value=True)
        loc.text_content = MagicMock(return_value="OK")

        is_file = selector in file_input_selectors

        def _evaluate(expr):
            if "tagName" in expr:
                return "INPUT" if is_file else "DIV"
            if "type" in expr or ".type" in expr:
                return "file" if is_file else ""
            return None

        loc.evaluate = MagicMock(side_effect=_evaluate)
        _locator_cache[selector] = loc
        return loc

    page.locator = MagicMock(side_effect=_make_locator)
    return page


def _make_engine(page, config=None):
    """Create a WorkflowEngine wrapping a mock Page."""
    driver = MagicMock()
    driver.driver = page
    # Ensure the engine does NOT treat this as MCP mode.
    # WorkflowEngine._is_mcp checks ``hasattr(driver, "_call_tool")``;
    # MagicMock responds True to any hasattr, so delete it explicitly.
    del driver._call_tool
    locator_helper = MagicMock()

    if config is None:
        config = MagicMock()
        config.recording = MagicMock()
        config.recording.output_dir = "/tmp/test_screenshots"
        config.browser = MagicMock()
        config.browser.timeout = 30
        # Force the Pydantic-style config path in __init__
        del config.get

    return WorkflowEngine(driver, locator_helper, config)


# ===================================================================
# Tests: _to_playwright_selector
# ===================================================================

class TestSelectorConversion:
    """Test _to_playwright_selector() handles iDRAC-specific patterns."""

    @pytest.fixture
    def engine(self):
        return _make_engine(_make_mock_page())

    def test_plain_css_id(self, engine):
        assert engine._to_playwright_selector("#btnLogin") == "#btnLogin"

    def test_xpath_absolute(self, engine):
        assert engine._to_playwright_selector("//*[@id='foo']") == "xpath=//*[@id='foo']"

    def test_xpath_parenthesised(self, engine):
        assert engine._to_playwright_selector("(//div)[1]") == "xpath=(//div)[1]"

    def test_dot_id_converted(self, engine):
        sel = "#maintenance.systemupdate.manualupdate.singleupdate.upload"
        expected = '[id="maintenance.systemupdate.manualupdate.singleupdate.upload"]'
        assert engine._to_playwright_selector(sel) == expected

    def test_class_selector_passthrough(self, engine):
        assert engine._to_playwright_selector(".spinner_overlay") == ".spinner_overlay"

    def test_attribute_selector_passthrough(self, engine):
        assert engine._to_playwright_selector("input[type='file']") == "input[type='file']"

    def test_compound_css_no_dot_id(self, engine):
        sel = "button.btn.btn-primary"
        # Not an ID selector (no #), so dots are class selectors — passthrough
        assert engine._to_playwright_selector(sel) == sel


# ===================================================================
# Tests: Plugin Installation Workflow (end-to-end)
# ===================================================================

class TestPluginInstallWorkflow:
    """End-to-end test: load and execute the real plugin install YAML."""

    @pytest.fixture
    def engine_and_page(self):
        file_selectors = {"input[type='file']"}
        page = _make_mock_page(file_input_selectors=file_selectors)
        engine = _make_engine(page)
        return engine, page

    def test_load_workflow(self, engine_and_page):
        """The real YAML loads and validates without error."""
        engine, _ = engine_and_page
        wf = engine.load_workflow(str(PLUGIN_YAML))
        assert wf["name"] == "iDRAC Plugin Installation"
        assert len(wf["steps"]) == 24
        assert "idrac_host" in wf["parameters"]
        assert "password" in wf["parameters"]
        assert "plugin_file_path" in wf["parameters"]

    @patch("time.sleep")
    def test_execute_all_steps_succeed(self, _sleep, engine_and_page):
        """Execute with default params — all 24 steps should succeed."""
        engine, page = engine_and_page
        wf = engine.load_workflow(str(PLUGIN_YAML))
        result = engine.execute_workflow(wf)

        assert isinstance(result, WorkflowResult)
        assert result.workflow_name == "iDRAC Plugin Installation"
        assert result.total_steps == 24
        assert result.status == "completed"
        assert result.failed_steps == 0
        assert result.completed_steps == 24

    @patch("time.sleep")
    def test_navigate_calls_goto(self, _sleep, engine_and_page):
        """First step navigates to the iDRAC login page."""
        engine, page = engine_and_page
        wf = engine.load_workflow(str(PLUGIN_YAML))
        engine.execute_workflow(wf)

        page.goto.assert_called()
        first_url = page.goto.call_args_list[0][0][0]
        assert "10.236.74.172" in first_url
        assert "login" in first_url

    @patch("time.sleep")
    def test_file_input_uses_set_input_files(self, _sleep, engine_and_page):
        """Plugin file path is sent via set_input_files, not fill."""
        engine, page = engine_and_page
        wf = engine.load_workflow(str(PLUGIN_YAML))
        engine.execute_workflow(wf)

        file_locator = page.locator("input[type='file']")
        file_locator.set_input_files.assert_called()
        call_args = file_locator.set_input_files.call_args[0]
        assert "unsigned-idrac-fdo-client-packaging.sdk" in call_args[0]

    @patch("time.sleep")
    def test_file_input_click_skipped(self, _sleep, engine_and_page):
        """Click on file input is skipped to avoid native OS dialog."""
        engine, page = engine_and_page
        wf = engine.load_workflow(str(PLUGIN_YAML))
        engine.execute_workflow(wf)

        file_locator = page.locator("input[type='file']")
        file_locator.click.assert_not_called()

    @patch("time.sleep")
    def test_script_step_evaluates_js(self, _sleep, engine_and_page):
        """JS script for selecting data grid row runs via page.evaluate."""
        engine, page = engine_and_page
        wf = engine.load_workflow(str(PLUGIN_YAML))
        engine.execute_workflow(wf)

        page.evaluate.assert_called()
        js_calls = [str(c) for c in page.evaluate.call_args_list]
        assert any("def-dg-row" in c for c in js_calls)

    @patch("time.sleep")
    def test_dot_id_selector_rewritten(self, _sleep, engine_and_page):
        """Dot-containing IDs are rewritten to attribute selectors."""
        engine, page = engine_and_page
        wf = engine.load_workflow(str(PLUGIN_YAML))
        engine.execute_workflow(wf)

        locator_calls = [str(c) for c in page.locator.call_args_list]
        assert any('[id="maintenance.systemupdate' in c for c in locator_calls)

    @patch("time.sleep")
    def test_parameters_resolved_and_masked(self, _sleep, engine_and_page):
        """Default parameters are used; password is masked in result."""
        engine, page = engine_and_page
        wf = engine.load_workflow(str(PLUGIN_YAML))
        result = engine.execute_workflow(wf)

        assert result.parameters_used["username"] == "root"
        assert result.parameters_used["password"] == "***"
        assert result.parameters_used["idrac_host"] == "10.236.74.172"

    @patch("time.sleep")
    def test_custom_parameters_override(self, _sleep, engine_and_page):
        """Custom params override defaults and flow through to actions."""
        engine, page = engine_and_page
        wf = engine.load_workflow(str(PLUGIN_YAML))
        result = engine.execute_workflow(wf, params={
            "idrac_host": "192.168.1.50",
            "username": "admin",
            "password": "secret",
            "plugin_file_path": "/tmp/test.sdk",
            "plugin_name": "TestPlugin",
        })

        assert result.parameters_used["idrac_host"] == "192.168.1.50"
        assert result.parameters_used["username"] == "admin"
        first_url = page.goto.call_args_list[0][0][0]
        assert "192.168.1.50" in first_url

    @patch("time.sleep")
    def test_step_results_action_types(self, _sleep, engine_and_page):
        """Each step result records the correct action type."""
        engine, page = engine_and_page
        wf = engine.load_workflow(str(PLUGIN_YAML))
        result = engine.execute_workflow(wf)

        actions = {sr.action for sr in result.step_results}
        assert actions == {"navigate", "click", "input", "wait", "script"}

    @patch("time.sleep")
    def test_wait_steps_call_sleep(self, mock_sleep, engine_and_page):
        """Duration-based wait steps invoke time.sleep with correct values."""
        engine, page = engine_and_page
        wf = engine.load_workflow(str(PLUGIN_YAML))
        engine.execute_workflow(wf)

        sleep_values = [c[0][0] for c in mock_sleep.call_args_list]
        assert 10.0 in sleep_values
        assert 3.0 in sleep_values
        assert 30.0 in sleep_values

    @patch("time.sleep")
    def test_duration_tracked(self, _sleep, engine_and_page):
        """Workflow result includes a non-negative duration."""
        engine, page = engine_and_page
        wf = engine.load_workflow(str(PLUGIN_YAML))
        result = engine.execute_workflow(wf)
        assert result.duration_seconds >= 0


# ===================================================================
# Tests: Retry and error handling
# ===================================================================

class TestRetryLogic:
    """Test execute_step retry/skip/abort behaviour."""

    @patch("time.sleep")
    def test_retry_on_click_failure(self, _sleep):
        """Steps with on_failure=retry are retried until success."""
        page = _make_mock_page()
        engine = _make_engine(page)

        # Pre-warm cache so the engine gets the same locator
        loc = page.locator("#test_button")
        # Attempt 1: click() fails, force-click also fails → retry
        # Attempt 2: click() succeeds
        loc.click.side_effect = [
            Exception("click failed"),
            Exception("force also failed"),
            None,
        ]
        loc.evaluate.side_effect = lambda expr: "DIV" if "tagName" in expr else ""

        step = {
            "name": "retry_click",
            "action": "click",
            "selector": "#test_button",
            "on_failure": "retry",
            "retry_count": 3,
            "retry_delay": 0,
        }

        result = engine.execute_step(step, {})
        assert result.status == "success"

    @patch("time.sleep")
    def test_abort_stops_workflow(self, _sleep):
        """execute_workflow aborts when a step fails with on_failure=abort."""
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

        page = _make_mock_page()
        engine = _make_engine(page)

        # Make the element locator fail
        fail_loc = page.locator("#missing")
        fail_loc.wait_for.side_effect = PlaywrightTimeoutError("timeout")

        workflow = {
            "name": "test_abort",
            "steps": [
                {"name": "will_fail", "action": "click",
                 "selector": "#missing", "on_failure": "abort",
                 "timeout": 0},
                {"name": "never_reached", "action": "navigate",
                 "url": "https://example.com"},
            ],
        }

        result = engine.execute_workflow(workflow)
        assert result.status == "failed"
        assert result.failed_steps >= 1
        assert len(result.step_results) == 1

    @patch("time.sleep")
    def test_skip_continues_workflow(self, _sleep):
        """Steps with on_failure=skip let the workflow continue."""
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

        page = _make_mock_page()
        engine = _make_engine(page)

        fail_loc = page.locator("#missing")
        fail_loc.wait_for.side_effect = PlaywrightTimeoutError("timeout")

        workflow = {
            "name": "test_skip",
            "steps": [
                {"name": "will_fail", "action": "click",
                 "selector": "#missing", "on_failure": "skip",
                 "timeout": 0},
                {"name": "should_run", "action": "navigate",
                 "url": "https://example.com"},
            ],
        }

        result = engine.execute_workflow(workflow)
        assert len(result.step_results) == 2
        assert result.step_results[0].status == "failed"
        assert result.step_results[1].status == "success"
        assert result.status == "partial"

    @patch("time.sleep")
    def test_retry_with_page_refresh(self, _sleep):
        """retry_refresh=true triggers page.reload between attempts."""
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

        page = _make_mock_page()
        engine = _make_engine(page)

        loc = page.locator("#target")
        attempt = [0]

        def _wait_for(**kwargs):
            attempt[0] += 1
            # Fail for the first 2 calls (one full cascade pass:
            # Strategy 1=ID and Strategy 2=CSS both use '#target').
            if attempt[0] <= 2:
                raise PlaywrightTimeoutError("not yet")

        loc.wait_for.side_effect = _wait_for
        loc.evaluate.side_effect = lambda expr: "DIV" if "tagName" in expr else ""

        step = {
            "name": "retry_refresh_step",
            "action": "click",
            "selector": "#target",
            "on_failure": "retry",
            "retry_count": 3,
            "retry_delay": 1,
            "retry_refresh": True,
            "timeout": 0,
        }

        result = engine.execute_step(step, {})
        assert result.status == "success"
        page.reload.assert_called()


# ===================================================================
# Tests: Individual step handlers
# ===================================================================

class TestStepHandlers:
    """Test individual _handle_* methods via execute_step."""

    @patch("time.sleep")
    def test_navigate(self, _sleep):
        page = _make_mock_page()
        engine = _make_engine(page)

        step = {"name": "nav", "action": "navigate",
                "url": "https://idrac.local/dashboard"}
        result = engine.execute_step(step, {})

        assert result.status == "success"
        page.goto.assert_called_with("https://idrac.local/dashboard")

    @patch("time.sleep")
    def test_input_fill(self, _sleep):
        """Regular input uses locator.fill()."""
        page = _make_mock_page()
        engine = _make_engine(page)

        loc = page.locator("#user")
        loc.evaluate.side_effect = lambda expr: (
            "INPUT" if "tagName" in expr else "text"
        )

        step = {"name": "type_user", "action": "input",
                "selector": "#user", "value": "root"}
        result = engine.execute_step(step, {})

        assert result.status == "success"
        loc.fill.assert_called_with("root")

    @patch("time.sleep")
    def test_input_file(self, _sleep):
        """File input uses locator.set_input_files()."""
        page = _make_mock_page(file_input_selectors={"input[type='file']"})
        engine = _make_engine(page)

        step = {"name": "upload", "action": "input",
                "selector": "input[type='file']", "value": "/tmp/plugin.sdk"}
        result = engine.execute_step(step, {})

        assert result.status == "success"
        file_loc = page.locator("input[type='file']")
        file_loc.set_input_files.assert_called_with("/tmp/plugin.sdk")

    @patch("time.sleep")
    def test_select_option(self, _sleep):
        page = _make_mock_page()
        engine = _make_engine(page)

        step = {"name": "pick", "action": "select",
                "selector": "#dropdown", "value": "Option A"}
        result = engine.execute_step(step, {})

        assert result.status == "success"
        loc = page.locator("#dropdown")
        loc.select_option.assert_called_with(label="Option A")

    @patch("time.sleep")
    def test_wait_duration(self, mock_sleep):
        page = _make_mock_page()
        engine = _make_engine(page)

        step = {"name": "pause", "action": "wait", "seconds": 5}
        result = engine.execute_step(step, {})

        assert result.status == "success"
        mock_sleep.assert_called_with(5.0)

    @patch("time.sleep")
    def test_wait_selector(self, _sleep):
        page = _make_mock_page()
        engine = _make_engine(page)

        step = {"name": "wait_el", "action": "wait",
                "selector": "#spinner", "timeout": 15}
        result = engine.execute_step(step, {})

        assert result.status == "success"
        loc = page.locator("#spinner")
        loc.wait_for.assert_called()

    @patch("time.sleep")
    def test_script(self, _sleep):
        page = _make_mock_page()
        engine = _make_engine(page)

        step = {"name": "run_js", "action": "script",
                "value": "document.title = 'test'"}
        result = engine.execute_step(step, {})

        assert result.status == "success"
        page.evaluate.assert_called_with("document.title = 'test'")

    @patch("time.sleep")
    def test_assert_visible(self, _sleep):
        page = _make_mock_page()
        engine = _make_engine(page)

        step = {"name": "check", "action": "assert",
                "selector": "#status", "type": "visible"}
        result = engine.execute_step(step, {})

        assert result.status == "success"

    @patch("time.sleep")
    def test_assert_text_contains(self, _sleep):
        page = _make_mock_page()
        engine = _make_engine(page)

        loc = page.locator("#msg")
        loc.text_content.return_value = "Installation successful"

        step = {"name": "check_text", "action": "assert", "selector": "#msg",
                "type": "text_contains", "value": "successful"}
        result = engine.execute_step(step, {})

        assert result.status == "success"

    @patch("time.sleep")
    def test_assert_text_equals(self, _sleep):
        page = _make_mock_page()
        engine = _make_engine(page)

        loc = page.locator("#msg")
        loc.text_content.return_value = "Done"

        step = {"name": "exact", "action": "assert", "selector": "#msg",
                "type": "text_equals", "value": "Done"}
        result = engine.execute_step(step, {})

        assert result.status == "success"

    @patch("time.sleep")
    def test_screenshot(self, _sleep, tmp_path):
        page = _make_mock_page()
        config = MagicMock()
        config.recording = MagicMock()
        config.recording.output_dir = str(tmp_path)
        config.browser = MagicMock()
        config.browser.timeout = 30
        del config.get
        engine = _make_engine(page, config)

        step = {"name": "snap", "action": "screenshot", "value": "result.png"}
        result = engine.execute_step(step, {})

        assert result.status == "success"
        page.screenshot.assert_called_once()


# ===================================================================
# Tests: Workflow validation
# ===================================================================

class TestWorkflowValidation:
    """Test _validate_workflow catches invalid workflows."""

    @pytest.fixture
    def engine(self):
        return _make_engine(_make_mock_page())

    def test_missing_name_raises(self, engine, tmp_path):
        bad_yaml = tmp_path / "bad.yaml"
        bad_yaml.write_text(
            "steps:\n- name: x\n  action: click\n  selector: '#a'\n"
        )
        with pytest.raises(ValueError, match="(?i)name"):
            engine.load_workflow(str(bad_yaml))

    def test_no_steps_raises(self, engine, tmp_path):
        bad_yaml = tmp_path / "bad.yaml"
        bad_yaml.write_text("name: empty\nsteps: []\n")
        with pytest.raises(ValueError, match="(?i)step"):
            engine.load_workflow(str(bad_yaml))

    def test_invalid_action_raises(self, engine, tmp_path):
        bad_yaml = tmp_path / "bad.yaml"
        bad_yaml.write_text(
            "name: bad\nsteps:\n- name: x\n  action: explode\n  selector: '#a'\n"
        )
        with pytest.raises(ValueError, match="(?i)action"):
            engine.load_workflow(str(bad_yaml))

    def test_real_yaml_is_valid(self, engine):
        """The real plugin installation YAML passes validation."""
        wf = engine.load_workflow(str(PLUGIN_YAML))
        assert wf is not None
        assert wf["name"] == "iDRAC Plugin Installation"
