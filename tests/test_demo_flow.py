"""Tests for the three-step demo flow:

1. Explore/record using MCP → saves AgentSession + RecordingSession
2. Analyze recording → generates deterministic YAML workflow
3. Run the deterministic YAML workflow

These tests use mocked LLM / MCP backends and verify the data flows
correctly between each step.
"""

import json
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml

from idrac_automation.ai_engine.browser_agent import (
    AgentAction,
    AgentSession,
    agent_session_to_recording,
    load_agent_session,
    save_agent_session,
)
from idrac_automation.recorder.action_recorder import (
    ActionRecorder,
    ActionType,
    RecordedAction,
    RecordingSession,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def sample_agent_session():
    """Create a realistic agent session as produced by `explore`."""
    return AgentSession(
        name="agent_20250101_120000",
        goal="check system health on the dashboard",
        idrac_host="10.236.74.176",
        start_time="2025-01-01T12:00:00+00:00",
        end_time="2025-01-01T12:01:30+00:00",
        actions=[
            AgentAction(
                step_number=1,
                action_type="type",
                ref="e33",
                text="root",
                element_description='textbox "Username"',
                element_role="textbox",
                element_name="Username",
                llm_reasoning="Type the username to log in",
                timestamp="2025-01-01T12:00:05+00:00",
                success=True,
            ),
            AgentAction(
                step_number=2,
                action_type="type",
                ref="e39",
                text="calvin",
                element_description='textbox "Password"',
                element_role="textbox",
                element_name="Password",
                llm_reasoning="Type the password to log in",
                timestamp="2025-01-01T12:00:08+00:00",
                success=True,
            ),
            AgentAction(
                step_number=3,
                action_type="click",
                ref="e48",
                element_description='button "Log in"',
                element_role="button",
                element_name="Log in",
                llm_reasoning="Click the login button to authenticate",
                timestamp="2025-01-01T12:00:10+00:00",
                success=True,
            ),
            AgentAction(
                step_number=4,
                action_type="wait",
                value="3",
                llm_reasoning="Wait for dashboard to load",
                timestamp="2025-01-01T12:00:13+00:00",
                success=True,
            ),
            AgentAction(
                step_number=5,
                action_type="click",
                ref="e120",
                element_description='link "Dashboard"',
                element_role="link",
                element_name="Dashboard",
                llm_reasoning="Navigate to dashboard to check system health",
                timestamp="2025-01-01T12:00:16+00:00",
                success=True,
            ),
            AgentAction(
                step_number=6,
                action_type="done",
                llm_reasoning="Dashboard is visible with system health overview",
                timestamp="2025-01-01T12:00:20+00:00",
                success=True,
            ),
        ],
        status="completed",
        total_steps=6,
        model="gpt-4",
        final_summary="Successfully logged in and navigated to dashboard.",
    )


@pytest.fixture
def tmp_dir():
    """Temporary directory for test artifacts."""
    with tempfile.TemporaryDirectory() as d:
        yield Path(d)


# ---------------------------------------------------------------------------
# Step 1: Agent session → RecordingSession conversion
# ---------------------------------------------------------------------------

class TestStep1_ExploreAndRecord:
    """Verify that explore/record saves both AgentSession and RecordingSession."""

    def test_agent_session_to_recording_converts_all_actions(
        self, sample_agent_session
    ):
        """All agent actions should be converted to RecordedActions."""
        recording = agent_session_to_recording(sample_agent_session)

        assert isinstance(recording, RecordingSession)
        assert len(recording.actions) == len(sample_agent_session.actions)
        assert recording.idrac_host == sample_agent_session.idrac_host
        assert recording.name == sample_agent_session.name
        assert recording.start_time == sample_agent_session.start_time

    def test_agent_session_to_recording_maps_action_types(
        self, sample_agent_session
    ):
        """Agent action types should map to RecordedAction ActionType enums."""
        recording = agent_session_to_recording(sample_agent_session)

        # "type" → ActionType.INPUT
        assert recording.actions[0].action_type == ActionType.INPUT
        # "click" → ActionType.CLICK
        assert recording.actions[2].action_type == ActionType.CLICK
        # "wait" → ActionType.WAIT
        assert recording.actions[3].action_type == ActionType.WAIT
        # "done" → ActionType.ASSERT
        assert recording.actions[5].action_type == ActionType.ASSERT

    def test_agent_session_to_recording_preserves_metadata(
        self, sample_agent_session
    ):
        """Element descriptions and reasoning should be in metadata."""
        recording = agent_session_to_recording(sample_agent_session)

        meta = recording.actions[0].metadata
        assert meta["element_description"] == 'textbox "Username"'
        assert meta["reasoning"] == "Type the username to log in"
        assert meta["ref"] == "e33"
        assert meta["agent_step"] == 1

    def test_save_and_load_agent_session(self, sample_agent_session, tmp_dir):
        """AgentSession should round-trip through save/load."""
        path = tmp_dir / "agent.json"
        save_agent_session(sample_agent_session, str(path))
        loaded = load_agent_session(str(path))

        assert loaded.goal == sample_agent_session.goal
        assert loaded.status == sample_agent_session.status
        assert len(loaded.actions) == len(sample_agent_session.actions)
        assert loaded.actions[0].ref == "e33"

    def test_save_recording_session(self, sample_agent_session, tmp_dir):
        """Converted RecordingSession should save and reload correctly."""
        recording = agent_session_to_recording(sample_agent_session)
        rec_path = tmp_dir / "recording.json"

        ActionRecorder.save_recording(recording, str(rec_path))
        loaded = ActionRecorder.load_recording(str(rec_path))

        assert loaded.name == recording.name
        assert len(loaded.actions) == len(recording.actions)
        assert loaded.actions[0].action_type == ActionType.INPUT

    def test_recording_metadata_has_goal(self, sample_agent_session):
        """RecordingSession metadata should carry the agent's goal."""
        recording = agent_session_to_recording(sample_agent_session)

        assert recording.metadata["goal"] == sample_agent_session.goal
        assert recording.metadata["status"] == "completed"


# ---------------------------------------------------------------------------
# Step 2: Analyze command detects AgentSession format
# ---------------------------------------------------------------------------

class TestStep2_AnalyzeDetectsFormat:
    """Verify that the analyze pipeline handles both JSON formats."""

    def test_agent_session_json_has_goal_key(
        self, sample_agent_session, tmp_dir
    ):
        """AgentSession JSON files have 'goal' and 'status' keys."""
        path = tmp_dir / "agent.json"
        save_agent_session(sample_agent_session, str(path))

        with open(path, "r") as f:
            data = json.load(f)

        assert "goal" in data
        assert "status" in data
        # RecordingSession does NOT have these keys
        assert "actions" in data

    def test_recording_session_json_lacks_goal_key(
        self, sample_agent_session, tmp_dir
    ):
        """RecordingSession JSON files do NOT have 'goal' key."""
        recording = agent_session_to_recording(sample_agent_session)
        path = tmp_dir / "recording.json"
        ActionRecorder.save_recording(recording, str(path))

        with open(path, "r") as f:
            data = json.load(f)

        assert "goal" not in data
        assert "name" in data
        assert "actions" in data

    def test_analyze_can_convert_agent_session(
        self, sample_agent_session, tmp_dir
    ):
        """analyze should be able to convert AgentSession to RecordingSession."""
        path = tmp_dir / "agent.json"
        save_agent_session(sample_agent_session, str(path))

        # Simulate what analyze does: detect format and convert
        with open(path, "r") as f:
            raw_data = json.load(f)

        if "goal" in raw_data and "status" in raw_data:
            agent_sess = load_agent_session(str(path))
            recording = agent_session_to_recording(agent_sess)
        else:
            recording = ActionRecorder.load_recording(str(path))

        assert isinstance(recording, RecordingSession)
        assert len(recording.actions) == 6
        assert recording.metadata["goal"] == "check system health on the dashboard"


# ---------------------------------------------------------------------------
# Step 2→3: Workflow YAML generation quality
# ---------------------------------------------------------------------------

class TestStep2_WorkflowYAMLQuality:
    """Verify that generated workflows include intent and proper selectors."""

    def test_fallback_yaml_includes_intent_from_metadata(
        self, sample_agent_session, tmp_dir
    ):
        """The fallback YAML generator should add intent fields."""
        from idrac_automation.ai_engine.action_analyzer import AnalysisResult
        from idrac_automation.ai_engine.workflow_generator import WorkflowGenerator

        recording = agent_session_to_recording(sample_agent_session)
        analysis = AnalysisResult(
            workflow_name="Check System Health",
            workflow_description="Login and check dashboard health",
            intent="Check system health on dashboard",
            steps_summary=["Login", "Navigate to dashboard"],
            key_pages=["Login", "Dashboard"],
            parameters={},
            confidence=0.9,
            suggested_optimizations=[],
            tags=["health", "dashboard"],
        )

        # Use the fallback generator directly (doesn't need LLM)
        mock_config = MagicMock()
        mock_config.ai.openai_api_key = "test"
        mock_config.ai.base_url = None
        mock_config.ai.model = "gpt-4"
        mock_config.ai.temperature = 0.1

        with patch("idrac_automation.ai_engine.workflow_generator.OpenAI"):
            generator = WorkflowGenerator(mock_config)

        yaml_content = generator._build_fallback_yaml(analysis, recording)
        parsed = yaml.safe_load(yaml_content)

        assert parsed["name"] == "Check System Health"
        # The "done" agent action is an internal signal with no target
        # element, so it is correctly excluded from the workflow steps.
        actionable = [
            a for a in recording.actions
            if a.action_type.value != "assert"
            or a.target_selector or a.target_id or a.target_text
        ]
        assert len(parsed["steps"]) == len(actionable)

        # Steps derived from MCP agent actions should have intent fields
        # (from element_description in metadata)
        username_step = parsed["steps"][0]
        assert "intent" in username_step, (
            f"Step should have intent field but got: {username_step}"
        )

    def test_fallback_yaml_skips_ref_selectors(
        self, sample_agent_session,
    ):
        """[ref=eXX] selectors from MCP sessions should NOT appear in YAML."""
        from idrac_automation.ai_engine.action_analyzer import AnalysisResult
        from idrac_automation.ai_engine.workflow_generator import WorkflowGenerator

        recording = agent_session_to_recording(sample_agent_session)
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

        mock_config = MagicMock()
        mock_config.ai.openai_api_key = "test"
        mock_config.ai.base_url = None
        mock_config.ai.model = "gpt-4"
        mock_config.ai.temperature = 0.1

        with patch("idrac_automation.ai_engine.workflow_generator.OpenAI"):
            generator = WorkflowGenerator(mock_config)

        yaml_content = generator._build_fallback_yaml(analysis, recording)
        parsed = yaml.safe_load(yaml_content)

        for step in parsed["steps"]:
            selector = step.get("selector", "")
            assert not selector.startswith("[ref="), (
                f"Step '{step['name']}' has ephemeral ref selector: {selector}"
            )


# ---------------------------------------------------------------------------
# Step 3: Workflow YAML is valid for WorkflowEngine
# ---------------------------------------------------------------------------

class TestStep3_WorkflowExecution:
    """Verify that generated YAML workflows can be loaded by WorkflowEngine."""

    def test_generated_yaml_has_required_structure(
        self, sample_agent_session
    ):
        """Generated YAML should have name, steps, parameters."""
        from idrac_automation.ai_engine.action_analyzer import AnalysisResult
        from idrac_automation.ai_engine.workflow_generator import WorkflowGenerator

        recording = agent_session_to_recording(sample_agent_session)
        analysis = AnalysisResult(
            workflow_name="Check System Health",
            workflow_description="Login and check dashboard health",
            intent="Check system health on dashboard",
            steps_summary=["Login", "Navigate to dashboard"],
            key_pages=["Login", "Dashboard"],
            parameters={},
            confidence=0.9,
            suggested_optimizations=[],
            tags=["health"],
        )

        mock_config = MagicMock()
        mock_config.ai.openai_api_key = "test"
        mock_config.ai.base_url = None
        mock_config.ai.model = "gpt-4"
        mock_config.ai.temperature = 0.1

        with patch("idrac_automation.ai_engine.workflow_generator.OpenAI"):
            generator = WorkflowGenerator(mock_config)

        yaml_content = generator._build_fallback_yaml(analysis, recording)
        parsed = yaml.safe_load(yaml_content)

        # Required fields for WorkflowEngine.load_workflow()
        assert "name" in parsed
        assert "steps" in parsed
        assert isinstance(parsed["steps"], list)
        assert len(parsed["steps"]) > 0

        # Every step needs a valid action
        valid_actions = {
            "navigate", "click", "input", "select",
            "wait", "screenshot", "assert", "conditional", "script",
        }
        for step in parsed["steps"]:
            assert "name" in step
            assert "action" in step
            assert step["action"] in valid_actions, (
                f"Invalid action '{step['action']}' in step '{step['name']}'"
            )

    def test_generated_yaml_parameters_include_builtins(
        self, sample_agent_session
    ):
        """Generated workflow should include idrac_host, username, password params."""
        from idrac_automation.ai_engine.action_analyzer import AnalysisResult
        from idrac_automation.ai_engine.workflow_generator import WorkflowGenerator

        recording = agent_session_to_recording(sample_agent_session)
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

        mock_config = MagicMock()
        mock_config.ai.openai_api_key = "test"
        mock_config.ai.base_url = None
        mock_config.ai.model = "gpt-4"
        mock_config.ai.temperature = 0.1

        with patch("idrac_automation.ai_engine.workflow_generator.OpenAI"):
            generator = WorkflowGenerator(mock_config)

        yaml_content = generator._build_fallback_yaml(analysis, recording)
        parsed = yaml.safe_load(yaml_content)

        assert "parameters" in parsed
        assert "idrac_host" in parsed["parameters"]
        assert "username" in parsed["parameters"]
        assert "password" in parsed["parameters"]

    def test_workflow_yaml_saves_and_loads(
        self, sample_agent_session, tmp_dir
    ):
        """Generated YAML should save to disk and be loadable."""
        from idrac_automation.ai_engine.action_analyzer import AnalysisResult
        from idrac_automation.ai_engine.workflow_generator import WorkflowGenerator

        recording = agent_session_to_recording(sample_agent_session)
        analysis = AnalysisResult(
            workflow_name="Check System Health",
            workflow_description="Login and check dashboard health",
            intent="Check system health",
            steps_summary=[],
            key_pages=[],
            parameters={},
            confidence=0.9,
            suggested_optimizations=[],
            tags=[],
        )

        mock_config = MagicMock()
        mock_config.ai.openai_api_key = "test"
        mock_config.ai.base_url = None
        mock_config.ai.model = "gpt-4"
        mock_config.ai.temperature = 0.1

        with patch("idrac_automation.ai_engine.workflow_generator.OpenAI"):
            generator = WorkflowGenerator(mock_config)

        yaml_content = generator._build_fallback_yaml(analysis, recording)
        workflow_path = generator.save_workflow(
            yaml_content, "check_system_health", str(tmp_dir)
        )

        assert Path(workflow_path).exists()

        # Verify it can be parsed back
        with open(workflow_path, "r") as f:
            loaded = yaml.safe_load(f)

        assert loaded["name"] == "Check System Health"
        assert len(loaded["steps"]) > 0


# ---------------------------------------------------------------------------
# End-to-end: Full three-step data flow
# ---------------------------------------------------------------------------

class TestEndToEnd:
    """Integration test: explore → save → analyze → run."""

    def test_full_flow_data_integrity(self, sample_agent_session, tmp_dir):
        """Data should flow correctly through all three steps.

        Step 1: Agent session → save as both AgentSession + RecordingSession
        Step 2: Load recording → analyze → generate YAML
        Step 3: Load YAML → validate it can be executed
        """
        # --- Step 1: Save agent session + recording ---
        agent_path = tmp_dir / "session.json"
        rec_path = tmp_dir / "session_recording.json"

        save_agent_session(sample_agent_session, str(agent_path))

        recording = agent_session_to_recording(sample_agent_session)
        ActionRecorder.save_recording(recording, str(rec_path))

        assert agent_path.exists()
        assert rec_path.exists()

        # --- Step 2: Load and verify recording format ---
        loaded_recording = ActionRecorder.load_recording(str(rec_path))
        assert len(loaded_recording.actions) == 6
        assert loaded_recording.metadata["goal"] == sample_agent_session.goal

        # Verify agent session can also be loaded and converted
        with open(str(agent_path), "r") as f:
            raw = json.load(f)
        assert "goal" in raw  # Format detection works

        agent_sess = load_agent_session(str(agent_path))
        converted = agent_session_to_recording(agent_sess)
        assert len(converted.actions) == len(loaded_recording.actions)

        # --- Step 2b: Generate YAML workflow ---
        from idrac_automation.ai_engine.action_analyzer import AnalysisResult
        from idrac_automation.ai_engine.workflow_generator import WorkflowGenerator

        analysis = AnalysisResult(
            workflow_name="Check System Health",
            workflow_description="Login and navigate to dashboard",
            intent="Check system health",
            steps_summary=["Login", "Go to dashboard"],
            key_pages=["Login", "Dashboard"],
            parameters={},
            confidence=0.85,
            suggested_optimizations=[],
            tags=["health"],
        )

        mock_config = MagicMock()
        mock_config.ai.openai_api_key = "test"
        mock_config.ai.base_url = None
        mock_config.ai.model = "gpt-4"
        mock_config.ai.temperature = 0.1

        with patch("idrac_automation.ai_engine.workflow_generator.OpenAI"):
            generator = WorkflowGenerator(mock_config)

        yaml_content = generator._build_fallback_yaml(analysis, loaded_recording)
        workflow_path = generator.save_workflow(
            yaml_content, "check_system_health", str(tmp_dir)
        )

        # --- Step 3: Load YAML and validate structure ---
        with open(workflow_path, "r") as f:
            workflow = yaml.safe_load(f)

        assert workflow["name"] == "Check System Health"
        assert len(workflow["steps"]) > 0
        assert "parameters" in workflow
        assert "idrac_host" in workflow["parameters"]

        # Steps that came from MCP agent should have intent fields
        steps_with_intent = [s for s in workflow["steps"] if "intent" in s]
        assert len(steps_with_intent) > 0, (
            "At least some steps should have intent fields for MCP fallback"
        )

        # No ephemeral [ref=eXX] selectors
        for step in workflow["steps"]:
            sel = step.get("selector", "")
            assert not sel.startswith("[ref="), (
                f"Found ephemeral ref selector in step: {step}"
            )
