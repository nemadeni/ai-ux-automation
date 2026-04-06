# Architecture Specification

## Project Overview

| Field   | Value                                                                                                                                              |
| ------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| Project | iDRAC Browser Automation (Playwright)                                                                                                              |
| Version | 0.2.0                                                                                                                                              |
| License | MIT                                                                                                                                                |
| Python  | >=3.11                                                                                                                                             |
| Purpose | AI-driven browser automation for Dell iDRAC web UI -- records user interactions, learns workflow patterns using LLM analysis, and automates repetitive iDRAC management tasks. |

---

## System Architecture

### High-Level Component Diagram

```
                    +------------------+
                    |   CLI (Click)    |
                    +--------+---------+
                             |
          +------------------+------------------+
          |                  |                  |
 +--------v---+     +-------v-------+    +-----v---------+
 |  Recorder  |     |   Replayer    |    |   Workflow     |
 |            |     |               |    |   Engine       |
 +--------+---+     +-------+-------+    +-----+---------+
          |                  |                  |
          +------------------+------------------+
                             |
              +--------------+--------------+
              |                             |
     +--------v---------+        +---------v----------+
     | BrowserDriver    |        | MCPBrowserDriver   |
     | (Direct PW)      |        | (MCP stdio)        |
     +--------+---------+        +---------+----------+
              |                             |
     +--------v---------+        +---------v----------+
     | Chromium Browser  |        | Playwright MCP     |
     |  (Playwright)     |        | Server (npx)       |
     +-------------------+        +--------------------+
```

### Module Layout

```
idrac_automation/
├── __init__.py                  # Package init, __version__ = "0.1.0"
├── cli.py                       # Click command group (8 commands, ~1070 lines)
├── config.py                    # Pydantic-settings configuration (~352 lines)
├── browser/
│   ├── driver.py                # Direct Playwright Chromium wrapper (~663 lines)
│   ├── element_locator.py       # Multi-strategy element finding + fuzzy matching
│   ├── mcp_driver.py            # MCP stdio client wrapping Playwright MCP server (~416 lines)
│   └── mcp_element_resolver.py  # Intent-based element resolution via LLM (~238 lines)
├── ai_engine/
│   ├── action_analyzer.py       # LLM-based recording analysis
│   ├── browser_agent.py         # Multi-turn LLM agent loop (~806 lines)
│   └── workflow_generator.py    # YAML/Python generation from analysis
├── recorder/
│   └── action_recorder.py       # JS injection + polling recorder (~584 lines)
├── replayer/
│   └── action_replayer.py       # 6-strategy replay with dedup + overlay handling
├── page_models/
│   ├── base_page.py             # Base Page Object Model
│   ├── login_page.py            # Login page (selectors: #user, #password, #btnLogin)
│   ├── dashboard_page.py        # System health dashboard
│   ├── firmware_page.py         # Firmware inventory/update
│   ├── storage_page.py          # RAID/disk management
│   └── power_page.py            # Power actions
├── workflows/
│   ├── workflow_engine.py       # YAML workflow executor (~1437 lines, 7-strategy element cascade)
│   └── builtin/
│       ├── check_health.yaml
│       ├── firmware_update.yaml
│       ├── power_cycle.yaml
│       └── idrac_plugin_installation.yaml
└── utils/
    ├── logger.py                # Structured logging setup
    └── helpers.py               # Common utilities (ensure_dir, etc.)
```

---

## Dual-Backend Architecture

The project supports two browser backends:

### 1. Direct Playwright (`BrowserDriver` in `browser/driver.py`)

- Launches Chromium via Playwright sync API.
- Element targeting via exact CSS/XPath selectors.
- Deterministic, repeatable execution.
- Used by: `record`, `replay`, `run --backend playwright`, `execute`.

### 2. Playwright MCP (`MCPBrowserDriver` in `browser/mcp_driver.py`)

- Communicates with a Playwright MCP server via stdio JSON-RPC.
- Uses `mcp` Python SDK (`ClientSession`, `StdioServerParameters`).
- Element targeting via accessibility-tree refs chosen by LLM.
- Non-deterministic (LLM interpretation varies per run).
- Used by: `explore`, `record --mcp`, `run --backend playwright-mcp`.

---

## Data Flow Patterns

### Recording Flow

```
User clicks in browser
  → JS event listeners capture
  → window.__idracRecorder.actions
  → Python polls every N seconds
  → RecordedAction dataclasses
  → RecordingSession
  → JSON file (with optional screenshots + DOM snapshots)
```

### Replay Flow

```
JSON recording file
  → Deduplication + validation
  → 6-strategy element finding cascade
  → Action execution (click, input, select, etc.)
  → Per-action result tracking
```

### Workflow Engine Flow (`run` and `execute` commands)

```
YAML workflow file
  → Parameter substitution
  → 7-strategy element finding cascade (polling loop for strategies 1-6)
    (ID → CSS → XPath → parent ID + text → tag + text
     → broad text search → intent/LLM via MCP)
  → Step execution with retry/skip/abort
  → WorkflowResult
```

The `execute` command uses the same engine but with no MCP resolver configured,
so only strategies 1-6 (deterministic) are available.

### AI Analysis Flow

```
Recording JSON
  → ActionAnalyzer sends to LLM
  → Structured analysis (intent, steps, params)
  → WorkflowGenerator
  → YAML workflow definition and/or Python script
```

### Agent (Explore) Flow

```
Natural language goal
  → BrowserAgent
  → Navigate to start URL
  → Loop: snapshot → LLM decides action → execute via MCPBrowserDriver
  → until done/stuck/max_steps
  → AgentSession result
```

---

## Key Design Decisions

1. **Lazy imports in CLI** -- Heavy dependencies (Playwright, OpenAI) are imported inside command functions, not at module level, for fast CLI startup.

2. **Singleton config** -- `AppConfig` via `get_config()` is a cached singleton.

3. **Pydantic-settings with 3-layer priority** -- env vars > `.env` file > `config/default.json`.

4. **Context manager support** -- Both `BrowserDriver` and `MCPBrowserDriver` support `with` statements.

5. **Async-to-sync bridge in MCP** -- `MCPBrowserDriver` creates its own `asyncio.new_event_loop()` and uses `run_until_complete()` to expose a synchronous API over the async MCP SDK.

6. **Sliding window for agent history** -- The `BrowserAgent` uses a configurable sliding window to compress older conversation turns, keeping recent turns in full detail to manage token usage.

7. **Destructive action gating** -- The agent checks actions against a keyword list and prompts for user confirmation before executing potentially dangerous operations.

8. **Deterministic workflow pipeline** -- The recording pipeline captures 12 DOM metadata fields per element, builds attribute-based selectors (`data-testid` > `name` > `aria-label` > `placeholder`), and strips ephemeral MCP refs. This ensures AI-generated workflows resolve via strategies 1-6 without LLM fallback. The `execute` command enforces this by excluding the MCP resolver entirely.

---

## Dependencies

### Core

| Package                   | Version    | Role                      |
| ------------------------- | ---------- | ------------------------- |
| `playwright`              | >=1.49.0   | Browser automation        |
| `openai`                  | >=1.58.0   | LLM API client            |
| `pydantic`                | >=2.10.0   | Data validation           |
| `pydantic-settings`       | >=2.7.0    | Configuration management  |
| `click`                   | >=8.1.7    | CLI framework             |
| `rich`                    | >=13.9.0   | Terminal output formatting |
| `pyyaml`                  | >=6.0.0    | Workflow YAML parsing     |
| `python-dotenv`           | >=1.0.0    | `.env` file loading       |
| `mcp`                     | >=1.0.0    | MCP protocol SDK          |

### Dev

| Package       | Version  | Role             |
| ------------- | -------- | ---------------- |
| `pytest`      | >=8.3.0  | Test framework   |
| `pytest-cov`  | >=6.0.0  | Coverage reports |
| `ruff`        | >=0.8.0  | Linter/formatter |

---

## iDRAC-Specific Considerations

- **Target platform**: iDRAC 9 is the primary target (single-page app at `/restgui/start.html`).
- **SSL certificates**: Self-signed SSL certs handled by `ignore_https_errors=True`.
- **Session timeouts**: Session timeout dialogs handled via `page.on("dialog", ...)`.
- **Iframes**: iDRAC uses iframes in some views -- use `page.frame_locator()`.
- **Login page selectors**: `#user`, `#password`, `#btnLogin`.
