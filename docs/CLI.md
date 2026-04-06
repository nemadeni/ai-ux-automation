# CLI Reference — `idrac-auto`

> Technical specification for the iDRAC Browser Automation command-line interface.
>
> **Version:** 0.2.0  
> **Entry point:** `idrac-auto` (mapped to `idrac_automation.cli:main` in `pyproject.toml`)  
> **Framework:** [Click](https://click.palletsprojects.com/) command group with [Rich](https://rich.readthedocs.io/) console output

---

## Table of Contents

- [Installation & Invocation](#installation--invocation)
- [Global Behavior](#global-behavior)
- [Commands](#commands)
  - [`explore`](#explore) — AI agent navigation via natural language
  - [`record`](#record) — Capture browser interactions
  - [`replay`](#replay) — Replay a recorded session
  - [`analyze`](#analyze) — AI analysis of recordings
  - [`run`](#run) — Execute a YAML workflow
  - [`execute`](#execute) — Execute a YAML workflow (deterministic, no AI)
  - [`workflows`](#workflows) — List available workflows
  - [`recordings`](#recordings) — List saved recordings
- [Helper Functions](#helper-functions)
- [Exit Codes](#exit-codes)
- [Environment & Configuration](#environment--configuration)

---

## Installation & Invocation

```bash
# Install (editable dev mode)
pip install -e .

# Verify
idrac-auto --version
idrac-auto --help
```

The `idrac-auto` entry point is defined in `pyproject.toml`:

```toml
[project.scripts]
idrac-auto = "idrac_automation.cli:main"
```

---

## Global Behavior

| Aspect | Detail |
|--------|--------|
| **Click group** | `@click.group()` with `@click.version_option(version="0.2.0", prog_name="idrac-auto")` |
| **Console** | `rich.console.Console()` singleton used for all output |
| **Config loading** | Lazy — `_load_config()` is called at command entry, not at group level |
| **Password prompting** | Commands that need a password will call `click.prompt("iDRAC password", hide_input=True)` when no password is provided via `--password` or config |
| **Error display** | Errors are printed via `console.print("[red]Error: ...[/red]")` followed by `sys.exit(1)` |

---

## Commands

### `explore`

**Purpose:** Free-form AI agent navigation of the iDRAC web UI via a natural language prompt. No YAML workflows or CSS selectors required — the agent reads accessibility snapshots and decides actions autonomously.

**Backend:** Always uses Playwright MCP (`MCPBrowserDriver` + `BrowserAgent`).

```
idrac-auto explore PROMPT [OPTIONS]
```

#### Arguments

| Argument | Required | Description |
|----------|----------|-------------|
| `PROMPT` | Yes | Natural language task description |

#### Options

| Option | Short | Type | Default | Description |
|--------|-------|------|---------|-------------|
| `--host` | `-h` | `TEXT` | **required** | iDRAC host IP or hostname |
| `--username` | `-u` | `TEXT` | from config | iDRAC username |
| `--password` | `-p` | `TEXT` | from config / prompted | iDRAC password |
| `--max-steps` | | `INT` | from config (`AGENT_MAX_STEPS`, default 50) | Maximum number of agent steps |
| `--headless / --no-headless` | | `FLAG` | `--headless` | Browser visibility |
| `--save-session` | `-s` | `TEXT` | none | Save agent session to this JSON file path |
| `--generate-workflow` | | `FLAG` | off | Convert agent session into a reusable YAML workflow |
| `--no-confirm` | | `FLAG` | off | Skip confirmation prompts for destructive actions |

#### Prerequisites

- `AI_OPENAI_API_KEY` must be configured (exits with error if missing).

#### Behavior

1. Loads config and applies CLI overrides (`host`, `username`, `password`, `max_steps`, `no_confirm`).
2. Displays a Rich `Panel` with session parameters (host, prompt, max steps, model, headless).
3. Creates an `MCPBrowserDriver` (always `playwright-mcp` backend).
4. Instantiates `BrowserAgent` and calls `agent.run()` with `login_first=True`.
5. Displays a Rich progress spinner during execution.
6. On completion, calls `_display_agent_results()` — a Rich `Table` showing each step's action, element, status, and LLM reasoning.
7. If `--save-session` is set, serializes the session via `save_agent_session()`.
8. If `--generate-workflow` is set and the session contains actions, runs the full analysis → workflow generation pipeline (`ActionAnalyzer` → `WorkflowGenerator`).

#### Output

- **Rich table** with columns: Step, Action, Element, Status, Reasoning.
- **Status line:** completion status, total steps, goal summary.
- **Summary:** `session.final_summary` if available.

#### Examples

```bash
# Check installed firmware
idrac-auto explore "check what firmware is installed" -h 10.0.0.1

# Install a plugin with explicit credentials
idrac-auto explore "install plugin from /tmp/dtm.exe" -h 10.0.0.1 -u root -p calvin

# Save session for later analysis
idrac-auto explore "is the RAID controller healthy?" -h 10.0.0.1 --save-session raid.json

# Generate a reusable workflow from the exploration
idrac-auto explore "update BIOS firmware" -h 10.0.0.1 --save-session bios.json --generate-workflow
```

---

### `record`

**Purpose:** Capture browser interactions with the iDRAC UI. Supports two modes: manual (JS-injection recorder with user driving the browser) and MCP (AI agent drives browser autonomously from a natural language goal).

```
idrac-auto record [OPTIONS]
```

#### Options

| Option | Short | Type | Default | Description |
|--------|-------|------|---------|-------------|
| `--name` | `-n` | `TEXT` | **required** | Recording session name |
| `--host` | `-h` | `TEXT` | from config | iDRAC host IP or hostname |
| `--username` | `-u` | `TEXT` | from config | iDRAC username |
| `--password` | `-p` | `TEXT` | from config / prompted | iDRAC password |
| `--output` | `-o` | `TEXT` | `recordings/` (from config) | Output directory |
| `--auto-login / --no-auto-login` | | `FLAG` | `--auto-login` | Automatically log in before recording |
| `--poll-interval` | | `FLOAT` | `2.0` | Seconds between action polls (manual mode) |
| `--mcp` | | `FLAG` | off | Use AI agent to record |
| `--goal` | `-g` | `TEXT` | none | Natural language goal (**required** with `--mcp`) |

#### Manual Mode (default)

1. Opens a visible browser (`headless=False`) pointed at `https://{host}:{port}`.
2. Waits 3 seconds for iDRAC SPA redirect.
3. If `--auto-login` is set and credentials are available, logs in via `LoginPage`.
4. Injects the JavaScript recorder via `ActionRecorder.start_recording()`.
5. Enters a poll loop: every `--poll-interval` seconds, calls `recorder.poll_actions()` and prints each captured action.
6. On `Ctrl+C` (KeyboardInterrupt) or browser disconnect, stops recording.
7. Saves the session to `{output}/{name}.json`.

**Output files:** `{name}.json` (recording).

#### MCP Mode (`--mcp --goal "..."`)

**Prerequisites:** `--goal` is required; `AI_OPENAI_API_KEY` must be configured.

1. Creates an `MCPBrowserDriver` (always `playwright-mcp`, `headless=False`).
2. Instantiates `BrowserAgent` and runs with the given goal.
3. Saves three output files:
   - `{name}_agent.json` — raw agent session
   - `{name}.json` — converted recording format
   - `{name}.yaml` — generated YAML workflow (via `ActionAnalyzer` + `WorkflowGenerator`)
4. Displays a completion panel with action count, status, and file names.

#### Examples

```bash
# Manual recording
idrac-auto record -n my-session -h 10.0.0.1 -u root -p calvin

# AI-driven recording
idrac-auto record -n firmware-check --mcp --goal "navigate to firmware page and list versions" -h 10.0.0.1
```

---

### `replay`

**Purpose:** Replay a previously recorded iDRAC session, using smart element location with a 6-strategy cascade and optional AI fallback.

```
idrac-auto replay RECORDING_FILE [OPTIONS]
```

#### Arguments

| Argument | Required | Description |
|----------|----------|-------------|
| `RECORDING_FILE` | Yes | Path to recording JSON file (must exist) |

#### Options

| Option | Short | Type | Default | Description |
|--------|-------|------|---------|-------------|
| `--speed` | `-s` | `FLOAT` | `1.0` | Playback speed multiplier (e.g., `2.0` = 2x faster) |
| `--host` | `-h` | `TEXT` | from recording | Override iDRAC host |
| `--headless / --no-headless` | | `FLAG` | `--no-headless` | Browser visibility (default: visible) |
| `--stop-on-failure / --continue-on-failure` | | `FLAG` | `--continue-on-failure` | Error handling strategy |
| `--auto-login / --no-auto-login` | | `FLAG` | auto-detect | Override login behavior detection |

#### Auto-Login Detection

When `--auto-login` / `--no-auto-login` is not explicitly set (default `None`), the command inspects the recording's actions:

- Checks for `INPUT` actions targeting known login selectors: `clr-form-control-1`, `clr-form-control-2`, `#user`, `#password`.
- If login actions are found → `auto_login=False` (skips auto-login, lets the recording handle it).
- If no login actions are found → `auto_login=True`.

#### Behavior

1. Loads the recording via `ActionRecorder.load_recording()`.
2. Navigates to the iDRAC host and waits for page load + 3-second SPA delay.
3. If auto-login is active, logs in via `LoginPage` and waits for the spinner overlay to disappear (up to 30 seconds).
4. Creates `ElementLocator` for multi-strategy element finding.
5. Runs `replayer.validate_session()` and prints any warnings.
6. Replays all actions via `replayer.replay_session()` with the given speed multiplier.
7. Displays results via `_display_replay_results()`.

#### Output

- **Rich table** with columns: Step, Action, Status, Found By, Error.
- **Summary line:** Total / Passed / Failed / Skipped / Duration.

#### Examples

```bash
# Basic replay
idrac-auto replay recordings/my-session.json

# Fast headless replay
idrac-auto replay recordings/my-session.json -s 3.0 --headless

# Replay against a different host, stop on first failure
idrac-auto replay recordings/my-session.json -h 10.0.0.2 --stop-on-failure
```

---

### `analyze`

**Purpose:** AI-powered analysis of recorded sessions to understand workflows, extract parameters, and generate reusable automation artifacts.

```
idrac-auto analyze RECORDING_FILES... [OPTIONS]
```

#### Arguments

| Argument | Required | Description |
|----------|----------|-------------|
| `RECORDING_FILES` | Yes (1+) | One or more paths to recording JSON files |

#### Options

| Option | Short | Type | Default | Description |
|--------|-------|------|---------|-------------|
| `--generate-workflow / --no-generate-workflow` | | `FLAG` | `--generate-workflow` | Generate a YAML workflow |
| `--generate-script / --no-generate-script` | | `FLAG` | `--no-generate-script` | Generate a standalone Python script (single-recording only) |
| `--output-dir` | `-o` | `TEXT` | `recordings/` (from config) | Output directory for generated files |

#### Prerequisites

- `AI_OPENAI_API_KEY` must be configured.

#### Single-Recording Mode

When a single `RECORDING_FILE` is provided:

1. Loads the recording and analyzes it via `ActionAnalyzer.analyze_recording()`.
2. Displays a Rich `Panel` with: workflow name, description, intent, confidence, key pages, tags.
3. Lists extracted steps, parameters, and suggested optimizations.
4. If `--generate-workflow` is set, generates and saves a YAML workflow.
5. If `--generate-script` is set, generates and saves a standalone Python script.

#### Output

- Analysis panel (name, description, intent, confidence, pages, tags)
- Steps list
- Extracted parameters
- Suggested optimizations
- Generated files: `{workflow_name}.yaml`, optionally `{workflow_name}.py`

#### Examples

```bash
# Single recording analysis
idrac-auto analyze recordings/firmware-check.json

# Analysis with script generation
idrac-auto analyze recordings/firmware-check.json --generate-script -o output/
```

---

### `run`

**Purpose:** Execute a YAML workflow definition against an iDRAC host. Supports both selector-based (Playwright) and intent-based (Playwright MCP) execution. The workflow engine uses a 7-strategy element finding cascade (the same 6 DOM strategies as the replayer, plus LLM-based intent resolution as strategy 7).

```
idrac-auto run WORKFLOW_FILE [OPTIONS]
```

#### Arguments

| Argument | Required | Description |
|----------|----------|-------------|
| `WORKFLOW_FILE` | Yes | Path to a YAML file **or** name of a builtin workflow |

#### Options

| Option | Short | Type | Default | Description |
|--------|-------|------|---------|-------------|
| `--host` | `-h` | `TEXT` | **required** | iDRAC host IP or hostname |
| `--username` | `-u` | `TEXT` | from config | iDRAC username |
| `--password` | `-p` | `TEXT` | from config / prompted | iDRAC password |
| `--param` | `-P` | `TEXT` (multiple) | none | Workflow parameter as `key=value` (repeatable) |
| `--headless / --no-headless` | | `FLAG` | `--headless` | Browser visibility |
| `--dry-run` | | `FLAG` | off | Validate workflow without executing |
| `--backend` | `-b` | `CHOICE` | from config | Browser backend: `playwright` or `playwright-mcp` |

#### Workflow Name Resolution

The `_resolve_workflow_file()` function resolves `WORKFLOW_FILE` in the following order:

1. **Exact path** — if the argument is an existing file, use it directly.
2. **Builtin directory** — search `idrac_automation/workflows/builtin/`:
   - Try exact filename: `{name}`, `{name}.yaml`, `{name}.yml`.
   - Fuzzy match: normalize to lowercase, replace hyphens/underscores/spaces with `_`, compare against all `.yaml`/`.yml` stems.
3. **Fall-through** — return the original string (Click will report a clear error).

#### Parameter Injection

Parameters are automatically populated with connection details:

```python
params = {
    "idrac_host": config.idrac.host,
    "username": config.idrac.username,
    "password": config.idrac.password,
}
```

Additional parameters from `--param` / `-P` are merged in. Format must be `key=value` (error if `=` is missing).

#### Backend Behavior

| Backend | Element Resolution | Use Case |
|---------|-------------------|----------|
| `playwright` (default) | 6-strategy DOM cascade (ID → CSS → XPath → parent ID + text → tag + text → broad text search) | Selector-based workflows with known CSS/XPath |
| `playwright-mcp` | 7-strategy cascade (6 DOM strategies + intent/LLM via `MCPElementResolver`) | Intent-based workflows for resilient element resolution |

When `playwright-mcp` is used, workflow steps with `intent` fields are resolved via accessibility snapshots — the LLM determines which element matches the described intent as the 7th strategy, enabling resilient element resolution without fragile CSS selectors.

#### Dry Run

With `--dry-run`:
- Loads and parses the workflow YAML.
- Displays the workflow panel (name, description, host, steps, headless).
- Validates that all required parameters are present.
- Does **not** launch a browser or execute any steps.

#### Output

- **Rich panel** at start with workflow name, description, host, step count, headless mode.
- **Rich progress spinner** during execution.
- **Rich table** with columns: Step, Name, Action, Status, Duration, Error.
- **Summary line:** status (completed/failed), steps completed/total, duration.

#### Examples

```bash
# Run a builtin workflow by name
idrac-auto run firmware_update -h 10.0.0.1 -u root -p calvin -P firmware_file=/tmp/bios.exe

# Run a custom workflow file
idrac-auto run ./my-workflow.yaml -h 10.0.0.1 --no-headless

# Dry run to validate
idrac-auto run idrac_plugin_installation -h 10.0.0.1 --dry-run

# Run with MCP backend for intent-based resolution
idrac-auto run firmware_update -h 10.0.0.1 -b playwright-mcp

# Multiple parameters
idrac-auto run my-workflow -h 10.0.0.1 -P key1=value1 -P key2=value2
```

---

### `execute`

**Purpose:** Execute a YAML workflow using only deterministic element-finding strategies (1-6). This is identical to `run` but hardcodes the direct Playwright backend — no MCP server, no LLM calls, and no AI dependencies. Strategy 7 (intent-based LLM resolution) is never available.

**Backend:** Always uses direct Playwright (`BrowserDriver` + `ElementLocator`).

```
idrac-auto execute WORKFLOW_FILE [OPTIONS]
```

#### Arguments

| Argument | Required | Description |
|----------|----------|-------------|
| `WORKFLOW_FILE` | Yes | Path to a YAML file **or** name of a builtin workflow |

#### Options

| Option | Short | Type | Default | Description |
|--------|-------|------|---------|-------------|
| `--host` | `-h` | `TEXT` | **required** | iDRAC host IP or hostname |
| `--username` | `-u` | `TEXT` | from config | iDRAC username |
| `--password` | `-p` | `TEXT` | from config / prompted | iDRAC password |
| `--param` | `-P` | `TEXT` (multiple) | none | Workflow parameter as `key=value` (repeatable) |
| `--headless / --no-headless` | | `FLAG` | `--headless` | Browser visibility |
| `--dry-run` | | `FLAG` | off | Validate workflow without executing |

#### Differences from `run`

| Aspect | `run` | `execute` |
|--------|-------|-----------|
| Backend | Configurable via `--backend` (`playwright` or `playwright-mcp`) | Always `playwright` (direct Playwright) |
| Strategy 7 (LLM intent) | Available when `--backend playwright-mcp` | Never available |
| AI dependencies | Optional (MCPElementResolver, OpenAI) | None |
| `intent` fields | Resolved via LLM when strategies 1-6 fail | Ignored (no resolver) |

#### Element Resolution

Uses the 6-strategy deterministic cascade only:

| # | Strategy | Description |
|---|----------|-------------|
| 1 | **ID** | `#elementId` — skips dynamic IDs |
| 2 | **CSS Selector** | Verbatim CSS selector |
| 3 | **XPath** | XPath expression |
| 4 | **Parent ID + Text** | Stable parent `#id` + descendant text |
| 5 | **Tag + Text** | `<tag>` with exact visible text |
| 6 | **Broad Text Search** | DOM-wide text match |

#### Behavior

1. Resolves the workflow file (same logic as `run` — supports builtin names and fuzzy matching).
2. Loads config and applies CLI overrides.
3. Displays a Rich `Panel` with workflow info, including `Mode: deterministic (strategies 1-6 only)`.
4. In dry-run mode, validates parameters and exits.
5. Creates a `BrowserDriver` (direct Playwright, never MCP).
6. Creates an `ElementLocator` for multi-strategy element finding.
7. Instantiates `WorkflowEngine` with no `mcp_element_resolver` — strategy 7 is structurally unavailable.
8. Executes the workflow and displays results via `_display_workflow_results()`.

#### Output

- **Rich panel** at start with workflow info and `Mode: deterministic (strategies 1-6 only)`.
- **Rich progress spinner** during execution.
- **Rich table** with columns: Step, Name, Action, Status, Duration, Error.
- **Summary line:** status (completed/failed), steps completed/total, duration.

#### Examples

```bash
# Execute a recorded workflow deterministically
idrac-auto execute recordings/ai-plugin-install.yaml -h 10.0.0.1 -u root -p calvin

# Execute a builtin workflow (no AI required)
idrac-auto execute check-health -h 10.0.0.1 -u root -p calvin

# Dry run to validate
idrac-auto execute idrac_plugin_installation -h 10.0.0.1 --dry-run

# Run with visible browser
idrac-auto execute recordings/my-workflow.yaml -h 10.0.0.1 --no-headless

# Multiple parameters
idrac-auto execute my-workflow -h 10.0.0.1 -P key1=value1 -P key2=value2
```

---

### `workflows`

**Purpose:** List available YAML workflow definitions.

```
idrac-auto workflows [OPTIONS]
```

#### Options

| Option | Short | Type | Default | Description |
|--------|-------|------|---------|-------------|
| `--directory` | `-d` | `TEXT` | `idrac_automation/workflows/builtin/` | Directory to search for workflows |

#### Behavior

1. Defaults to the builtin workflow directory (`idrac_automation/workflows/builtin/`).
2. Uses `WorkflowEngine.list_workflows()` to discover and parse all YAML files.
3. Displays a Rich `Table` if workflows are found; prints a warning if none.

#### Output

Rich table with columns:

| Column | Width | Content |
|--------|-------|---------|
| Name | 30 | Workflow name from YAML `name` field |
| Description | 50 | Workflow description (truncated to 50 chars) |
| Parameters | 30 | Comma-separated parameter names |
| File | 30 | Filename |

#### Examples

```bash
# List builtin workflows
idrac-auto workflows

# List workflows in a custom directory
idrac-auto workflows -d ./my-workflows/
```

---

### `recordings`

**Purpose:** List saved recording files.

```
idrac-auto recordings [OPTIONS]
```

#### Options

| Option | Short | Type | Default | Description |
|--------|-------|------|---------|-------------|
| `--directory` | `-d` | `TEXT` | `recordings/` (from config) | Directory to search for recordings |

#### Behavior

1. Defaults to the configured recording output directory.
2. Globs for `*.json` files and parses each one.
3. Handles corrupt JSON files gracefully (displays `(corrupt)`).

#### Output

Rich table with columns:

| Column | Width | Content |
|--------|-------|---------|
| Name | 30 | Recording name from JSON `name` field |
| Actions | 10 | Number of actions in the recording |
| Date | 20 | `start_time` (truncated to 19 chars) |
| Host | 20 | `idrac_host` from recording metadata |
| File | 30 | Filename |

#### Examples

```bash
# List recordings in default directory
idrac-auto recordings

# List recordings in a custom directory
idrac-auto recordings -d ./my-recordings/
```

---

## Helper Functions

Internal functions defined in `cli.py` that support the commands:

### `_load_config()`

```python
def _load_config():
```

Lazy-loads the `AppConfig` singleton via `idrac_automation.config.get_config()`. Called at the start of each command, not at the Click group level. This avoids configuration errors when running `--help`.

### `_create_browser_driver(config, headless=None, backend=None)`

```python
def _create_browser_driver(config, headless=None, backend=None):
```

Factory function for browser driver instances.

| Parameter | Effect |
|-----------|--------|
| `headless` | If not `None`, overrides `config.browser.headless` |
| `backend` | If not `None`, overrides `config.browser.backend` |

**Returns:**
- `MCPBrowserDriver` when `backend == "playwright-mcp"` — uses MCP protocol for LLM-driven browser control.
- `BrowserDriver` otherwise — standard Playwright automation.

Both drivers have `.setup()` called before returning.

### `_resolve_workflow_file(name_or_path)`

```python
def _resolve_workflow_file(name_or_path: str) -> str:
```

Resolves a workflow reference to an actual file path. Search order:

1. Existing file path → return as-is.
2. Builtin directory exact match: `{name}`, `{name}.yaml`, `{name}.yml`.
3. Builtin directory fuzzy match: case-insensitive, hyphen/underscore/space normalized.
4. Fall-through: return original string (allows Click/caller to report a clear error).

### `_display_replay_results(result)`

Formats a `ReplayResult` object as a Rich table with step-by-step status and a summary line showing total, passed, failed, skipped, and duration.

### `_display_workflow_results(result)`

Formats a `WorkflowResult` object as a Rich table with step name, action, status, duration, and error. Followed by a status summary line.

### `_display_agent_results(session)`

Formats an `AgentSession` object as a Rich table showing each agent step's action, target element, status, and LLM reasoning. Prints final status, step count, goal, and summary.

---

## Exit Codes

| Code | Meaning |
|------|---------|
| `0` | Success — command completed normally |
| `1` | General error — displayed via `console.print("[red]Error: ...[/red]")` + `sys.exit(1)` |
| `2` | Click usage error — missing required arguments/options (automatic from Click) |

Specific `sys.exit(1)` triggers in the codebase:

- Missing `--host` when required.
- Missing `--goal` when `--mcp` is used in `record`.
- Missing `AI_OPENAI_API_KEY` for AI-dependent commands (`explore`, `record --mcp`).
- Invalid `--param` format (no `=` separator) in `run`.
- Workflow file not found in `run`.

---

## Environment & Configuration

CLI options override values from the application configuration (`AppConfig`), which itself is populated from environment variables and `.env` files via `pydantic-settings`.

| CLI Option | Config Path | Environment Variable |
|------------|-------------|---------------------|
| `--host` | `config.idrac.host` | `IDRAC_HOST` |
| `--username` | `config.idrac.username` | `IDRAC_USERNAME` |
| `--password` | `config.idrac.password` | `IDRAC_PASSWORD` |
| `--max-steps` | `config.agent.max_steps` | `AGENT_MAX_STEPS` |
| `--backend` | `config.browser.backend` | `BROWSER_BACKEND` |
| `--headless` | `config.browser.headless` | `BROWSER_HEADLESS` |
| (n/a) | `config.ai.openai_api_key` | `AI_OPENAI_API_KEY` |
| (n/a) | `config.ai.model` | `AI_MODEL` |
| (n/a) | `config.idrac.port` | `IDRAC_PORT` |
| (n/a) | `config.recording.output_dir` | `RECORDING_OUTPUT_DIR` |

**Precedence:** CLI flag > environment variable > `.env` file > default value.
