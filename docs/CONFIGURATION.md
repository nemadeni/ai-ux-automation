# Configuration Reference

Complete reference for the iDRAC Browser Automation configuration system.

---

## Table of Contents

- [Overview](#overview)
- [Configuration Priority](#configuration-priority)
- [Quick Start](#quick-start)
- [Configuration Sections](#configuration-sections)
  - [iDRAC Connection (`IdracConnectionSettings`)](#idrac-connection)
  - [Browser (`BrowserSettings`)](#browser)
  - [AI / LLM (`AISettings`)](#ai--llm)
  - [Plugin (`PluginSettings`)](#plugin)
  - [Recording (`RecordingSettings`)](#recording)
  - [Logging (`LoggingSettings`)](#logging)
  - [MCP Server (`MCPSettings`)](#mcp-server)
  - [Agent (`AgentSettings`)](#agent)
- [LLM Provider Examples](#llm-provider-examples)
- [Model Auto-Detection](#model-auto-detection)
- [Default Configuration File](#default-configuration-file)
- [Programmatic Access](#programmatic-access)

---

## Overview

The configuration system is built on **pydantic-settings** (`BaseSettings`). Every
setting can be controlled through environment variables, a `.env` file, or the
JSON defaults file, giving you flexibility to configure the tool in CI pipelines,
containers, or interactive sessions without touching code.

The top-level `AppConfig` class aggregates eight sub-configuration models, each
with its own environment-variable prefix. A lazy singleton accessor
(`get_config()`) ensures configuration is loaded once and reused throughout the
application lifetime.

**Source:** `idrac_automation/config.py`

---

## Configuration Priority

Values are resolved in the following order (highest priority first):

| Priority | Source | Example |
|----------|--------|---------|
| **1** | Environment variables | `export IDRAC_HOST=10.0.0.5` |
| **2** | `.env` file in project root | `IDRAC_HOST=10.0.0.5` |
| **3** | `config/default.json` | `"idrac_host": "192.168.1.100"` |
| **4** | Hard-coded fallback in `Field(default=...)` | `192.168.1.100` |

When a value is present at multiple layers, the highest-priority source wins.
The `config/default.json` values are loaded at module import time and used as
the `Field(default=...)` values, so layers 3 and 4 effectively merge into one.

---

## Quick Start

1. Copy the example environment file:

   ```bash
   cp .env.example .env
   ```

2. Edit `.env` with your iDRAC credentials and AI provider key:

   ```dotenv
   IDRAC_HOST=192.168.1.50
   IDRAC_USERNAME=root
   IDRAC_PASSWORD=your-password

   AI_OPENAI_API_KEY=sk-...
   AI_MODEL=gpt-4o
   ```

3. Run any CLI command -- configuration is loaded automatically:

   ```bash
   idrac-auto agent "Check server health status"
   ```

---

## Configuration Sections

### iDRAC Connection

**Class:** `IdracConnectionSettings`
**Env prefix:** `IDRAC_`

| Field | Env Var | Type | Default | Description |
|-------|---------|------|---------|-------------|
| `host` | `IDRAC_HOST` | `str` | `192.168.1.100` | iDRAC host IP address or hostname |
| `username` | `IDRAC_USERNAME` | `str` | `root` | Login username |
| `password` | `IDRAC_PASSWORD` | `str` | `calvin` | Login password |
| `port` | `IDRAC_PORT` | `int` | `443` | HTTPS port number |

**Computed properties:**

| Property | Returns | Example |
|----------|---------|---------|
| `base_url` | `https://{host}:{port}` | `https://192.168.1.100:443` |

**Example:**

```dotenv
IDRAC_HOST=idrac-server01.lab.local
IDRAC_USERNAME=admin
IDRAC_PASSWORD=S3cureP@ss!
IDRAC_PORT=443
```

---

### Browser

**Class:** `BrowserSettings`
**Env prefix:** `BROWSER_`

| Field | Env Var | Type | Default | Description |
|-------|---------|------|---------|-------------|
| `type` | `BROWSER_TYPE` | `str` | `chromium` | Browser engine: `chromium`, `firefox`, or `webkit` |
| `headless` | `BROWSER_HEADLESS` | `bool` | `false` | Run browser in headless mode (no visible window) |
| `timeout` | `BROWSER_TIMEOUT` | `int` | `30` | Default timeout in seconds for waits and page loads |
| `window_size` | `BROWSER_WINDOW_SIZE` | `str` | `1920x1080` | Viewport dimensions as `WIDTHxHEIGHT` |
| `extra_args` | `BROWSER_EXTRA_CHROME_ARGS` | `List[str]` | `[]` | Additional browser launch arguments |
| `backend` | `BROWSER_BACKEND` | `str` | `playwright` | Browser backend: `playwright` or `playwright-mcp` |

> **Note:** The `extra_args` field uses the alias `extra_chrome_args` and
> accepts the env var `BROWSER_EXTRA_CHROME_ARGS`. In `default.json` the key
> is `browser_extra_args`.

**Computed properties:**

| Property | Returns | Example |
|----------|---------|---------|
| `window_width` | Width parsed from `window_size` | `1920` |
| `window_height` | Height parsed from `window_size` | `1080` |

**Example:**

```dotenv
BROWSER_TYPE=chromium
BROWSER_HEADLESS=true
BROWSER_TIMEOUT=60
BROWSER_WINDOW_SIZE=1280x720
BROWSER_BACKEND=playwright-mcp
```

---

### AI / LLM

**Class:** `AISettings`
**Env prefix:** `AI_`

| Field | Env Var | Type | Default | Description |
|-------|---------|------|---------|-------------|
| `openai_api_key` | `AI_OPENAI_API_KEY` | `str` | `""` | API key for the LLM provider |
| `base_url` | `AI_BASE_URL` | `Optional[str]` | `None` | Base URL for an OpenAI-compatible API endpoint |
| `model` | `AI_MODEL` | `str` | *(auto-detect)* | LLM model name (see [Model Auto-Detection](#model-auto-detection)) |
| `temperature` | `AI_TEMPERATURE` | `float` | `0.1` | Sampling temperature (`0.0` = deterministic, `1.0` = creative) |

**Validators:**

- **`_resolve_model`** (`mode="before"`): When the model value is empty (e.g.,
  `AI_MODEL=` is set but blank), the validator restores the auto-detection
  chain rather than using the empty string. See
  [Model Auto-Detection](#model-auto-detection).

- **`_normalize_base_url`** (`mode="before"`): Converts an empty string to
  `None` so that downstream code can use simple truthiness checks
  (`if config.ai.base_url:`).

**Example:**

```dotenv
AI_OPENAI_API_KEY=sk-proj-abc123...
AI_BASE_URL=
AI_MODEL=gpt-4o
AI_TEMPERATURE=0.1
```

---

### Plugin

**Class:** `PluginSettings`
**Env prefix:** `PLUGIN_`

| Field | Env Var | Type | Default | Description |
|-------|---------|------|---------|-------------|
| `path` | `PLUGIN_PATH` | `str` | `""` | Local path to a plugin package file (`.exe`, `.d9`, etc.) |

Used during recording replay to auto-fill file selection dialogs with the
specified plugin file path.

**Example:**

```dotenv
PLUGIN_PATH=/opt/dell/plugins/idrac-plugin-v4.2.exe
```

---

### Recording

**Class:** `RecordingSettings`
**Env prefix:** `RECORDING_`

| Field | Env Var | Type | Default | Description |
|-------|---------|------|---------|-------------|
| `output_dir` | `RECORDING_OUTPUT_DIR` | `str` | `recordings` | Directory where recordings and screenshots are saved |
| `capture_screenshots` | `RECORDING_CAPTURE_SCREENSHOTS` | `bool` | `true` | Capture a screenshot after each recorded action |
| `capture_dom` | `RECORDING_CAPTURE_DOM` | `bool` | `true` | Capture a DOM snapshot after each recorded action |
| `min_interval` | `RECORDING_MIN_INTERVAL` | `float` | `1.0` | Minimum seconds between consecutive captures |

**Example:**

```dotenv
RECORDING_OUTPUT_DIR=./output/recordings
RECORDING_CAPTURE_SCREENSHOTS=true
RECORDING_CAPTURE_DOM=false
RECORDING_MIN_INTERVAL=0.5
```

---

### Logging

**Class:** `LoggingSettings`
**Env prefix:** `LOG_`

| Field | Env Var | Type | Default | Description |
|-------|---------|------|---------|-------------|
| `level` | `LOG_LEVEL` | `str` | `INFO` | Log level: `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL` |
| `file` | `LOG_FILE` | `str` | `logs/idrac_automation.log` | Path to the log file |

**Example:**

```dotenv
LOG_LEVEL=DEBUG
LOG_FILE=./logs/debug.log
```

---

### MCP Server

**Class:** `MCPSettings`
**Env prefix:** `MCP_`

| Field | Env Var | Type | Default | Description |
|-------|---------|------|---------|-------------|
| `server_command` | `MCP_SERVER_COMMAND` | `str` | `npx` | Command to launch the MCP server |
| `server_args` | `MCP_SERVER_ARGS` | `List[str]` | `["@playwright/mcp@latest", "--ignore-https-errors"]` | Arguments passed to the MCP server command |

These settings control the Playwright MCP (Model Context Protocol) server used
by the `playwright-mcp` browser backend. The server is spawned as a subprocess
using `server_command` with `server_args`.

**Example:**

```dotenv
MCP_SERVER_COMMAND=npx
MCP_SERVER_ARGS=["@playwright/mcp@latest", "--ignore-https-errors"]
```

---

### Agent

**Class:** `AgentSettings`
**Env prefix:** `AGENT_`

| Field | Env Var | Type | Default | Description |
|-------|---------|------|---------|-------------|
| `max_steps` | `AGENT_MAX_STEPS` | `int` | `50` | Maximum number of actions the agent can take per session |
| `stuck_threshold` | `AGENT_STUCK_THRESHOLD` | `int` | `3` | Number of identical accessibility snapshots before declaring the agent stuck |
| `require_confirmation` | `AGENT_REQUIRE_CONFIRMATION` | `bool` | `true` | Prompt the user before destructive actions (power off, reset, delete) |
| `action_timeout` | `AGENT_ACTION_TIMEOUT` | `int` | `30` | Timeout in seconds for each individual MCP tool call |
| `max_snapshot_chars` | `AGENT_MAX_SNAPSHOT_CHARS` | `int` | `50000` | Maximum characters to include from an accessibility snapshot |
| `sliding_window_size` | `AGENT_SLIDING_WINDOW_SIZE` | `int` | `8` | Number of recent conversation turns kept in full detail (older turns are summarised) |

**Example:**

```dotenv
AGENT_MAX_STEPS=100
AGENT_STUCK_THRESHOLD=5
AGENT_REQUIRE_CONFIRMATION=false
AGENT_ACTION_TIMEOUT=45
AGENT_MAX_SNAPSHOT_CHARS=80000
AGENT_SLIDING_WINDOW_SIZE=12
```

---

## LLM Provider Examples

### OpenAI (Direct)

```dotenv
AI_OPENAI_API_KEY=sk-proj-abc123...
AI_BASE_URL=
AI_MODEL=gpt-4o
AI_TEMPERATURE=0.1
```

### Anthropic (via OpenAI-compatible endpoint)

```dotenv
AI_OPENAI_API_KEY=sk-ant-api03-...
AI_BASE_URL=https://api.anthropic.com/v1/
AI_MODEL=claude-sonnet-4-20250514
AI_TEMPERATURE=0.1
```

### Ollama (Local)

```dotenv
AI_OPENAI_API_KEY=ollama
AI_BASE_URL=http://localhost:11434/v1
AI_MODEL=llama3:70b
AI_TEMPERATURE=0.1
```

### LiteLLM Proxy

```dotenv
AI_OPENAI_API_KEY=sk-litellm-...
AI_BASE_URL=http://localhost:4000/v1
AI_MODEL=gpt-4o
AI_TEMPERATURE=0.1
```

> **Tip:** Any provider that exposes an OpenAI-compatible chat completions
> endpoint can be used by setting `AI_BASE_URL` to the provider's `/v1`
> base path and `AI_OPENAI_API_KEY` to the appropriate credential.

---

## Model Auto-Detection

When `AI_MODEL` is not explicitly set (or is set to an empty string), the
system automatically resolves the model name using this priority chain:

```
AI_MODEL env var / .env value (non-empty)
        |
        v  (empty or unset)
config/default.json "ai_model" value (non-empty)
        |
        v  (empty or unset)
Devin CLI config: ~/.config/cognition/config.json -> agent.model
        |
        v  (missing or unreadable)
Fallback: "gpt-4"
```

### Devin CLI Config Parsing

The `_read_devin_model()` function reads `~/.config/cognition/config.json` to
extract the `agent.model` key. Because the Devin configuration file supports
JavaScript-style comments, the parser strips them before passing the content to
`json.loads()`:

- **Single-line comments:** `// ...` are removed (regex: `//.*?$` per line)
- **Multi-line comments:** `/* ... */` are removed (regex: `/\*.*?\*/` across lines)

If the file is missing, unreadable, malformed, or does not contain the
`agent.model` key, the function returns an empty string and the chain falls
through to the `"gpt-4"` fallback.

---

## Default Configuration File

The file `config/default.json` provides baseline defaults for all settings. It
is loaded once at module import time. Values here are overridden by environment
variables and `.env` entries.

```json
{
    "idrac_host": "192.168.1.100",
    "idrac_port": 443,
    "idrac_username": "root",
    "idrac_password": "calvin",
    "browser_type": "chromium",
    "browser_backend": "playwright",
    "browser_headless": false,
    "browser_timeout": 30,
    "browser_window_size": "1920x1080",
    "browser_extra_args": [],
    "ai_openai_api_key": "",
    "ai_base_url": null,
    "ai_model": "",
    "ai_temperature": 0.1,
    "recording_output_dir": "recordings",
    "recording_capture_screenshots": true,
    "recording_capture_dom": true,
    "recording_min_interval": 1.0,
    "log_level": "INFO",
    "log_file": "logs/idrac_automation.log",
    "mcp_server_command": "npx",
    "mcp_server_args": ["@playwright/mcp@latest", "--ignore-https-errors"]
}
```

> **Note:** Keys in `default.json` use underscored names that correspond to the
> pydantic-settings field lookup (e.g., `idrac_host` maps to the `host` field
> with prefix `IDRAC_`). The mapping is handled by `_defaults.get("idrac_host", ...)`
> in each `Field(default=...)` declaration.

---

## Programmatic Access

Import and use the singleton accessor anywhere in the application:

```python
from idrac_automation.config import get_config

config = get_config()

# Access sub-configurations
print(config.idrac.base_url)          # https://192.168.1.100:443
print(config.browser.headless)        # False
print(config.ai.model)                # gpt-4o (or auto-detected)
print(config.agent.max_steps)         # 50
print(config.recording.output_dir)    # recordings
```

The `get_config()` function returns a cached `AppConfig` singleton. The
configuration is loaded on first access and reused for all subsequent calls.
Each sub-config (`idrac`, `browser`, `ai`, etc.) is instantiated via
`Field(default_factory=...)`, meaning each independently reads from its own
set of prefixed environment variables.
