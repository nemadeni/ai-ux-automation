"""Tests verifying that reusable workflows execute deterministically.

These tests ensure that:
1. The recording pipeline captures enough DOM metadata so that every
   actionable workflow step has at least one deterministic locator
   (id, selector, xpath, or text) — never relying solely on the
   LLM intent-based fallback (strategy 7).
2. The fallback YAML builder always emits deterministic locators.
3. The workflow engine's 7-strategy cascade resolves well-formed
   steps without reaching strategy 7.
"""

import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml

from idrac_automation.ai_engine.browser_agent import (
    AgentAction,
    AgentSession,
    _build_attr_selector,
    agent_session_to_recording,
)
from idrac_automation.ai_engine.workflow_generator import (
    WorkflowGenerator,
    _build_attr_selector_from_metadata,
)
from idrac_automation.workflows.workflow_engine import WorkflowEngine

# ======================================================================
# Fixtures
# ======================================================================

@pytest.fixture
def mock_wf_generator():
    """WorkflowGenerator with a mocked OpenAI client."""
    config = MagicMock()
    config.ai.openai_api_key = "test"
    config.ai.base_url = None
    config.ai.model = "gpt-4"
    config.ai.temperature = 0.1
    with patch("idrac_automation.ai_engine.workflow_generator.OpenAI"):
        return WorkflowGenerator(config)


@pytest.fixture
def mock_analysis():
    """Minimal AnalysisResult for tests."""
    from idrac_automation.ai_engine.action_analyzer import AnalysisResult
    return AnalysisResult(
        workflow_name="Test Workflow",
        workflow_description="Test",
        intent="Test",
        steps_summary=[],
        key_pages=[],
        parameters={},
        confidence=0.9,
        suggested_optimizations=[],
        tags=[],
    )


def _make_agent_session_with_dom(actions=None):
    """Create an AgentSession with rich DOM metadata on actions."""
    if actions is None:
        actions = [
            AgentAction(
                step_number=1,
                action_type="type",
                ref="e33",
                text="root",
                element_description='textbox "Username"',
                element_role="textbox",
                element_name="Username",
                llm_reasoning="Type the username",
                timestamp="2025-01-01T12:00:05+00:00",
                success=True,
                dom_selector="#clr-form-control-1",
                dom_id="clr-form-control-1",
                dom_xpath='//*[@id="clr-form-control-1"]',
                dom_tag="input",
                dom_classes=["clr-input"],
                dom_text="",
                dom_name_attr="username",
                dom_aria_label="Username",
                dom_placeholder="Enter username",
                dom_type="text",
            ),
            AgentAction(
                step_number=2,
                action_type="type",
                ref="e39",
                text="calvin",
                element_description='textbox "Password"',
                element_role="textbox",
                element_name="Password",
                llm_reasoning="Type the password",
                timestamp="2025-01-01T12:00:08+00:00",
                success=True,
                dom_selector="#clr-form-control-2",
                dom_id="clr-form-control-2",
                dom_xpath='//*[@id="clr-form-control-2"]',
                dom_tag="input",
                dom_classes=["clr-input"],
                dom_text="",
                dom_name_attr="password",
                dom_placeholder="Enter password",
                dom_type="password",
            ),
            AgentAction(
                step_number=3,
                action_type="click",
                ref="e48",
                element_description='button "Log in"',
                element_role="button",
                element_name="Log in",
                llm_reasoning="Click login button",
                timestamp="2025-01-01T12:00:10+00:00",
                success=True,
                dom_selector="button.btn-login",
                dom_id="",
                dom_xpath="//button[contains(@class,'btn-login')]",
                dom_tag="button",
                dom_classes=["btn-login", "btn", "btn-primary"],
                dom_text="Log in",
                dom_aria_label="",
                dom_name_attr="",
                dom_data_testid="login-btn",
            ),
            AgentAction(
                step_number=4,
                action_type="click",
                ref="e120",
                element_description='link "iDRAC Settings"',
                element_role="link",
                element_name="iDRAC Settings",
                llm_reasoning="Navigate to settings",
                timestamp="2025-01-01T12:00:15+00:00",
                success=True,
                dom_selector="div > div:nth-of-type(3) > a:nth-of-type(1)",
                dom_id="",
                dom_xpath="/html/body/div/div[3]/a[1]",
                dom_tag="a",
                dom_classes=["nav-link"],
                dom_text="iDRAC Settings",
                dom_aria_label="iDRAC Settings",
            ),
            AgentAction(
                step_number=5,
                action_type="click",
                ref="e150",
                element_description='tab "Plugins"',
                element_role="tab",
                element_name="Plugins",
                llm_reasoning="Click Plugins tab",
                timestamp="2025-01-01T12:00:18+00:00",
                success=True,
                dom_selector="button.def-tab-dynamic:nth-of-type(7)",
                dom_id="",
                dom_xpath="//button[7]",
                dom_tag="button",
                dom_classes=["def-tab-dynamic"],
                dom_text="Plugins",
            ),
            AgentAction(
                step_number=6,
                action_type="done",
                llm_reasoning="Plugins tab is now visible",
                timestamp="2025-01-01T12:00:20+00:00",
                success=True,
            ),
        ]
    return AgentSession(
        name="test_session",
        goal="navigate to plugins tab",
        idrac_host="10.0.0.1",
        start_time="2025-01-01T12:00:00+00:00",
        end_time="2025-01-01T12:01:00+00:00",
        actions=actions,
        status="completed",
        total_steps=len(actions),
        model="gpt-4",
        final_summary="Done",
    )


def _make_agent_session_no_dom():
    """Create an AgentSession where DOM metadata capture failed."""
    return _make_agent_session_with_dom(actions=[
        AgentAction(
            step_number=1,
            action_type="type",
            ref="e33",
            text="root",
            element_description='textbox "Username"',
            element_role="textbox",
            element_name="Username",
            llm_reasoning="Type username",
            timestamp="2025-01-01T12:00:05+00:00",
            success=True,
            # No dom_* fields — simulates capture failure
        ),
        AgentAction(
            step_number=2,
            action_type="click",
            ref="e48",
            element_description='button "Log in"',
            element_role="button",
            element_name="Log in",
            llm_reasoning="Click login",
            timestamp="2025-01-01T12:00:10+00:00",
            success=True,
            # No dom_* fields
        ),
        AgentAction(
            step_number=3,
            action_type="done",
            llm_reasoning="Done",
            timestamp="2025-01-01T12:00:15+00:00",
            success=True,
        ),
    ])


# ======================================================================
# 1. DOM metadata capture and _build_attr_selector
# ======================================================================

class TestBuildAttrSelector:
    """Test _build_attr_selector() preference order."""

    def test_prefers_data_testid(self):
        action = AgentAction(
            step_number=1, action_type="click",
            dom_tag="button",
            dom_data_testid="submit-btn",
            dom_name_attr="submit",
            dom_aria_label="Submit form",
        )
        result = _build_attr_selector(action)
        assert result == "button[data-testid='submit-btn']"

    def test_prefers_name_over_aria_label(self):
        action = AgentAction(
            step_number=1, action_type="click",
            dom_tag="input",
            dom_name_attr="username",
            dom_aria_label="Username field",
        )
        result = _build_attr_selector(action)
        assert result == "input[name='username']"

    def test_uses_aria_label_when_no_name(self):
        action = AgentAction(
            step_number=1, action_type="click",
            dom_tag="button",
            dom_aria_label="Close dialog",
        )
        result = _build_attr_selector(action)
        assert result == "button[aria-label='Close dialog']"

    def test_uses_placeholder_when_no_others(self):
        action = AgentAction(
            step_number=1, action_type="click",
            dom_tag="input",
            dom_placeholder="Search...",
        )
        result = _build_attr_selector(action)
        assert result == "input[placeholder='Search...']"

    def test_placeholder_defaults_to_input_tag(self):
        """When tag is empty but placeholder exists, default prefix is 'input'."""
        action = AgentAction(
            step_number=1, action_type="click",
            dom_placeholder="Type here",
        )
        result = _build_attr_selector(action)
        assert result == "input[placeholder='Type here']"

    def test_returns_empty_when_no_attrs(self):
        action = AgentAction(step_number=1, action_type="click", dom_tag="div")
        result = _build_attr_selector(action)
        assert result == ""

    def test_uses_wildcard_prefix_when_no_tag(self):
        action = AgentAction(
            step_number=1, action_type="click",
            dom_name_attr="field1",
        )
        result = _build_attr_selector(action)
        assert result == "*[name='field1']"


class TestBuildAttrSelectorFromMetadata:
    """Test _build_attr_selector_from_metadata() used by fallback builder."""

    def test_from_data_testid(self):
        meta = {"dom_data_testid": "my-btn"}
        assert _build_attr_selector_from_metadata(meta, "button") == "button[data-testid='my-btn']"

    def test_from_name(self):
        meta = {"dom_name_attr": "user"}
        assert _build_attr_selector_from_metadata(meta, "input") == "input[name='user']"

    def test_from_aria_label(self):
        meta = {"dom_aria_label": "Close"}
        assert _build_attr_selector_from_metadata(meta, "button") == "button[aria-label='Close']"

    def test_from_placeholder(self):
        meta = {"dom_placeholder": "Search"}
        assert _build_attr_selector_from_metadata(meta, "") == "input[placeholder='Search']"

    def test_returns_empty_when_no_attrs(self):
        assert _build_attr_selector_from_metadata({}, "div") == ""


# ======================================================================
# 2. agent_session_to_recording: DOM metadata propagation
# ======================================================================

class TestAgentSessionToRecording:
    """Verify that agent_session_to_recording() propagates DOM metadata."""

    def test_recording_uses_dom_text_over_aria_name(self):
        """When dom_text is available, it should be used as target_text."""
        session = _make_agent_session_with_dom()
        recording = agent_session_to_recording(session)

        # Action 3 (click Log in) has dom_text="Log in"
        login_click = recording.actions[2]
        assert login_click.target_text == "Log in"

    def test_recording_falls_back_to_element_name(self):
        """When dom_text is empty (input fields), use element_name."""
        session = _make_agent_session_with_dom()
        recording = agent_session_to_recording(session)

        # Action 1 (type username) has dom_text="" but element_name="Username"
        username_step = recording.actions[0]
        assert username_step.target_text == "Username"

    def test_recording_uses_id_selector_when_available(self):
        """When dom_id exists, selector should be #id."""
        session = _make_agent_session_with_dom()
        recording = agent_session_to_recording(session)

        username_step = recording.actions[0]
        assert username_step.target_selector == "#clr-form-control-1"
        assert username_step.target_id == "clr-form-control-1"

    def test_recording_uses_attr_selector_for_no_id_elements(self):
        """When dom_id is empty, try attribute-based selector."""
        session = _make_agent_session_with_dom()
        recording = agent_session_to_recording(session)

        # Action 3: login button has data-testid="login-btn", no ID
        login_click = recording.actions[2]
        assert login_click.target_selector == "button[data-testid='login-btn']"

    def test_recording_uses_aria_label_selector_for_nav(self):
        """Navigation link with aria-label gets attribute selector."""
        session = _make_agent_session_with_dom()
        recording = agent_session_to_recording(session)

        # Action 4: iDRAC Settings link — positional selector but has aria-label
        settings_link = recording.actions[3]
        assert settings_link.target_selector == "a[aria-label='iDRAC Settings']"

    def test_recording_preserves_xpath(self):
        session = _make_agent_session_with_dom()
        recording = agent_session_to_recording(session)

        assert recording.actions[0].target_xpath == '//*[@id="clr-form-control-1"]'

    def test_recording_preserves_tag(self):
        session = _make_agent_session_with_dom()
        recording = agent_session_to_recording(session)

        assert recording.actions[0].target_tag == "input"
        assert recording.actions[2].target_tag == "button"

    def test_recording_metadata_includes_dom_attrs(self):
        """Extra DOM attributes stored in metadata for downstream use."""
        session = _make_agent_session_with_dom()
        recording = agent_session_to_recording(session)

        meta = recording.actions[0].metadata
        assert meta["dom_name_attr"] == "username"
        assert meta["dom_aria_label"] == "Username"
        assert meta["dom_placeholder"] == "Enter username"
        assert meta["dom_type"] == "text"

    def test_no_dom_fallback_uses_ref(self):
        """When DOM capture failed, selector falls back to [ref=eXX]."""
        session = _make_agent_session_no_dom()
        recording = agent_session_to_recording(session)

        assert recording.actions[0].target_selector == "[ref=e33]"
        # target_text falls back to element_name
        assert recording.actions[0].target_text == "Username"


# ======================================================================
# 3. Fallback YAML builder: deterministic locators
# ======================================================================

class TestFallbackYAMLDeterministic:
    """Verify _build_fallback_yaml() always produces deterministic locators."""

    def test_every_element_step_has_deterministic_locator(
        self, mock_wf_generator, mock_analysis,
    ):
        """Every click/input/select/assert step must have at least one
        of selector, id, xpath, or text — not just intent.
        """
        session = _make_agent_session_with_dom()
        recording = agent_session_to_recording(session)
        yaml_content = mock_wf_generator._build_fallback_yaml(
            mock_analysis, recording,
        )
        parsed = yaml.safe_load(yaml_content)

        needs_element = {"click", "input", "select", "assert"}
        for step in parsed["steps"]:
            action = step["action"]
            if action not in needs_element:
                continue
            has_locator = any(
                step.get(k) for k in ("selector", "id", "xpath", "text")
            )
            assert has_locator, (
                f"Step '{step['name']}' (action={action}) has no deterministic "
                f"locator. Fields: {list(step.keys())}"
            )

    def test_no_ref_selectors_in_fallback(
        self, mock_wf_generator, mock_analysis,
    ):
        """Ephemeral [ref=eXX] selectors must not appear in generated YAML."""
        session = _make_agent_session_no_dom()
        recording = agent_session_to_recording(session)
        yaml_content = mock_wf_generator._build_fallback_yaml(
            mock_analysis, recording,
        )
        parsed = yaml.safe_load(yaml_content)

        for step in parsed["steps"]:
            sel = step.get("selector", "")
            assert not sel.startswith("[ref="), (
                f"Step '{step['name']}' has ephemeral ref: {sel}"
            )

    def test_no_ephemeral_ids_in_fallback(
        self, mock_wf_generator, mock_analysis,
    ):
        """Ephemeral MCP ref IDs like 'e12' must not appear as 'id' field."""
        session = _make_agent_session_no_dom()
        recording = agent_session_to_recording(session)
        yaml_content = mock_wf_generator._build_fallback_yaml(
            mock_analysis, recording,
        )
        parsed = yaml.safe_load(yaml_content)

        for step in parsed["steps"]:
            tid = step.get("id", "")
            if tid:
                assert not re.match(r'^e\d+$', tid), (
                    f"Step '{step['name']}' has ephemeral MCP ref ID: {tid}"
                )

    def test_xpath_emitted_as_separate_field(
        self, mock_wf_generator, mock_analysis,
    ):
        """XPath should be in 'xpath' field, not stuffed into 'selector'."""
        session = _make_agent_session_with_dom()
        recording = agent_session_to_recording(session)
        yaml_content = mock_wf_generator._build_fallback_yaml(
            mock_analysis, recording,
        )
        parsed = yaml.safe_load(yaml_content)

        # Find a step that has xpath data
        xpath_steps = [s for s in parsed["steps"] if s.get("xpath")]
        assert len(xpath_steps) > 0, "At least one step should have an xpath field"

    def test_attr_selector_replaces_positional_selector(
        self, mock_wf_generator, mock_analysis,
    ):
        """When DOM metadata has name/aria-label, it should replace positional selectors."""
        session = _make_agent_session_with_dom()
        recording = agent_session_to_recording(session)
        yaml_content = mock_wf_generator._build_fallback_yaml(
            mock_analysis, recording,
        )
        parsed = yaml.safe_load(yaml_content)

        # The iDRAC Settings link (action 4) has a positional dom_selector
        # but has aria-label="iDRAC Settings" — the recording should have
        # used the attribute selector.
        settings_step = None
        for step in parsed["steps"]:
            if "iDRAC Settings" in step.get("text", ""):
                settings_step = step
                break
        if settings_step and settings_step.get("selector"):
            sel = settings_step["selector"]
            assert "nth-of-type" not in sel, (
                f"Positional selector should have been replaced: {sel}"
            )

    def test_dom_metadata_enriches_text_and_tag(
        self, mock_wf_generator, mock_analysis,
    ):
        """Steps should include 'text' and 'tag' from DOM capture."""
        session = _make_agent_session_with_dom()
        recording = agent_session_to_recording(session)
        yaml_content = mock_wf_generator._build_fallback_yaml(
            mock_analysis, recording,
        )
        parsed = yaml.safe_load(yaml_content)

        # Login button step should have text and tag
        login_steps = [
            s for s in parsed["steps"]
            if s.get("text") == "Log in"
        ]
        assert len(login_steps) > 0, "Should have a step with text='Log in'"
        login = login_steps[0]
        assert login.get("tag") == "button"


# ======================================================================
# 4. Workflow engine: strategy 7 never reached for well-formed steps
# ======================================================================

def _make_mock_page():
    """Create a mock Playwright Page where locators always succeed."""
    page = MagicMock()
    page.url = "https://10.0.0.1/restgui/start.html"

    _locator_cache = {}

    def _make_locator(selector):
        if selector in _locator_cache:
            return _locator_cache[selector]
        loc = MagicMock()
        loc.wait_for = MagicMock()
        loc.click = MagicMock()
        loc.fill = MagicMock()
        loc.is_visible = MagicMock(return_value=True)
        loc.text_content = MagicMock(return_value="OK")
        loc.count = MagicMock(return_value=1)
        loc.first = loc

        def _evaluate(expr, *a, **kw):
            if "tagName" in expr:
                return "BUTTON"
            if "type" in expr:
                return "button"
            return None
        loc.evaluate = MagicMock(side_effect=_evaluate)
        _locator_cache[selector] = loc
        return loc

    page.locator = MagicMock(side_effect=_make_locator)
    page.goto = MagicMock()
    page.wait_for_load_state = MagicMock()
    page.evaluate = MagicMock(return_value=None)
    page.screenshot = MagicMock()
    page.reload = MagicMock()
    return page


def _make_engine(page, mcp_resolver=None):
    """Create a WorkflowEngine in Playwright (non-MCP) mode."""
    driver = MagicMock()
    driver.driver = page
    # Prevent MCP mode detection
    del driver._call_tool

    config = MagicMock()
    config.recording.output_dir = "/tmp/test_screenshots"
    config.browser.timeout = 30
    del config.get

    locator_helper = MagicMock()
    return WorkflowEngine(
        driver, locator_helper, config,
        mcp_element_resolver=mcp_resolver,
    )


class TestStrategy7NeverReached:
    """Verify that well-formed workflow steps resolve via strategies 1-6
    and never fall back to strategy 7 (LLM intent).
    """

    @patch("time.sleep")
    def test_step_with_id_resolves_via_strategy_1(self, mock_sleep):
        """A step with a valid 'id' field should resolve on strategy 1."""
        page = _make_mock_page()
        engine = _make_engine(page)

        step = {
            "name": "Click login button",
            "action": "click",
            "id": "btnLogin",
            "selector": "#btnLogin",
            "tag": "button",
            "text": "Log in",
            "intent": "The login submit button",
            "timeout": 5,
        }
        result = engine._find_element_for_step(step, {})
        assert result is not None
        # Strategy 1 uses #id selector
        page.locator.assert_any_call("#btnLogin")

    @patch("time.sleep")
    def test_step_with_css_resolves_via_strategy_2(self, mock_sleep):
        """A step with 'selector' should resolve on strategy 2."""
        page = _make_mock_page()
        engine = _make_engine(page)

        step = {
            "name": "Click button",
            "action": "click",
            "selector": "button.btn-primary",
            "text": "Submit",
            "intent": "The submit button",
            "timeout": 5,
        }
        result = engine._find_element_for_step(step, {})
        assert result is not None

    @patch("time.sleep")
    def test_step_with_xpath_resolves_via_strategy_3(self, mock_sleep):
        """A step with 'xpath' field should resolve on strategy 3."""
        page = _make_mock_page()
        engine = _make_engine(page)

        step = {
            "name": "Click element",
            "action": "click",
            "xpath": "//button[@type='submit']",
            "text": "Submit",
            "intent": "The submit button",
            "timeout": 5,
        }
        result = engine._find_element_for_step(step, {})
        assert result is not None

    @patch("time.sleep")
    def test_intent_not_triggered_when_selector_works(self, mock_sleep):
        """When strategies 1-6 succeed, strategy 7 should never run."""
        page = _make_mock_page()
        mock_resolver = MagicMock()
        engine = _make_engine(page, mcp_resolver=mock_resolver)

        step = {
            "name": "Click login",
            "action": "click",
            "selector": "#btnLogin",
            "id": "btnLogin",
            "tag": "button",
            "text": "Log in",
            "intent": "The login submit button",
            "timeout": 5,
        }
        engine._find_element_for_step(step, {})
        # MCP resolver should NOT have been called
        mock_resolver.resolve_by_intent.assert_not_called()

    @patch("time.sleep")
    def test_generated_workflow_steps_all_resolve_deterministically(
        self, mock_sleep,
    ):
        """Steps from a DOM-enriched recording should all resolve via 1-6."""
        session = _make_agent_session_with_dom()
        recording = agent_session_to_recording(session)

        config = MagicMock()
        config.ai.openai_api_key = "test"
        config.ai.base_url = None
        config.ai.model = "gpt-4"
        config.ai.temperature = 0.1

        with patch("idrac_automation.ai_engine.workflow_generator.OpenAI"):
            generator = WorkflowGenerator(config)

        from idrac_automation.ai_engine.action_analyzer import AnalysisResult
        analysis = AnalysisResult(
            workflow_name="Test",
            workflow_description="Test",
            intent="Test",
            steps_summary=[],
            key_pages=[],
            parameters={},
            confidence=0.9,
            suggested_optimizations=[],
            tags=[],
        )

        yaml_content = generator._build_fallback_yaml(analysis, recording)
        workflow = yaml.safe_load(yaml_content)

        page = _make_mock_page()
        mock_resolver = MagicMock()
        engine = _make_engine(page, mcp_resolver=mock_resolver)

        for step in workflow["steps"]:
            action = step["action"]
            if action == "navigate":
                continue
            if action == "wait" and step.get("seconds"):
                continue
            # Try to resolve the element
            try:
                result = engine._find_element_for_step(step, {})
                assert result is not None, (
                    f"Step '{step['name']}' failed to resolve"
                )
            except ValueError:
                # If it raises ValueError, that means all strategies failed.
                # This is acceptable only for "done" actions which shouldn't
                # be in the workflow.
                pytest.fail(
                    f"Step '{step['name']}' could not resolve via "
                    f"strategies 1-6. Fields: {list(step.keys())}"
                )

        # Verify strategy 7 was never invoked
        mock_resolver.resolve_by_intent.assert_not_called()


# ======================================================================
# 5. Builtin workflows: all have deterministic locators
# ======================================================================

class TestBuiltinWorkflowsDeterministic:
    """Verify that all builtin YAML workflows have deterministic locators."""

    @pytest.fixture(autouse=True)
    def _load_builtins(self):
        """Load all builtin workflow YAML files."""
        builtin_dir = (
            Path(__file__).parent.parent
            / "idrac_automation"
            / "workflows"
            / "builtin"
        )
        self.workflows = {}
        for path in builtin_dir.glob("*.yaml"):
            with open(path) as f:
                self.workflows[path.stem] = yaml.safe_load(f)

    def test_builtins_exist(self):
        assert len(self.workflows) > 0, "No builtin workflows found"

    def test_no_intent_only_steps(self):
        """No step should rely solely on 'intent' for element location."""
        needs_element = {"click", "input", "select", "assert"}
        for wf_name, workflow in self.workflows.items():
            for step in workflow.get("steps", []):
                action = step.get("action", "")
                if action not in needs_element:
                    continue
                has_locator = any(
                    step.get(k) for k in ("selector", "id", "xpath", "text")
                )
                assert has_locator, (
                    f"Builtin workflow '{wf_name}' step "
                    f"'{step.get('name', '?')}' has no deterministic locator"
                )

    def test_no_ephemeral_refs(self):
        """No builtin workflow should contain [ref=eXX] selectors."""
        for wf_name, workflow in self.workflows.items():
            for step in workflow.get("steps", []):
                sel = step.get("selector", "")
                assert "[ref=" not in sel, (
                    f"Builtin '{wf_name}' step '{step.get('name', '?')}' "
                    f"has ephemeral ref: {sel}"
                )
                tid = step.get("id", "")
                assert not re.match(r'^e\d+$', tid), (
                    f"Builtin '{wf_name}' step '{step.get('name', '?')}' "
                    f"has ephemeral ref ID: {tid}"
                )


# ======================================================================
# 6. Recording-generated workflows: all have deterministic locators
# ======================================================================

class TestRecordingWorkflowsDeterministic:
    """Verify that recording-generated YAML workflows in recordings/ dir
    have deterministic locators on every actionable step.
    """

    @pytest.fixture(autouse=True)
    def _load_recordings(self):
        recordings_dir = Path(__file__).parent.parent / "recordings"
        self.workflows = {}
        if recordings_dir.is_dir():
            for path in recordings_dir.glob("*.yaml"):
                with open(path) as f:
                    self.workflows[path.stem] = yaml.safe_load(f)

    def test_recordings_exist(self):
        assert len(self.workflows) > 0, "No recording workflows found"

    def test_no_intent_only_steps_in_recordings(self):
        """Every actionable step in recordings/*.yaml should have
        at least one deterministic locator (selector, id, xpath, or text),
        not relying solely on intent.
        """
        needs_element = {"click", "input", "select", "assert"}
        for wf_name, workflow in self.workflows.items():
            for step in workflow.get("steps", []):
                action = step.get("action", "")
                if action not in needs_element:
                    continue
                has_locator = any(
                    step.get(k) for k in ("selector", "id", "xpath", "text")
                )
                assert has_locator, (
                    f"Recording workflow '{wf_name}' step "
                    f"'{step.get('name', '?')}' has no deterministic locator. "
                    f"Fields: {list(step.keys())}"
                )


# ======================================================================
# 7. Post-LLM sanitisation in generate_workflow_yaml
# ======================================================================

class TestLLMYAMLSanitisation:
    """Verify that generate_workflow_yaml() strips ephemeral refs."""

    def test_llm_output_refs_stripped(self, mock_wf_generator, mock_analysis):
        """If LLM produces [ref=eXX] selectors, they should be stripped."""
        session = _make_agent_session_with_dom()
        recording = agent_session_to_recording(session)

        # Simulate LLM returning YAML with ephemeral refs
        bad_yaml = yaml.dump({
            "name": "Test",
            "steps": [
                {
                    "name": "Click login",
                    "action": "click",
                    "selector": "[ref=e48]",
                    "id": "e48",
                    "text": "Log in",
                    "intent": "Login button",
                },
                {
                    "name": "Type user",
                    "action": "input",
                    "selector": "#user",
                    "value": "root",
                },
            ],
        })

        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = bad_yaml
        mock_wf_generator._client.chat.completions.create.return_value = mock_response

        result = mock_wf_generator.generate_workflow_yaml(
            mock_analysis, recording,
        )
        parsed = yaml.safe_load(result)

        # The [ref=e48] selector should have been stripped
        click_step = parsed["steps"][0]
        assert click_step.get("selector", "") != "[ref=e48]", (
            "Ephemeral ref selector should have been stripped"
        )
        # The e48 ID should have been stripped
        assert click_step.get("id", "") != "e48", (
            "Ephemeral ref ID should have been stripped"
        )
        # The clean selector on step 2 should be preserved
        assert parsed["steps"][1].get("selector") == "#user"
