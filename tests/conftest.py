"""Pytest configuration and shared fixtures."""

import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest


@pytest.fixture
def mock_config():
    """Create a mock configuration object."""
    config = MagicMock()
    config.idrac_host = "192.168.1.100"
    config.idrac_port = 443
    config.idrac_username = "root"
    config.idrac_password = "testpass"
    config.browser_headless = True
    config.browser_type = "chromium"
    config.browser_timeout = 30
    config.recording_dir = tempfile.mkdtemp()
    config.record_screenshots = False
    config.record_dom_snapshots = False
    config.record_min_interval = 0.5
    config.ai_model = "gpt-4o"
    config.ai_temperature = 0.2

    # Nested config objects for pydantic-style access
    config.browser = MagicMock()
    config.browser.type = "chromium"
    config.browser.headless = True
    config.browser.timeout = 30
    config.browser.window_size = [1920, 1080]
    config.browser.extra_args = ["--ignore-certificate-errors"]
    config.browser.backend = "playwright"

    config.ai = MagicMock()
    config.ai.openai_api_key = "test-key"
    config.ai.base_url = None
    config.ai.model = "gpt-4o"
    config.ai.temperature = 0.2
    config.ai.element_detection = True

    config.recording = MagicMock()
    config.recording.output_dir = tempfile.mkdtemp()
    config.recording.capture_screenshots = False
    config.recording.capture_dom = False
    config.recording.min_interval = 0.5

    config.logging = MagicMock()
    config.logging.level = "INFO"
    config.logging.file = ""

    config.idrac = MagicMock()
    config.idrac.host = "192.168.1.100"
    config.idrac.port = 443
    config.idrac.username = "root"
    config.idrac.password = "testpass"
    config.idrac.base_url = "https://192.168.1.100:443"

    config.mcp = MagicMock()
    config.mcp.server_command = "npx"
    config.mcp.server_args = ["@playwright/mcp@latest", "--ignore-https-errors"]

    return config


@pytest.fixture
def mock_driver():
    """Create a mock browser driver (wrapping a Playwright Page)."""
    driver = MagicMock()

    # driver.driver represents the Playwright Page object
    mock_page = MagicMock()
    mock_locator = MagicMock()
    mock_page.locator.return_value = mock_locator
    mock_page.goto = MagicMock()
    mock_page.url = "https://192.168.1.100/login.html"
    mock_page.content.return_value = "<html></html>"
    mock_page.evaluate = MagicMock(return_value=None)
    mock_page.screenshot = MagicMock()
    driver.driver = mock_page

    # BrowserDriver wrapper methods
    driver.navigate = MagicMock()
    driver.find_element = MagicMock()
    driver.find_elements = MagicMock()
    driver.execute_script = MagicMock()
    driver.wait_for_element = MagicMock()
    driver.wait_for_page_load = MagicMock()
    driver.get_page_source = MagicMock(return_value="<html></html>")
    driver.get_current_url = MagicMock(return_value="https://192.168.1.100/login.html")
    driver.take_screenshot = MagicMock()
    driver.get_dom_snapshot = MagicMock(return_value={})
    driver.inject_recorder_script = MagicMock()
    driver.get_recorded_actions = MagicMock(return_value=[])
    driver.clear_recorded_actions = MagicMock()
    driver.close = MagicMock()
    return driver


@pytest.fixture
def tmp_recordings_dir():
    """Create a temporary directory for recordings."""
    tmpdir = Path(tempfile.mkdtemp())
    return tmpdir
