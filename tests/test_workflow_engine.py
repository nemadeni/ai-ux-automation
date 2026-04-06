"""Tests for the workflow engine module."""

import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import yaml

from idrac_automation.workflows.workflow_engine import (
    StepResult,
    WorkflowEngine,
    WorkflowResult,
)


def _make_config():
    config = MagicMock()
    config.idrac_host = "192.168.1.100"
    config.idrac_port = 443
    config.idrac_username = "root"
    config.idrac_password = "test"
    config.browser_headless = True
    config.recording_dir = tempfile.mkdtemp()
    return config


class TestWorkflowEngine:
    """Tests for WorkflowEngine."""

    def test_load_workflow(self):
        config = _make_config()
        engine = WorkflowEngine(None, None, config)

        workflow_content = {
            "name": "Test Workflow",
            "description": "A test workflow",
            "version": "1.0",
            "parameters": {
                "idrac_host": {
                    "type": "string",
                    "required": True,
                },
                "username": {
                    "type": "string",
                    "required": True,
                    "default": "root",
                },
            },
            "steps": [
                {
                    "name": "Navigate to iDRAC",
                    "action": "navigate",
                    "value": "https://{idrac_host}",
                },
                {
                    "name": "Enter username",
                    "action": "input",
                    "selector": "#user",
                    "value": "{username}",
                },
            ],
        }

        tmpfile = Path(tempfile.mkdtemp()) / "test_workflow.yaml"
        tmpfile.write_text(yaml.dump(workflow_content))

        loaded = engine.load_workflow(str(tmpfile))
        assert loaded["name"] == "Test Workflow"
        assert len(loaded["steps"]) == 2
        assert loaded["parameters"]["idrac_host"]["required"] is True

    def test_resolve_params(self):
        config = _make_config()
        engine = WorkflowEngine(None, None, config)

        params = {"host": "10.0.0.1", "user": "admin"}
        result = engine._resolve_params("https://{host}/login?user={user}", params)
        assert result == "https://10.0.0.1/login?user=admin"

    def test_resolve_params_missing_key(self):
        config = _make_config()
        engine = WorkflowEngine(None, None, config)

        params = {"host": "10.0.0.1"}
        result = engine._resolve_params("https://{host}/{missing}", params)
        assert "{missing}" in result

    def test_list_workflows(self):
        config = _make_config()
        engine = WorkflowEngine(None, None, config)

        tmpdir = Path(tempfile.mkdtemp())
        for i in range(3):
            wf = {
                "name": f"Workflow {i}",
                "description": f"Description {i}",
                "steps": [],
            }
            (tmpdir / f"wf_{i}.yaml").write_text(yaml.dump(wf))

        workflows = engine.list_workflows(str(tmpdir))
        assert len(workflows) == 3
        names = {w["name"] for w in workflows}
        assert "Workflow 0" in names
        assert "Workflow 1" in names
        assert "Workflow 2" in names


class TestStepResult:
    """Tests for StepResult dataclass."""

    def test_create_success(self):
        sr = StepResult(
            step_name="Click login",
            action="click",
            status="success",
            duration_seconds=0.5,
        )
        assert sr.status == "success"
        assert sr.error_message == ""

    def test_create_failure(self):
        sr = StepResult(
            step_name="Find element",
            action="click",
            status="failed",
            error_message="Element not found: #missing",
            duration_seconds=10.0,
        )
        assert sr.status == "failed"
        assert "not found" in sr.error_message


class TestWorkflowResult:
    """Tests for WorkflowResult dataclass."""

    def test_create_result(self):
        result = WorkflowResult(
            workflow_name="Test",
            status="completed",
            total_steps=5,
            completed_steps=5,
            failed_steps=0,
            skipped_steps=0,
            step_results=[],
            duration_seconds=30.0,
            parameters_used={"host": "10.0.0.1"},
        )
        assert result.status == "completed"
        assert result.total_steps == 5
