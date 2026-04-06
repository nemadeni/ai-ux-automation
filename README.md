# iDRAC Browser Automation

AI-driven Chrome browser automation for Dell iDRAC UI. Records user interactions, learns workflow patterns using LLM analysis, and automates repetitive iDRAC management tasks.

## Overview

This project provides a framework to:

1. **Record** -- Open a Chrome browser, navigate iDRAC, and record every click, input, and navigation
2. **Analyze** -- Use AI/LLM to understand what the recorded actions accomplish and extract reusable workflows
3. **Replay** -- Re-execute recorded sessions with smart element location and AI-assisted fallback
4. **Automate** -- Run YAML-defined workflows against any iDRAC host with parameterized inputs
5. **Explore** -- Use a natural language prompt to let an AI agent navigate iDRAC autonomously via Playwright MCP, with no selectors or YAML needed

## Architecture

### High-Level Overview

```
                            +--------------------+
                            |    CLI  (Click)    |
                            +---------+----------+
                                      |
     +----------+---------+-----------+-----------+---------+
     |          |         |                       |         |
+----v-----+ +-v------+ +v-----------+     +-----v----+ +--v---------+
| Recorder | |Replayer| | Workflow   |     | Browser  | | Action     |
|          | |        | | Engine     |     | Agent    | | Analyzer + |
|          | |        | | (dual     |     | (LLM     | | Workflow   |
|          | |        | |  backend) |     |  loop)   | | Generator  |
+----+-----+ +---+----+ +--+-----+--+     +----+-----+ +------------+
     |            |         |     |              |
     +-------+----+---------+     +---------+----+
             |                              |
   +---------v----------+       +-----------v----------+
   |  Browser Driver    |       |  MCP Browser Driver  |
   |  (Playwright sync) |       |  (Playwright MCP)    |
   +---------+----------+       +-----------+----------+
             |                              |
   +---------v----------+       +-----------v----------+
   | Element Locator    |       | MCP Element Resolver |
   | + Page Models      |       | (LLM intent-based)   |
   +--------------------+       +----------------------+
```

### Module Breakdown

#### CLI (`cli.py`)

The entry point is a [Click](https://click.palletsprojects.com/) command group exposed as `idrac-auto`. It provides eight commands: `explore`, `record`, `replay`, `analyze`, `run`, `execute`, `workflows`, and `recordings`. Heavy dependencies (Playwright, AI engine) are imported lazily inside each command so startup is fast. Output uses [Rich](https://rich.readthedocs.io/) for formatted tables and panels.

#### Browser Driver (`browser/driver.py`)

Wraps Playwright's Chromium launcher with iDRAC-specific configuration:

- **Chrome flags**: `--ignore-certificate-errors`, `--no-sandbox`, `--disable-dev-shm-usage`, `--disable-gpu`, `--allow-insecure-localhost`, `--disable-ipc-flooding-protection`, `--disable-features=TranslateUI`, `--disable-extensions`, plus WSL2 stability flags (`--disable-background-timer-throttling`, `--disable-backgrounding-occluded-windows`, `--disable-renderer-backgrounding`, `--disable-hang-monitor`).
- **System Chrome auto-detection**: On Linux/WSL2, the driver detects and uses the system Chrome (`google-chrome` or `chromium-browser`) instead of requiring a bundled Chromium download.
- **HTTPS handling**: `ignore_https_errors=True` at the browser context level to handle iDRAC self-signed certificates.
- **Timeouts**: Configurable navigation and default timeouts (default 30s).
- **JS injection**: Injects a ~200-line recorder script and a DOM snapshot script into the browser context.

#### Action Recorder (`recorder/action_recorder.py`)

Captures user interactions by injecting JavaScript event listeners into the iDRAC page:

- **Captured events**: `click`, `change` (mapped to `input` or `select`), `scroll`, and `keyboard` (Enter, Escape, Tab keys).
- **Element descriptors**: For each event, the JS generates a CSS selector (walking up the DOM to the nearest `#id` ancestor), an XPath, the element's `id`, `tag`, visible text, and CSS classes.
- **Polling model**: The Python side polls `window.__idracRecorder.actions` on a configurable interval (default 2s), converts raw JS events into `RecordedAction` dataclasses, and optionally captures a screenshot and DOM snapshot per action.
- **File input auto-fill**: When a click lands on a file input on a firmware/plugin page, the recorder automatically sends the configured `PLUGIN_PATH` via Playwright's `set_input_files()` to avoid native file dialogs that Playwright cannot control.
- **Persistence**: Sessions are saved as JSON files containing session metadata (name, start/end times, iDRAC host) and the full action list.

#### Action Replayer (`replayer/action_replayer.py`)

Replays recorded sessions with intelligent element location and error recovery:

**Pre-processing**:
- **Deduplication**: Consecutive scroll actions are collapsed to keep only the last position. Consecutive navigations to the same URL are merged.
- **Validation**: Checks for missing selectors, unknown action types, empty sessions, and missing timestamps before replay begins.
- **Login auto-detection**: The CLI detects whether the recording contains login actions (inputs targeting `#user`, `#password`, or `clr-form-control-1/2`) and skips auto-login accordingly.

**Action handlers**: Dedicated handlers for each action type -- `click`, `input`, `select`, `navigate`, `scroll`, `wait`, `keyboard`, `hover`, `screenshot`, and `assert`. Click handlers include JS-click fallback when normal clicks fail (e.g., due to overlapping elements). Keyboard replay supports modifier keys (Ctrl, Alt, Shift) via Playwright's `page.keyboard.press()` API.

**Overlay handling**: Before each interactive action, the replayer waits for `.spinner_overlay` to disappear using Playwright's `locator.wait_for(state="hidden")` with a configurable timeout.

**File input handling**: Clicks on `<input type="file">` elements (or heuristically-detected file inputs on firmware/plugin pages) are intercepted -- instead of clicking (which opens a native OS dialog), the replayer sends `PLUGIN_PATH` directly via Playwright's `set_input_files()` or `fill()`. Subsequent `input` actions with `C:\fakepath\...` values (browser-generated artifacts from file inputs) are automatically skipped.

**Timing**: The delay between actions mirrors the original recording timestamps, scaled by the speed multiplier and clamped to a max of 10 seconds.

**Dead session detection**: If a browser session becomes invalid (Chrome crashed or was closed), remaining actions are marked as skipped rather than timing out one by one.

#### Element Finding Strategies

The `replay` command uses a 6-strategy DOM cascade with a 20-second polling timeout. On each poll iteration, all strategies are tried in order (with implicit wait set to 0 for fast failure):

| Priority | Strategy | Description |
|----------|----------|-------------|
| 1 | **ID** | Direct `document.getElementById()`. Skips dynamic IDs ending in digits (e.g., `clr-id-8`). |
| 2 | **CSS Selector** | Uses the CSS selector recorded by the JS injection (walks up to nearest `#id` ancestor). |
| 3 | **XPath** | Uses the XPath recorded by the JS injection. |
| 4 | **Stable Parent ID + Text** | Extracts a stable (non-dynamic) `#id` from the selector, finds that parent, then searches descendants by tag and exact visible text. Handles SPA re-renders that change the DOM tree but keep parent IDs. |
| 5 | **Tag + Text Match** | Finds all elements with the recorded tag name, returns the first with matching visible text. |
| 6 | **XPath Text Search** | Broad DOM-wide search: first tries `normalize-space(text())=` exact match, then falls back to `contains(normalize-space(.),...)` preferring the shortest (most specific) match. Only used for text >= 3 chars. |

The `run` command (workflow engine) extends this to a **7-strategy cascade** — the same 6 DOM strategies above, plus a 7th strategy that uses LLM-based intent resolution via MCP accessibility snapshots (when `--backend playwright-mcp` is used and the step has an `intent` field).

#### Element Locator (`browser/element_locator.py`)

Provides standalone multi-strategy element location with fuzzy matching:

- **`find_by_multiple_strategies()`**: Tries ID, CSS, XPath, link text, partial link text.
- **`find_similar_element()`**: Collects all interactive elements on the page (buttons, inputs, links, `[role]` elements, `[onclick]`, `[tabindex]`), scores each against the target descriptor using weighted metrics, returns the best match above a 0.2 threshold.
- **`generate_robust_selector()`**: Generates multiple selector types (CSS, XPath, ID, text) for a found element, useful for creating resilient locators.

#### AI Engine (`ai_engine/`)

Three components powered by any OpenAI-compatible LLM:

- **`ActionAnalyzer`** (`action_analyzer.py`): Sends a recorded action sequence to the LLM with a detailed iDRAC domain-knowledge system prompt. Returns structured analysis: workflow name, intent, confidence score, step summaries, extracted parameters, key pages visited, tags, and suggested optimizations.
- **`WorkflowGenerator`** (`workflow_generator.py`): Converts an AI analysis result into a reusable YAML workflow definition and/or a standalone Python script using Jinja2 templates.
- **`BrowserAgent`** (`browser_agent.py`): Multi-turn LLM agent loop used by `explore` and `record --mcp`. Each turn, the agent observes the page via an accessibility snapshot, decides on an action (click, type, navigate, etc.), and executes it via the MCP backend. Tracks session history with a sliding window, detects stuck states, and optionally prompts for confirmation before destructive actions. **DOM metadata capture**: Before each action (click, type, select, hover), the agent injects JavaScript into the target element's DOM node via `browser_evaluate` to extract real CSS selectors, element IDs, XPaths, tag names, and CSS classes. These are stored on the `AgentAction` dataclass and used when converting the agent session into a recording and YAML workflow -- ensuring generated workflows contain actual selectors instead of ephemeral MCP refs.

#### Workflow Engine (`workflows/workflow_engine.py`)

Executes YAML workflow definitions step-by-step:

- **Parameter substitution**: `{param_name}` placeholders in step values/selectors are replaced with provided parameters.
- **Supported actions**: `navigate`, `click`, `input`, `select`, `wait`, `screenshot`, `assert`, `conditional`, `script`.
- **Error handling**: Per-step `on_failure` policy (`retry`, `skip`, `abort`) with configurable `retry_count` and `timeout`.
- **Built-in workflows**: `check_health.yaml`, `firmware_update.yaml`, `power_cycle.yaml`, `idrac_plugin_installation.yaml` in `workflows/builtin/`.

#### Page Models (`page_models/`)

Page Object Model pattern for common iDRAC pages:

- **`BasePage`**: Base class with common wait, find, and navigation helpers.
- **`LoginPage`**: Automates login via `#user`, `#password`, `#btnLogin` selectors.

#### Configuration (`config.py`)

Uses [pydantic-settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/) with three-layer priority (highest first):

1. **Environment variables** (e.g., `IDRAC_HOST`, `AI_MODEL`)
2. **`.env` file** in the project root
3. **`config/default.json`** fallback defaults

Settings are organized into sub-models, each with its own env prefix:

| Sub-model | Env Prefix | Key Fields |
|-----------|-----------|------------|
| `IdracConnectionSettings` | `IDRAC_` | `host`, `username`, `password`, `port` |
| `BrowserSettings` | `BROWSER_` | `type`, `headless`, `timeout`, `window_size`, `extra_chrome_args` |
| `AISettings` | `AI_` | `openai_api_key`, `base_url`, `model`, `temperature` |
| `PluginSettings` | `PLUGIN_` | `path` (file path for auto-fill during replay) |
| `RecordingSettings` | `RECORDING_` | `output_dir`, `capture_screenshots`, `capture_dom`, `min_interval` |
| `LoggingSettings` | `LOG_` | `level`, `file` |

The `AppConfig` singleton aggregates all sub-configs and is accessed via `get_config()`.

### Data Flow

```
  User interacts with iDRAC in Chrome          AI agent explores iDRAC via MCP
              |                                          |
              v                                          v
  JS event listeners capture actions          LLM reads accessibility snapshot,
  (click, change, scroll, keyboard)           decides action (click, type, etc.)
              |                                          |
              v                                          v
  Python polls window.__idracRecorder.actions  DOM metadata capture: before each
  every 2s, converts to RecordedAction objects, action, JS is injected into the
  captures screenshots + DOM snapshots          target element to extract real
              |                                 CSS selector, ID, XPath, tag,
              v                                 and CSS classes
  RecordingSession saved as JSON                         |
              |                                          v
     +--------+--------+                   AgentSession saved as JSON
     |                  |                   + converted to Recording + YAML
     v                  v                   (with real DOM selectors)
  Replay             AI Analysis                         |
  (6-strategy        (LLM identifies                     |
   element find,      workflow, steps,                   |
   timing replay,     parameters)                        |
   overlay wait,           |                             |
   file input         +----+----+                        |
   auto-fill)         |         |                        |
                      v         v                        |
                 Workflow    Python                       |
                 YAML       Script                       |
                      |                                  |
                      +----------------------------------+
                      |
                      v
                 Workflow Engine
                 (7-strategy cascade,
                  parameterized execution)
```

### Recording Format

Sessions are stored as JSON with this structure:

```json
{
  "name": "plugin-install",
  "start_time": "2026-03-13T20:39:51",
  "end_time": "2026-03-13T20:42:18",
  "idrac_host": "10.236.74.172",
  "actions": [
    {
      "action_type": "click",
      "timestamp": "2026-03-13T20:39:55.123",
      "target_selector": "#user",
      "target_xpath": "//*[@id=\"user\"]",
      "target_id": "user",
      "target_tag": "input",
      "target_text": "",
      "target_classes": ["form-control"],
      "value": null,
      "coordinates": {"x": 960, "y": 400},
      "url": "https://10.236.74.172/restgui/start.html",
      "page_title": "iDRAC"
    }
  ],
  "metadata": {}
}
```

## Quick Start

### Prerequisites

- Python 3.11+
- Google Chrome browser
- (Optional) API key for AI features (any OpenAI-compatible provider: OpenAI, Anthropic, Ollama, LiteLLM, etc.)

### Installation

```bash
cd idrac-browser-automation

# Install with uv (recommended)
uv pip install -e ".[dev]"

# Or with pip
pip install -e ".[dev]"
```

On Linux / WSL2, the tool auto-detects your system Chrome
(`google-chrome` or `chromium-browser`) and uses it directly -- no
`playwright install chromium` required. On other platforms, run
`playwright install chromium` if a bundled browser is needed.

### Configuration

```bash
# Copy the example environment file
cp .env.example .env

# Edit with your iDRAC details
vim .env
```

Key settings in `.env`:

```env
IDRAC_HOST=192.168.1.100
IDRAC_USERNAME=root
IDRAC_PASSWORD=changeme
AI_OPENAI_API_KEY=sk-your-key  # For AI features (any OpenAI-compatible provider)
AI_BASE_URL=                    # Leave blank for OpenAI; set for Ollama, Anthropic, etc.
AI_MODEL=                       # Leave blank for auto-detection (see LLM Configuration)
PLUGIN_PATH=/path/to/plugin.sdk # For firmware/plugin install replay
```

## Usage

### Command Summary

| Command | Purpose | Requires Host? | Uses AI? |
|---------|---------|:-:|:-:|
| `explore` | Free-form AI navigation via natural language | Yes | Yes |
| `record` | Capture browser interactions (manual or AI-driven) | Yes | Optional (`--mcp`) |
| `replay` | Play back a recorded session | Optional override | Fallback only |
| `analyze` | Understand a recording with LLM analysis | No | Yes |
| `run` | Execute a YAML workflow (supports AI backend) | Yes | Optional (`--backend playwright-mcp`) |
| `execute` | Execute a YAML workflow (deterministic, no AI) | Yes | **No** |
| `workflows` | List available YAML workflows | No | No |
| `recordings` | List saved recordings | No | No |

### Explore with AI Agent

Use a natural language prompt to let an LLM agent navigate iDRAC autonomously. The agent reads accessibility snapshots of each page and decides what to click, type, or navigate -- no YAML or CSS selectors required:

```bash
# Check firmware versions
idrac-auto explore "check what firmware is installed" -h 10.0.0.1

# Install a plugin
idrac-auto explore "install plugin from /tmp/dtm.exe" -h 10.0.0.1 -u root -p calvin

# Check RAID health and save the session
idrac-auto explore "is the RAID controller healthy?" -h 10.0.0.1 --save-session raid.json

# Auto-generate a reusable YAML workflow from the exploration
idrac-auto explore "navigate to plugins page and list installed plugins" \
  -h 10.0.0.1 --save-session plugins.json --generate-workflow

# Skip confirmation prompts for destructive actions
idrac-auto explore "power cycle the server" -h 10.0.0.1 --no-confirm

# Run with visible browser (non-headless)
idrac-auto explore "check storage health" -h 10.0.0.1 --no-headless
```

The agent uses the Playwright MCP backend, which communicates with a Chromium browser via accessibility-tree snapshots. Each step, the LLM sees the current page state and decides the next action. The session can be saved as JSON and optionally converted into a deterministic YAML workflow for future runs.

**Explore command options:**

| Option | Default | Description |
|--------|---------|-------------|
| `PROMPT` | (required) | Natural language description of the task |
| `--host, -h` | (required) | iDRAC host IP or hostname |
| `--username, -u` | from config | iDRAC username |
| `--password, -p` | from config | iDRAC password |
| `--max-steps` | from config | Maximum agent steps (overrides `AGENT_MAX_STEPS`) |
| `--headless / --no-headless` | `--headless` | Run browser in headless mode |
| `--save-session, -s` | none | Save the agent session to a JSON file |
| `--generate-workflow` | off | Convert the agent session into a reusable YAML workflow |
| `--no-confirm` | off | Skip confirmation prompts for destructive actions |

### Record a Session

Open Chrome, navigate to iDRAC, and record your interactions:

```bash
# Record with auto-login (default)
idrac-auto record --name "check-storage" --host 192.168.1.100 -u root

# Record with explicit password
idrac-auto record -n "firmware-update" -h 192.168.1.100 -u root -p calvin

# Record without auto-login (record login actions manually)
idrac-auto record --name "full-session" --host 192.168.1.100 --no-auto-login

# Custom poll interval and output directory
idrac-auto record -n "my-session" -h 192.168.1.100 --poll-interval 1.0 -o ./my-recordings

# AI-driven recording: agent explores iDRAC to achieve a goal
idrac-auto record -n "raid-check" -h 192.168.1.100 --mcp --goal "check RAID health"

# AI-driven recording with auto-generated workflow
idrac-auto record -n "plugin-install" -h 10.0.0.1 -u root -p calvin \
  --mcp --goal "install the DTM plugin from /tmp/dtm.exe"
```

A Chrome window opens pointed at the iDRAC UI. If `--auto-login` is enabled (the default), the tool logs in using the configured credentials before recording begins. Interact with iDRAC in the browser window and press **Ctrl+C** to stop. The session is saved as a JSON file with optional screenshots and DOM snapshots per action.

With `--mcp --goal "..."`, an AI agent drives the browser instead of a human. The agent uses the Playwright MCP backend to read accessibility snapshots and autonomously navigate to complete the goal. The resulting actions are saved as a replayable recording and a YAML workflow.

**Record command options:**

| Option | Default | Description |
|--------|---------|-------------|
| `--name, -n` | (required) | Name for the recording session |
| `--host, -h` | from config | iDRAC host IP or hostname |
| `--username, -u` | from config | iDRAC username |
| `--password, -p` | prompted | iDRAC password |
| `--output, -o` | `recordings/` | Output directory for recordings |
| `--auto-login / --no-auto-login` | `--auto-login` | Automatically log in before recording |
| `--poll-interval` | `2.0` | Seconds between action polls |
| `--mcp` | off | Use AI agent to record a workflow from a natural language goal |
| `--goal, -g` | none | Natural language goal for MCP recording mode (requires `--mcp`) |

### Replay a Recording

Replay a recorded session against the same or different iDRAC:

```bash
# Replay at original speed
idrac-auto replay recordings/plugin-install-3.json

# Replay 2x faster against a different host
idrac-auto replay recordings/check-storage.json --speed 2.0 --host 10.0.0.50

# Replay in headless mode
idrac-auto replay recordings/check-storage.json --headless

# Stop on first failure instead of continuing
idrac-auto replay recordings/check-storage.json --stop-on-failure

# Force auto-login even if recording has login actions
idrac-auto replay recordings/check-storage.json --auto-login
```

The replayer automatically detects whether the recording contains its own login actions (by looking for inputs targeting `#user`, `#password`, or Clarity form controls). If login actions are found, auto-login is skipped; otherwise the tool logs in first. This can be overridden with `--auto-login` or `--no-auto-login`.

During replay, each action shows its status and which element-finding strategy succeeded:

```
  Action  1/27 [click]    SUCCESS: css_selector
  Action  2/27 [keyboard] SUCCESS: css_selector
  Action 11/27 [click]    SUCCESS: css_selector+plugin_path
  Action 12/27 [input]    SUCCESS: skipped-fakepath
  Action 14/27 [click]    SUCCESS: text_match
  Action 15/27 [click]    FAILED:  none -- Element not found for click.
```

**Replay command options:**

| Option | Default | Description |
|--------|---------|-------------|
| `RECORDING_FILE` | (required) | Path to the recording JSON file |
| `--speed, -s` | `1.0` | Playback speed multiplier (2.0 = 2x faster) |
| `--host, -h` | from recording | Override iDRAC host |
| `--headless / --no-headless` | `--no-headless` | Run browser in headless mode |
| `--stop-on-failure / --continue-on-failure` | `--continue-on-failure` | Stop replay on first failure |
| `--auto-login / --no-auto-login` | auto-detect | Override login auto-detection |

### Analyze with AI

Use an LLM to understand what a recording does and generate reusable workflows:

```bash
# Analyze and generate workflow YAML (default)
idrac-auto analyze recordings/check-storage.json

# Also generate a standalone Python script
idrac-auto analyze recordings/check-storage.json --generate-script

# Skip workflow generation (analysis only)
idrac-auto analyze recordings/check-storage.json --no-generate-workflow

# Output to specific directory
idrac-auto analyze recordings/check-storage.json -o ./workflows
```

The AI receives the full action sequence along with iDRAC domain knowledge and returns:
- Workflow name and description
- User intent and confidence score
- Step-by-step summary
- Extracted parameters (hosts, file paths, settings values)
- Key pages visited and tags
- Suggested optimizations (e.g., combining steps, adding waits)

**Analyze command options:**

| Option | Default | Description |
|--------|---------|-------------|
| `RECORDING_FILE` | (required) | Path to the recording JSON file |
| `--generate-workflow / --no-generate-workflow` | `--generate-workflow` | Generate a reusable YAML workflow |
| `--generate-script / --no-generate-script` | `--no-generate-script` | Generate a standalone Python script |
| `--output-dir, -o` | `recordings/` | Output directory for generated files |

### Run a Workflow

Execute a YAML workflow definition against an iDRAC host. Workflows can be referenced by **name** (resolved from builtin and recordings directories) or by full file path:

```bash
# Run built-in health check (by name -- no path needed)
idrac-auto run check-health --host 192.168.1.100 -u root -p mypassword

# Install an iDRAC plugin (24-step workflow with retry logic)
idrac-auto run idrac-plugin-installation \
  --host 192.168.1.100 -u root -p calvin \
  -P plugin_file_path=/path/to/plugin.sdk \
  -P plugin_name=MyPlugin

# Run by full path (also works)
idrac-auto run idrac_automation/workflows/builtin/check_health.yaml \
  --host 192.168.1.100 -u root -p mypassword

# Run firmware update with custom parameters
idrac-auto run firmware-update \
  --host 192.168.1.100 -u root \
  -P firmware_file=/path/to/firmware.exe

# Dry run (validate workflow and parameters without executing)
idrac-auto run check-health --host 192.168.1.100 --dry-run

# Run in visible browser (non-headless)
idrac-auto run power-cycle --host 10.0.0.50 -u root --no-headless

# Run with MCP backend -- uses LLM to resolve intent fields in workflow steps
idrac-auto run check-health --host 192.168.1.100 -u root --backend playwright-mcp

# Run an intent-based workflow (no CSS selectors, just natural language intents)
idrac-auto run my-intent-workflow.yaml --host 10.0.0.1 -b playwright-mcp
```

**Workflow name resolution** searches builtin workflows first, then the recordings directory. It supports exact match, hyphen/underscore normalization, and case-insensitive lookup. For example, `idrac-plugin-installation`, `idrac_plugin_installation`, and `IDRAC-PLUGIN-INSTALLATION` all resolve to the same builtin workflow.

**Run command options:**

| Option | Default | Description |
|--------|---------|-------------|
| `WORKFLOW_FILE` | (required) | Path to the YAML workflow definition |
| `--host, -h` | (required) | iDRAC host IP or hostname |
| `--username, -u` | from config | iDRAC username |
| `--password, -p` | prompted | iDRAC password |
| `--param, -P` | none | Workflow parameter as `key=value` (repeatable) |
| `--headless / --no-headless` | `--headless` | Run browser in headless mode |
| `--dry-run` | off | Validate workflow without executing |
| `--backend, -b` | from config | Browser backend: `playwright` (default) or `playwright-mcp` |

When `--backend playwright-mcp` is used, the workflow engine creates an `MCPElementResolver` that resolves `intent` fields in workflow steps via a 7-strategy cascade. Steps can include an `intent` field (natural language description of the target element) alongside or instead of a `selector`. The engine tries the 6 DOM strategies first (ID → CSS → XPath → parent ID + text → tag + text → broad text search), then falls back to intent-based resolution via LLM + accessibility snapshot as the 7th strategy if the DOM strategies fail or no selector is provided.

### Execute a Workflow (Deterministic, No AI)

The `execute` command runs a YAML workflow using **only deterministic element-finding strategies (1-6)** -- no LLM, no MCP, no API key needed. It always uses the direct Playwright backend:

```bash
# Execute an AI-generated workflow deterministically
idrac-auto execute recordings/ai-plugin-install.yaml \
  --host 10.236.74.176 -u root -p calvin

# With parameter overrides
idrac-auto execute recordings/ai-plugin-install.yaml \
  --host 10.0.0.50 -u root -p calvin \
  -P plugin_name=FDO -P plugin_version="110.1.0-X02"

# Dry run (validate workflow without executing)
idrac-auto execute recordings/ai-plugin-install.yaml \
  --host 10.236.74.176 --dry-run

# Run in visible browser
idrac-auto execute recordings/ai-plugin-install.yaml \
  --host 10.236.74.176 -u root -p calvin --no-headless
```

This is the intended way to replay AI-generated workflows in production. The recording pipeline captures real DOM selectors (CSS, ID, XPath) during the AI recording session, so workflows resolve elements via fast DOM strategies without any AI dependency.

**Execute vs Run:**

| Aspect | `run` | `execute` |
|--------|-------|-----------|
| Backend | `playwright` or `playwright-mcp` | `playwright` only |
| Strategies | 1-7 (includes LLM intent) | 1-6 (deterministic only) |
| Requires AI/API key | With `--backend playwright-mcp` | **Never** |
| Use case | Flexible; intent fallback for dynamic UIs | Production replay of AI-generated workflows |

**Execute command options:**

| Option | Default | Description |
|--------|---------|-------------|
| `WORKFLOW_FILE` | (required) | Path to the YAML workflow definition |
| `--host, -h` | (required) | iDRAC host IP or hostname |
| `--username, -u` | from config | iDRAC username |
| `--password, -p` | prompted | iDRAC password |
| `--param, -P` | none | Workflow parameter as `key=value` (repeatable) |
| `--headless / --no-headless` | `--headless` | Run browser in headless mode |
| `--dry-run` | off | Validate workflow without executing |

### List Workflows and Recordings

```bash
# List available workflows (built-in directory)
idrac-auto workflows

# List workflows in a custom directory
idrac-auto workflows -d ./my-workflows

# List saved recordings
idrac-auto recordings

# List recordings in a custom directory
idrac-auto recordings -d ./my-recordings
```

## Workflow YAML Format

```yaml
name: "Check System Health"
description: "Login to iDRAC and verify system health status"
version: "1.0"
idrac_versions: ["9"]

parameters:
  idrac_host:
    type: string
    required: true
    description: "iDRAC IP or hostname"
  username:
    type: string
    required: true
    default: "root"
  password:
    type: string
    required: true

steps:
  - name: "Navigate to iDRAC"
    action: navigate
    value: "https://{idrac_host}"

  - name: "Enter username"
    action: input
    selector: "#user"
    value: "{username}"

  - name: "Enter password"
    action: input
    selector: "#password"
    value: "{password}"

  - name: "Click login"
    action: click
    selector: "#btnLogin"

  - name: "Wait for dashboard"
    action: wait
    selector: ".dashboard-container"
    timeout: 30

  - name: "Screenshot health"
    action: screenshot
    value: "health_overview"
```

### Intent-Based Steps (MCP Backend)

When using `--backend playwright-mcp`, workflow steps can include an `intent` field -- a natural language description of the target element. This enables compatibility without fragile CSS selectors:

```yaml
steps:
  - name: "Click login"
    action: click
    selector: "#btnLogin"          # tried first (fast)
    intent: "the login button"     # fallback via LLM + accessibility snapshot

  - name: "Navigate to storage"
    action: click
    intent: "the Storage menu item in the left sidebar"  # no selector needed

  - name: "Enter firmware path"
    action: input
    intent: "the file path input field on the firmware update page"
    value: "/path/to/firmware.exe"
```

Resolution cascade (7-strategy): ID → CSS selector → XPath → parent ID + text → tag + text → broad text search → intent/LLM fallback. Steps with only `intent` and no `selector` are valid when using the MCP backend.

### DOM Metadata Capture (AI-Generated Workflows)

When using `record --mcp`, the AI agent now captures **real DOM metadata** from each element before executing its action. This means auto-generated YAML workflows contain actual CSS selectors, IDs, and XPaths extracted from the live DOM -- not hallucinated selectors invented by the LLM.

Before each click, type, select, or hover action, the agent:
1. Uses the MCP ref to locate the target element in the DOM
2. Injects JavaScript via `browser_evaluate` to extract the element's real CSS selector, ID, XPath, tag name, and CSS classes
3. Stores these on the `AgentAction` dataclass
4. Uses them when generating the YAML workflow

**Example: real vs. hallucinated selectors**

Before DOM capture (selectors fabricated by LLM):
```yaml
  - name: "Click login button"
    selector: "#btnLogin"           # hallucinated -- may not exist
    intent: "The login submit button"
```

After DOM capture (selectors extracted from live DOM):
```yaml
  - name: "Click login button"
    selector: "button.btn-login"    # real CSS selector from DOM
    tag: button                     # real tag name
    intent: "The login submit button"
```

This dramatically improves workflow execution speed: strategies 1-2 (ID, CSS) resolve elements in milliseconds, avoiding the ~2-5s LLM round-trip that strategy 7 (intent) requires.

### Supported Actions

| Action       | Description                          | Required Fields                           |
|-------------|--------------------------------------|-------------------------------------------|
| `navigate`  | Navigate to a URL                    | `value` (URL)                             |
| `click`     | Click an element                     | `selector` and/or `intent`                |
| `input`     | Type text into a field               | `selector` and/or `intent`, `value`       |
| `select`    | Select dropdown option               | `selector` and/or `intent`, `value`       |
| `wait`      | Wait for element or duration         | `selector` and/or `intent`, or `value`    |
| `screenshot`| Take a screenshot                    | `value` (filename)                        |
| `assert`    | Assert element exists or has text    | `selector` and/or `intent`, `value`       |
| `conditional` | Conditionally execute steps        | `selector` and/or `intent`, `value`, nested `steps` |
| `script`    | Execute JavaScript                   | `value` (JS code)                         |

### Error Handling

Each step supports per-step error recovery:

```yaml
  - name: "Risky step"
    action: click
    selector: "#some-button"
    on_failure: retry    # retry | skip | abort
    retry_count: 3
    timeout: 30
```

## Project Structure

```
idrac-browser-automation/
├── idrac_automation/
│   ├── __init__.py
│   ├── cli.py                 # CLI commands (explore, record, replay, analyze, run, execute, workflows, recordings)
│   ├── config.py              # Configuration management (pydantic-settings)
│   ├── browser/
│   │   ├── driver.py          # Chrome WebDriver + JS injection
│   │   ├── element_locator.py # Multi-strategy element location + fuzzy matching
│   │   ├── mcp_driver.py      # Playwright MCP browser driver (JSON-RPC over stdio)
│   │   └── mcp_element_resolver.py  # Intent-based element finding via LLM + snapshots
│   ├── recorder/
│   │   └── action_recorder.py # Records user interactions via JS injection
│   ├── replayer/
│   │   └── action_replayer.py # 6-strategy replay with dedup + overlay handling
│   ├── ai_engine/
│   │   ├── action_analyzer.py # LLM-based recording analysis
│   │   ├── browser_agent.py   # Multi-turn LLM agent loop for explore/record --mcp
│   │   └── workflow_generator.py # Generates YAML/Python from analysis
│   ├── page_models/
│   │   ├── base_page.py       # Base Page Object Model
│   │   └── login_page.py      # iDRAC login page
│   ├── workflows/
│   │   ├── workflow_engine.py  # YAML workflow executor (supports intent fields)
│   │   └── builtin/           # Pre-built workflow definitions
│   │       ├── check_health.yaml
│   │       ├── firmware_update.yaml
│   │       ├── idrac_plugin_installation.yaml
│   │       └── power_cycle.yaml
│   └── utils/
│       ├── logger.py          # Structured logging
│       └── helpers.py         # Common utilities
├── config/
│   └── default.json           # Default configuration
├── recordings/                # Saved recordings (gitignored)
├── models/                    # AI model artifacts (gitignored)
├── tests/                     # Test suite
├── pyproject.toml             # Project config and dependencies
├── .env.example               # Environment template
├── AGENTS.md                  # Project notes for AI agents
└── README.md
```

## Built-in Workflows

| Workflow           | Description                                      |
|-------------------|--------------------------------------------------|
| `check_health`    | Verify system health, check alerts, storage, firmware |
| `firmware_update` | Upload and install firmware update                |
| `idrac_plugin_installation` | Install or update an iDRAC plugin via the web UI |
| `power_cycle`     | Graceful power cycle with state verification      |

## Supported iDRAC Versions

- **iDRAC 10** -- Tested and fully supported (Clarity UI)
- **iDRAC 9** -- Primary target, well-tested selectors
- **iDRAC 8** -- Basic support, some selectors may differ

The AI element detection, fuzzy matching, and MCP accessibility-tree snapshots help bridge differences across iDRAC versions and firmware revisions.

## LLM Configuration

The AI features work with any OpenAI-compatible API. All AI settings use the `AI_` env prefix.

### Provider Examples

```env
# OpenAI (direct)
AI_OPENAI_API_KEY=sk-your-key
AI_MODEL=gpt-4o

# Anthropic
AI_OPENAI_API_KEY=sk-ant-your-key
AI_BASE_URL=https://api.anthropic.com/v1/
AI_MODEL=claude-sonnet-4-20250514

# Ollama (local)
AI_OPENAI_API_KEY=ollama
AI_BASE_URL=http://localhost:11434/v1
AI_MODEL=llama3.1

# LiteLLM / Dell internal gateway
AI_OPENAI_API_KEY=your-key
AI_BASE_URL=https://your-gateway/v1
AI_MODEL=openai/gpt-oss-120b
```

### Model Auto-Detection

When `AI_MODEL` is left blank (the default), the model is automatically resolved in this order:

1. `AI_MODEL` env var or `ai_model` in `config/default.json` (if non-empty)
2. Devin CLI config at `~/.config/cognition/config.json` (`agent.model` key)
3. Fallback to `gpt-4`

This means if you're running inside the Devin CLI, the project will automatically use your configured model with no extra setup.

### Configuration Loading Priority

Settings are resolved with the following priority (highest first):

1. **Environment variables** (e.g., `AI_MODEL=gpt-4o`)
2. **`.env` file** in the project root
3. **`config/default.json`** fallback defaults

### All Environment Variables

| Variable | Prefix | Default | Description |
|----------|--------|---------|-------------|
| `IDRAC_HOST` | `IDRAC_` | `192.168.1.100` | iDRAC host IP or hostname |
| `IDRAC_USERNAME` | `IDRAC_` | `root` | iDRAC login username |
| `IDRAC_PASSWORD` | `IDRAC_` | `calvin` | iDRAC login password |
| `IDRAC_PORT` | `IDRAC_` | `443` | iDRAC HTTPS port |
| `BROWSER_TYPE` | `BROWSER_` | `chromium` | Browser type |
| `BROWSER_HEADLESS` | `BROWSER_` | `false` | Run browser headless |
| `BROWSER_TIMEOUT` | `BROWSER_` | `30` | Default timeout (seconds) |
| `BROWSER_WINDOW_SIZE` | `BROWSER_` | `1920x1080` | Browser window size |
| `BROWSER_BACKEND` | `BROWSER_` | `playwright` | Backend: `playwright` or `playwright-mcp` |
| `AI_OPENAI_API_KEY` | `AI_` | (none) | API key for LLM provider |
| `AI_BASE_URL` | `AI_` | (none) | OpenAI-compatible API base URL |
| `AI_MODEL` | `AI_` | auto-detect | LLM model name |
| `AI_TEMPERATURE` | `AI_` | `0.1` | LLM sampling temperature |
| `PLUGIN_PATH` | `PLUGIN_` | (none) | File path for plugin/firmware auto-fill |
| `RECORDING_OUTPUT_DIR` | `RECORDING_` | `recordings` | Recording save directory |
| `RECORDING_CAPTURE_SCREENSHOTS` | `RECORDING_` | `true` | Capture screenshots per action |
| `RECORDING_CAPTURE_DOM` | `RECORDING_` | `true` | Capture DOM snapshots per action |
| `RECORDING_MIN_INTERVAL` | `RECORDING_` | `1.0` | Min seconds between captures |
| `AGENT_MAX_STEPS` | `AGENT_` | `50` | Max steps for the AI agent loop |
| `AGENT_STUCK_THRESHOLD` | `AGENT_` | `4` | Consecutive identical snapshots before stuck detection |
| `AGENT_REQUIRE_CONFIRMATION` | `AGENT_` | `true` | Prompt before destructive actions |
| `AGENT_ACTION_TIMEOUT` | `AGENT_` | `30` | Timeout per agent action (seconds) |
| `AGENT_MAX_SNAPSHOT_CHARS` | `AGENT_` | `50000` | Max chars in accessibility snapshot sent to LLM |
| `AGENT_SLIDING_WINDOW_SIZE` | `AGENT_` | `8` | Recent turns kept in full; older turns summarized |
| `MCP_SERVER_COMMAND` | `MCP_` | `npx` | Command to launch the Playwright MCP server |
| `MCP_SERVER_ARGS` | `MCP_` | `["@playwright/mcp@latest", ...]` | Arguments for the MCP server |
| `LOG_LEVEL` | `LOG_` | `INFO` | Logging level |
| `LOG_FILE` | `LOG_` | `logs/idrac_automation.log` | Log file path |

## Playwright MCP Backend

The project includes a fully integrated Playwright MCP backend that communicates with a [Playwright MCP server](https://github.com/microsoft/playwright-mcp) instead of driving the browser directly. In this mode, an LLM sees an accessibility-tree snapshot of each page and decides what to click, type, or navigate -- no CSS selectors required.

This powers three features: `explore` (free-form AI agent), `record --mcp` (AI-driven recording with real DOM metadata capture), and `run --backend playwright-mcp` (intent-based workflow execution). The `execute` command deliberately bypasses MCP to provide fully deterministic workflow replay using only strategies 1-6.

### How It Differs from Direct Playwright

| Aspect | Direct Playwright | Playwright MCP |
|--------|-------------------|----------------|
| Element targeting | Exact CSS/XPath selectors from YAML | Accessibility-tree refs chosen by the LLM |
| Determinism | Fully deterministic, repeatable | Non-deterministic (LLM interpretation varies per run) |
| Speed | Fast -- direct IPC to browser | Slower -- LLM inference round-trip per action |
| Resilience to UI changes | Breaks if a single selector changes | Adapts via visible text and ARIA role matching |
| Input required | Pre-defined YAML workflow with selectors | Natural language intent description |
| Generated workflow quality | N/A | Real DOM selectors captured during recording (CSS, ID, XPath) |

### Use Cases

1. **Ad-hoc natural language tasks** -- Run one-off iDRAC operations via `explore` without writing a YAML workflow.
2. **Self-healing workflows** -- Use `run --backend playwright-mcp` with `intent` fields: the engine tries the CSS selector first, falls back to LLM-based resolution on failure.
3. **Recording via exploration** -- Use `record --mcp --goal "..."` to have the agent explore iDRAC and capture a replayable session + YAML workflow.
4. **Exploratory QA** -- Open-ended tasks like "navigate to every settings page and screenshot each one" or "list all installed plugins".

### MCP Architecture

```
  CLI: idrac-auto explore "install the DTM plugin" -h 10.0.0.1
                |
                v
      +-------------------+
      |  BrowserAgent     |  <-- ai_engine/browser_agent.py
      |  (LLM agent loop) |      Observe -> Think -> Act cycle
      +--------+----------+
               |  Sends tool calls (browser_click, browser_type, ...)
               v
      +-------------------+
      |  MCPBrowserDriver |  <-- browser/mcp_driver.py
      +--------+----------+
               |  stdio JSON-RPC
               v
      +-------------------+
      |  Playwright MCP   |  <-- npx @playwright/mcp@latest
      |  Server           |      --ignore-https-errors
      +--------+----------+
               |
               v
      +-------------------+
      |  Chrome Browser    |
      +-------------------+
```

### Available MCP Tools

The Playwright MCP server exposes tools that the LLM calls through structured JSON-RPC:

| Tool | Purpose |
|------|---------|
| `browser_navigate` | Go to a URL |
| `browser_snapshot` | Get accessibility tree of current page |
| `browser_click` | Click an element by accessibility ref |
| `browser_type` | Type text into a focused element |
| `browser_select_option` | Select dropdown option |
| `browser_hover` | Hover over an element |
| `browser_drag` | Drag and drop |
| `browser_press_key` | Press keyboard key |
| `browser_file_upload` | Upload files to an input |
| `browser_screenshot` | Capture page screenshot |
| `browser_evaluate` | Execute JavaScript against an element (used for DOM metadata capture) |
| `browser_tab_new` | Open a new browser tab |
| `browser_tab_select` | Switch to a tab |
| `browser_tab_close` | Close a tab |
| `browser_tab_list` | List open tabs |
| `browser_wait` | Wait for a condition |
| `browser_console_messages` | Read browser console output |
| `browser_network_requests` | Inspect network activity |

### MCP Configuration

The MCP backend works out of the box with default settings:

```env
# Enable MCP backend globally (or use --backend flag per command)
BROWSER_BACKEND=playwright-mcp

# MCP server settings (defaults shown -- no changes needed)
MCP_SERVER_COMMAND=npx
MCP_SERVER_ARGS=["@playwright/mcp@latest", "--ignore-https-errors"]
```

Or in `config/default.json`:

```json
{
  "browser_backend": "playwright-mcp",
  "mcp_server_command": "npx",
  "mcp_server_args": ["@playwright/mcp@latest", "--ignore-https-errors"]
}
```

### Agent Configuration

The AI agent (used by `explore` and `record --mcp`) is configured via environment variables or `config/default.json`:

```env
AGENT_MAX_STEPS=50           # Max steps before the agent stops
AGENT_STUCK_THRESHOLD=4      # Identical snapshots before stuck detection triggers
AGENT_REQUIRE_CONFIRMATION=true  # Prompt before destructive actions (power cycle, delete, etc.)
AGENT_ACTION_TIMEOUT=30      # Timeout per action (seconds)
AGENT_MAX_SNAPSHOT_CHARS=50000   # Truncate accessibility snapshots beyond this length
AGENT_SLIDING_WINDOW_SIZE=8  # Recent turns kept in full detail; older turns are summarized
```

## Development

```bash
# Install dev dependencies
uv pip install -e ".[dev]"

# Run tests
pytest -v

# Lint
ruff check .

# Format
ruff format .
```

## License

MIT
