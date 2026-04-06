"""Configuration module for iDRAC Browser Automation.

Uses pydantic-settings to load configuration from environment variables,
.env file, and a fallback default.json config file.
"""

import json
import re
from pathlib import Path
from typing import List, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_CONFIG_PATH = _PROJECT_ROOT / "config" / "default.json"


def _load_default_json() -> dict:
    """Load default values from config/default.json if it exists."""
    if _DEFAULT_CONFIG_PATH.is_file():
        with open(_DEFAULT_CONFIG_PATH, "r", encoding="utf-8") as fh:
            return json.load(fh)
    return {}


_defaults = _load_default_json()


def _read_devin_model() -> str:
    """Read the AI model name from the Devin CLI configuration.

    Looks for ``~/.config/cognition/config.json`` and extracts the
    ``agent.model`` value.  Returns an empty string when the file is
    missing, unreadable, or does not contain the expected key.
    """
    devin_config_path = Path.home() / ".config" / "cognition" / "config.json"
    if not devin_config_path.is_file():
        return ""
    try:
        with open(devin_config_path, "r", encoding="utf-8") as fh:
            # Devin config supports JS-style comments; strip them for
            # stdlib json which does not.
            raw = fh.read()
            raw = re.sub(r"//.*?$", "", raw, flags=re.MULTILINE)
            raw = re.sub(r"/\*.*?\*/", "", raw, flags=re.DOTALL)
            data = json.loads(raw)
        return data.get("agent", {}).get("model", "")
    except (json.JSONDecodeError, OSError, TypeError):
        return ""


# ---------------------------------------------------------------------------
# Settings classes
# ---------------------------------------------------------------------------

class IdracConnectionSettings(BaseSettings):
    """iDRAC connection parameters."""

    model_config = SettingsConfigDict(
        env_prefix="IDRAC_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = Field(
        default=_defaults.get("idrac_host", "192.168.1.100"),
        description="iDRAC host IP or hostname",
    )
    username: str = Field(
        default=_defaults.get("idrac_username", "root"),
        description="iDRAC login username",
    )
    password: str = Field(
        default=_defaults.get("idrac_password", "calvin"),
        description="iDRAC login password",
    )
    port: int = Field(
        default=_defaults.get("idrac_port", 443),
        description="iDRAC HTTPS port",
    )

    @property
    def base_url(self) -> str:
        """Return the full base URL for the iDRAC web UI."""
        return f"https://{self.host}:{self.port}"


class BrowserSettings(BaseSettings):
    """Browser / Playwright settings."""

    model_config = SettingsConfigDict(
        env_prefix="BROWSER_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    type: str = Field(
        default=_defaults.get("browser_type", "chromium"),
        description="Browser type ('chromium', 'firefox', or 'webkit')",
    )
    headless: bool = Field(
        default=_defaults.get("browser_headless", False),
        description="Run browser in headless mode",
    )
    timeout: int = Field(
        default=_defaults.get("browser_timeout", 30),
        description="Default timeout in seconds for waits and page loads",
    )
    window_size: str = Field(
        default=_defaults.get("browser_window_size", "1920x1080"),
        description="Browser window size as WIDTHxHEIGHT",
    )
    extra_args: List[str] = Field(
        default=_defaults.get("browser_extra_args", _defaults.get("browser_extra_chrome_args", [])),
        alias="extra_chrome_args",
        description=(
            "Additional browser launch arguments, "
            "e.g. ['--ignore-certificate-errors']"
        ),
    )
    backend: str = Field(
        default=_defaults.get("browser_backend", "playwright"),
        description="Browser backend: 'playwright' or 'playwright-mcp'",
    )

    @property
    def window_width(self) -> int:
        return int(self.window_size.split("x")[0])

    @property
    def window_height(self) -> int:
        return int(self.window_size.split("x")[1])


class AISettings(BaseSettings):
    """AI / LLM settings."""

    model_config = SettingsConfigDict(
        env_prefix="AI_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    openai_api_key: str = Field(
        default=_defaults.get("ai_openai_api_key", ""),
        description="OpenAI API key (or compatible provider key) for AI-driven automation",
    )
    base_url: Optional[str] = Field(
        default=_defaults.get("ai_base_url", None),
        description=(
            "Base URL for an OpenAI-compatible API endpoint. "
            "Set this when using a proxy (LiteLLM, Ollama, etc.) or "
            "a non-OpenAI provider like Anthropic (https://api.anthropic.com/v1/)."
        ),
    )
    model: str = Field(
        default=_defaults.get("ai_model") or _read_devin_model() or "gpt-4",
        description="LLM model name (auto-detected from Devin config when available)",
    )
    temperature: float = Field(
        default=_defaults.get("ai_temperature", 0.1),
        description="LLM sampling temperature",
    )

    @field_validator("model", mode="before")
    @classmethod
    def _resolve_model(cls, v: str) -> str:
        """Fall through to auto-detection when the value is empty.

        pydantic-settings sets the field to ``""`` when the env var
        ``AI_MODEL=`` is present but blank, which bypasses the Field
        default.  This validator restores the auto-detection chain.
        """
        if v:
            return v
        return _read_devin_model() or "gpt-4"

    @field_validator("base_url", mode="before")
    @classmethod
    def _normalize_base_url(cls, v: Optional[str]) -> Optional[str]:
        """Treat an empty string as None so callers can rely on truthiness."""
        return v or None


class PluginSettings(BaseSettings):
    """Plugin installation settings."""

    model_config = SettingsConfigDict(
        env_prefix="PLUGIN_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    path: str = Field(
        default=_defaults.get("plugin_path", ""),
        description=(
            "Full local path to the plugin package file (.exe, .d9, etc.). "
            "Used during replay to auto-fill file selection dialogs."
        ),
    )


class RecordingSettings(BaseSettings):
    """Session recording settings."""

    model_config = SettingsConfigDict(
        env_prefix="RECORDING_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    output_dir: str = Field(
        default=_defaults.get("recording_output_dir", "recordings"),
        description="Directory where recordings and screenshots are saved",
    )
    capture_screenshots: bool = Field(
        default=_defaults.get("recording_capture_screenshots", True),
        description="Whether to capture screenshots during recording",
    )
    capture_dom: bool = Field(
        default=_defaults.get("recording_capture_dom", True),
        description="Whether to capture DOM snapshots during recording",
    )
    min_interval: float = Field(
        default=_defaults.get("recording_min_interval", 1.0),
        description="Minimum interval in seconds between captures",
    )


class LoggingSettings(BaseSettings):
    """Logging configuration."""

    model_config = SettingsConfigDict(
        env_prefix="LOG_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    level: str = Field(
        default=_defaults.get("log_level", "INFO"),
        description="Logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL)",
    )
    file: str = Field(
        default=_defaults.get("log_file", "logs/idrac_automation.log"),
        description="Path to the log file",
    )


class MCPSettings(BaseSettings):
    """Playwright MCP server settings."""

    model_config = SettingsConfigDict(
        env_prefix="MCP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    server_command: str = Field(
        default=_defaults.get("mcp_server_command", "npx"),
        description="Command to start the MCP server",
    )
    server_args: List[str] = Field(
        default=_defaults.get("mcp_server_args", ["@playwright/mcp@latest", "--ignore-https-errors"]),
        description="Arguments for the MCP server command",
    )


class AgentSettings(BaseSettings):
    """LLM browser agent settings for exploratory automation."""

    model_config = SettingsConfigDict(
        env_prefix="AGENT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    max_steps: int = Field(
        default=_defaults.get("agent_max_steps", 50),
        description="Maximum number of actions the agent can take per session",
    )
    stuck_threshold: int = Field(
        default=_defaults.get("agent_stuck_threshold", 4),
        description="Number of identical snapshots before declaring the agent stuck",
    )
    require_confirmation: bool = Field(
        default=_defaults.get("agent_require_confirmation", True),
        description="Prompt the user before destructive actions (power off, reset, delete)",
    )
    action_timeout: int = Field(
        default=_defaults.get("agent_action_timeout", 30),
        description="Timeout in seconds for individual MCP tool calls",
    )
    max_snapshot_chars: int = Field(
        default=_defaults.get("agent_max_snapshot_chars", 50000),
        description="Maximum characters to include from accessibility snapshot",
    )
    sliding_window_size: int = Field(
        default=_defaults.get("agent_sliding_window_size", 8),
        description="Number of recent turns to keep in full detail (older turns are summarised)",
    )


# ---------------------------------------------------------------------------
# Aggregated configuration
# ---------------------------------------------------------------------------

class AppConfig(BaseSettings):
    """Top-level application configuration that aggregates all sub-configs."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    idrac: IdracConnectionSettings = Field(default_factory=IdracConnectionSettings)
    browser: BrowserSettings = Field(default_factory=BrowserSettings)
    ai: AISettings = Field(default_factory=AISettings)
    plugin: PluginSettings = Field(default_factory=PluginSettings)
    recording: RecordingSettings = Field(default_factory=RecordingSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    mcp: MCPSettings = Field(default_factory=MCPSettings)
    agent: AgentSettings = Field(default_factory=AgentSettings)


# ---------------------------------------------------------------------------
# Singleton accessor
# ---------------------------------------------------------------------------

_config_instance: Optional[AppConfig] = None


def get_config() -> AppConfig:
    """Return the singleton application configuration instance.

    On first call the configuration is loaded from environment variables,
    the .env file, and config/default.json (as fallback).  Subsequent calls
    return the cached instance.
    """
    global _config_instance
    if _config_instance is None:
        _config_instance = AppConfig()
    return _config_instance
