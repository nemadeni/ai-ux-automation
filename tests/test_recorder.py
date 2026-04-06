"""Tests for the action recorder module."""

import json
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

from idrac_automation.recorder.action_recorder import (
    ActionRecorder,
    ActionType,
    RecordedAction,
    RecordingSession,
)


class TestRecordedAction:
    """Tests for RecordedAction dataclass."""

    def test_create_click_action(self):
        action = RecordedAction(
            action_type=ActionType.CLICK,
            timestamp="2025-01-01T00:00:00",
            target_selector="#btnLogin",
            target_id="btnLogin",
            target_tag="button",
            target_text="Log in",
            coordinates={"x": 100, "y": 200},
        )
        assert action.action_type == ActionType.CLICK
        assert action.target_selector == "#btnLogin"
        assert action.target_text == "Log in"

    def test_create_input_action(self):
        action = RecordedAction(
            action_type=ActionType.INPUT,
            timestamp="2025-01-01T00:00:01",
            target_selector="#user",
            target_id="user",
            target_tag="input",
            value="root",
        )
        assert action.action_type == ActionType.INPUT
        assert action.value == "root"

    def test_to_dict_roundtrip(self):
        action = RecordedAction(
            action_type=ActionType.NAVIGATE,
            timestamp="2025-01-01T00:00:00",
            url="https://192.168.1.100/login.html",
        )
        d = action.to_dict()
        assert isinstance(d, dict)
        assert d["action_type"] == "navigate"

        restored = RecordedAction.from_dict(d)
        assert restored.action_type == ActionType.NAVIGATE
        assert restored.url == action.url


class TestRecordingSession:
    """Tests for RecordingSession dataclass."""

    def test_create_session(self):
        session = RecordingSession(
            name="test-session",
            start_time="2025-01-01T00:00:00",
            end_time="",
            idrac_host="192.168.1.100",
            actions=[],
            metadata={"browser": "chrome"},
        )
        assert session.name == "test-session"
        assert session.idrac_host == "192.168.1.100"

    def test_session_serialization(self):
        actions = [
            RecordedAction(
                action_type=ActionType.CLICK,
                timestamp="2025-01-01T00:00:00",
                target_selector="#btnLogin",
            ),
            RecordedAction(
                action_type=ActionType.INPUT,
                timestamp="2025-01-01T00:00:01",
                target_selector="#user",
                value="root",
            ),
        ]
        session = RecordingSession(
            name="test-session",
            start_time="2025-01-01T00:00:00",
            end_time="2025-01-01T00:05:00",
            idrac_host="192.168.1.100",
            actions=actions,
            metadata={},
        )
        d = session.to_dict()
        assert len(d["actions"]) == 2

        restored = RecordingSession.from_dict(d)
        assert restored.name == "test-session"
        assert len(restored.actions) == 2
        assert restored.actions[0].action_type == ActionType.CLICK
        assert restored.actions[1].value == "root"


class TestActionRecorder:
    """Tests for ActionRecorder class."""

    def _make_config(self):
        config = MagicMock()
        config.recording_dir = tempfile.mkdtemp()
        config.record_screenshots = False
        config.record_dom_snapshots = False
        config.record_min_interval = 0.5
        config.idrac_host = "192.168.1.100"
        return config

    def test_save_and_load_recording(self):
        config = self._make_config()
        recorder = ActionRecorder(None, config)

        session = RecordingSession(
            name="save-test",
            start_time="2025-01-01T00:00:00",
            end_time="2025-01-01T00:05:00",
            idrac_host="192.168.1.100",
            actions=[
                RecordedAction(
                    action_type=ActionType.NAVIGATE,
                    timestamp="2025-01-01T00:00:00",
                    url="https://192.168.1.100",
                ),
                RecordedAction(
                    action_type=ActionType.CLICK,
                    timestamp="2025-01-01T00:00:05",
                    target_selector="#btnLogin",
                    target_text="Log in",
                ),
            ],
            metadata={"browser": "chrome"},
        )

        filepath = Path(config.recording_dir) / "test_recording.json"
        recorder.save_recording(session, str(filepath))

        assert filepath.exists()

        loaded = recorder.load_recording(str(filepath))
        assert loaded.name == "save-test"
        assert len(loaded.actions) == 2
        assert loaded.actions[0].action_type == ActionType.NAVIGATE
        assert loaded.actions[1].target_text == "Log in"

    def test_save_recording_creates_valid_json(self):
        config = self._make_config()
        recorder = ActionRecorder(None, config)

        session = RecordingSession(
            name="json-test",
            start_time="2025-01-01T00:00:00",
            end_time="2025-01-01T00:01:00",
            idrac_host="10.0.0.1",
            actions=[],
            metadata={},
        )

        filepath = Path(config.recording_dir) / "json_test.json"
        recorder.save_recording(session, str(filepath))

        raw = json.loads(filepath.read_text())
        assert raw["name"] == "json-test"
        assert isinstance(raw["actions"], list)


class TestActionTypes:
    """Tests for ActionType enum."""

    def test_all_action_types_exist(self):
        expected = [
            "click", "input", "select", "navigate", "scroll",
            "wait", "keyboard", "hover", "screenshot", "assert",
        ]
        for name in expected:
            assert ActionType(name) is not None

    def test_action_type_values(self):
        assert ActionType.CLICK.value == "click"
        assert ActionType.INPUT.value == "input"
        assert ActionType.NAVIGATE.value == "navigate"
