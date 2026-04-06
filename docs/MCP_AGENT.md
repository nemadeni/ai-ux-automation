# MCP Browser Agent System

> Specification and reference for the MCP-based browser automation subsystem.

This document covers the three core modules that make up the MCP browser agent
pipeline: the **MCPBrowserDriver** transport layer, the **MCPElementResolver**
LLM-assisted element finder, and the **BrowserAgent** autonomous agent loop.

---

## Table of Contents

- [Architecture Overview](#architecture-overview)
- [MCPBrowserDriver](#mcpbrowserdriver)
  - [Module Location](#module-location)
  - [Lifecycle](#lifecycle)
  - [Platform-Specific Behaviour (Linux / WSL2)](#platform-specific-behaviour-linux--wsl2)
  - [API Reference](#api-reference)
  - [Snapshot Parsing Helpers](#snapshot-parsing-helpers)
  - [Internal Helpers](#internal-helpers)
- [MCPElementResolver](#mcpelementresolver)
  - [Module Location](#module-location-1)
  - [Configuration](#configuration)
  - [LLM Prompt Template](#llm-prompt-template)
  - [API Reference](#api-reference-1)
  - [ElementNotFoundError](#elementnotfounderror)
- [BrowserAgent](#browseragent)
  - [Module Location](#module-location-2)
  - [Data Structures](#data-structures)
  - [Agent Loop](#agent-loop)
  - [Message Construction (Sliding Window)](#message-construction-sliding-window)
  - [LLM Response Format](#llm-response-format)
  - [Destructive Action Safety Gate](#destructive-action-safety-gate)
  - [Stuck Detection](#stuck-detection)
  - [Conversion Utilities](#conversion-utilities)
  - [Serialisation](#serialisation)
  - [Helper Functions](#helper-functions)

---

## Architecture Overview

```
┌────────────────────┐        JSON-RPC / stdio        ┌───────────────────────┐
│   BrowserAgent     │ ──────────────────────────────► │  Playwright MCP       │
│   (ai_engine/)     │   MCPBrowserDriver              │  Server               │
│                    │   (browser/)                     │  (npx @playwright/    │
│   LLM ◄──snapshot──┤                                 │   mcp@latest)         │
│       ──action────►├─── browser_click ──────────────►│                       │
│                    │◄── accessibility tree ──────────│       Chromium        │
└────────┬───────────┘                                 └───────────────────────┘
         │
         │  optional
         ▼
┌────────────────────┐
│ MCPElementResolver  │
│ (browser/)          │
│ LLM + snapshot →   │
│ ref ID resolution   │
└────────────────────┘
```

The system forms a closed loop:

1. **MCPBrowserDriver** launches a Playwright MCP server as a subprocess and
   exposes a synchronous Python API that maps one-to-one with MCP tool calls.
2. **BrowserAgent** orchestrates a multi-turn conversation: it takes an
   accessibility snapshot via the driver, feeds it to an LLM, parses the
   resulting action JSON, executes the action through the driver, and repeats.
3. **MCPElementResolver** is an optional module used by the workflow engine to
   locate page elements by natural-language intent when CSS selectors fail.

---

## MCPBrowserDriver

### Module Location

`idrac_automation/browser/mcp_driver.py` (416 lines)

### Lifecycle

```python
driver = MCPBrowserDriver(config)
driver.setup()          # 1. Launch MCP server, establish session
# ... use driver ...
driver.close()          # 4. Tear down session and subprocess
```

The driver also supports the context manager protocol:

```python
with MCPBrowserDriver(config) as driver:
    driver.navigate("https://192.168.1.100")
```

#### Step-by-step startup

| Phase | Method | What happens |
|-------|--------|--------------|
| 1 | `setup()` | Builds the command line (`npx @playwright/mcp@latest` + flags from config). Applies platform-specific adjustments. Creates a dedicated `asyncio` event loop. Calls `_async_setup(cmd)`. |
| 2 | `_async_setup(cmd)` | Creates `StdioServerParameters(command, args, env)`. Opens `stdio_client` context manager to get read/write streams. Opens `ClientSession` over those streams. Calls `session.initialize()`. Lists available tools for debug logging. |
| 3 | (runtime) | All tool calls go through `_call_tool(tool_name, arguments)` which delegates to `loop.run_until_complete(session.call_tool(...))`. |
| 4 | `close()` | Calls `_async_close()` which exits the `ClientSession` and `stdio_client` context managers in order. Clears session and loop references. |

#### Dependencies

The `mcp` Python SDK is imported lazily in `_async_setup()`:

```python
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
```

An `ImportError` is raised with installation instructions if the package is
missing.

### Platform-Specific Behaviour (Linux / WSL2)

When `sys.platform == "linux"`, the driver applies three adjustments to the MCP
server command line:

| Adjustment | Flag(s) | Rationale |
|-----------|---------|-----------|
| Sandbox disable | `--no-sandbox` | Required for running Chromium under WSL2 without root. |
| System Chrome detection | `--browser chrome --executable-path <path>` | Prefers `google-chrome` or `chromium-browser` (via `shutil.which`) over Playwright's bundled Chromium for better WSLg display support. |
| Viewport size | `--viewport-size=WxH` | Added from `config.browser.window_width` and `window_height` unless already specified. |

These flags are only added if they are not already present in
`config.mcp.server_args`.

### API Reference

All public methods are synchronous. Each delegates to `_call_tool()` which runs
the async MCP call on the driver's private event loop.

#### Navigation

| Method | MCP Tool | Parameters | Returns |
|--------|----------|------------|---------|
| `navigate(url)` | `browser_navigate` | `{"url": url}` | Snapshot text |
| `go_back()` | `browser_go_back` | `{}` | Snapshot text |
| `go_forward()` | `browser_go_forward` | `{}` | Snapshot text |

#### Observation

| Method | MCP Tool | Parameters | Returns |
|--------|----------|------------|---------|
| `snapshot()` | `browser_snapshot` | `{}` | Accessibility tree text with `[ref=eXX]` identifiers. Also cached as `_last_snapshot`. |
| `screenshot(path=None)` | `browser_screenshot` | `{"path": str}` (optional) | Raw MCP result |
| `get_console_messages()` | `browser_console_messages` | `{}` | Console log text |
| `get_network_requests()` | `browser_network_requests` | `{}` | Network log text |

#### Interaction

| Method | MCP Tool | Parameters | Returns |
|--------|----------|------------|---------|
| `click(ref)` | `browser_click` | `{"ref": ref}` | Result text |
| `type(ref, text)` | `browser_type` | `{"ref": ref, "text": text}` | Result text |
| `select_option(ref, value)` | `browser_select_option` | `{"ref": ref, "value": value}` | Result text |
| `hover(ref)` | `browser_hover` | `{"ref": ref}` | Result text |
| `press_key(key)` | `browser_press_key` | `{"key": key}` | Result text |
| `file_upload(paths)` | `browser_file_upload` | `{"paths": paths}` | Result text |
| `handle_dialog(accept, text=None)` | `browser_handle_dialog` | `{"accept": bool, "text": str}` | Result text |

#### Wait

| Method | MCP Tool | Parameters | Notes |
|--------|----------|------------|-------|
| `wait(seconds)` | `browser_wait` | `{"time": int(seconds * 1000)}` | Converts seconds to milliseconds |

#### Tab Management

| Method | MCP Tool | Parameters |
|--------|----------|------------|
| `tab_list()` | `browser_tab_list` | `{}` |
| `tab_create(url=None)` | `browser_tab_create` | `{"url": url}` (optional) |
| `tab_select(index)` | `browser_tab_select` | `{"index": index}` |
| `tab_close(index=None)` | `browser_tab_close` | `{"index": index}` (optional) |

#### Utility

| Method | MCP Tool | Parameters |
|--------|----------|------------|
| `evaluate(script)` | `browser_evaluate` | `{"expression": script}` |
| `resize(width, height)` | `browser_resize` | `{"width": width, "height": height}` |
| `pdf_save(path=None)` | `browser_pdf_save` | `{"path": path}` (optional) |

### Snapshot Parsing Helpers

These methods search the accessibility tree text for element references without
requiring an LLM call.

#### `find_ref_by_text(text, snapshot=None) -> str | None`

Searches for `text` in the snapshot (or `_last_snapshot` if not provided).

1. **Exact match** - looks for `"<text>" ... [ref=eXX]` patterns.
2. **Broad match** - scans each line case-insensitively; returns the first
   `[ref=eXX]` on a matching line.

#### `find_ref_by_role(role, name=None, snapshot=None) -> str | None`

Searches for lines starting with `- <role>` and optionally containing
`"<name>"`. Returns the first matching `ref` ID.

### Internal Helpers

#### `_extract_text(result) -> str`

Extracts plain text from an MCP tool result. Handles three cases:

| Input | Behaviour |
|-------|-----------|
| `None` | Returns `""` |
| `str` | Returns as-is |
| Object with `.content` list | Joins `.text` from each content block |
| Anything else | `str(result)` |

#### `_last_snapshot`

Cached string from the most recent `snapshot()` call. Used as the default by
the `find_ref_by_*` helpers.

---

## MCPElementResolver

### Module Location

`idrac_automation/browser/mcp_element_resolver.py` (238 lines)

### Configuration

| Constant / Setting | Value | Description |
|-------------------|-------|-------------|
| `_CONFIDENCE_THRESHOLD` | `0.3` | Minimum LLM confidence score to accept a match |
| OpenAI `api_key` | From `config.ai.openai_api_key` | Falls back to `"not-needed"` for local models |
| `base_url` | From `config.ai.base_url` | When set, also creates `httpx.Client(verify=False)` for self-signed certs |
| `model` | From `config.ai.model` | LLM model identifier |
| `temperature` | From `config.ai.temperature` | Sampling temperature |

### LLM Prompt Template

```
Given this accessibility tree of a Dell iDRAC web page:

{snapshot}

I need to find the element that matches this description:
Intent: {intent}
Action to perform: {action_type}
Step context: {step_name}

Respond with ONLY a JSON object:
{
  "ref": "eXX",
  "confidence": 0.0-1.0,
  "reasoning": "why this element matches",
  "element_description": "what the element is"
}

If no element matches, set ref to "" and confidence to 0.
```

### API Reference

#### `resolve_by_intent(intent, action_type="click", step_name="", timeout=30) -> (ref_id, element_description)`

Primary resolution method. Repeatedly takes snapshots and asks the LLM to
identify the target element until the timeout expires.

**Algorithm:**

```
deadline = now + timeout
loop:
    snapshot = driver.snapshot()
    if snapshot is empty:
        log warning, retry
    else:
        result = ask_llm(intent, action_type, step_name, snapshot)
        if result.ref and result.confidence >= 0.3:
            return (ref, description)
        else:
            log low confidence, continue
    if past deadline:
        break
    sleep 1 second
raise ElementNotFoundError
```

**Raises:** `ElementNotFoundError` if no element is found within the timeout.

#### `resolve_with_fallback(selector, intent, page, action_type="click", timeout=30) -> Locator | (ref, description)`

Two-phase resolution:

1. **CSS/XPath selector** - tries `page.locator(selector).wait_for(timeout)`
   using direct Playwright. Returns the `Locator` on success.
2. **MCP intent fallback** - on any exception from phase 1, delegates to
   `resolve_by_intent()`. Returns a `(ref, description)` tuple.

The caller must check the return type to determine which path was taken.

### ElementNotFoundError

```python
class ElementNotFoundError(Exception):
    intent: str    # The intent description that failed
    reason: str    # Explanation of why resolution failed
```

Raised by `resolve_by_intent()` when the element cannot be located within the
timeout. The `reason` contains either the last LLM confidence details or
`"no matching element returned by LLM"`.

---

## BrowserAgent

### Module Location

`idrac_automation/ai_engine/browser_agent.py` (806 lines)

### Data Structures

#### AgentAction

Records a single action decided and executed by the agent.

```python
@dataclass
class AgentAction:
    step_number: int
    action_type: str          # navigate, click, type, select_option, press_key,
                              # hover, wait, file_upload, screenshot, done
    ref: str = ""
    url: str = ""
    text: str = ""
    value: str = ""
    key: str = ""
    paths: list[str] = field(default_factory=list)
    element_description: str = ""
    element_role: str = ""
    element_name: str = ""
    llm_reasoning: str = ""
    snapshot_before: str = ""
    snapshot_after: str = ""
    page_url: str = ""
    timestamp: str = ""
    success: bool = True
    error_message: str = ""
    # DOM metadata captured via browser_evaluate before each action
    dom_text: str = ""              # Visible text content of the element
    dom_aria_label: str = ""        # aria-label attribute
    dom_name_attr: str = ""         # name attribute
    dom_placeholder: str = ""       # placeholder attribute
    dom_role: str = ""              # ARIA role
    dom_type: str = ""              # type attribute (for inputs)
    dom_data_testid: str = ""       # data-testid attribute
```

#### AgentSession

Complete record of an agent run, including all actions and outcome metadata.

```python
@dataclass
class AgentSession:
    name: str               # Auto-generated: agent_YYYYMMDD_HHMMSS
    goal: str               # Natural-language goal
    idrac_host: str
    start_time: str         # ISO 8601 UTC
    end_time: str = ""
    actions: list[AgentAction] = field(default_factory=list)
    status: str = ""        # completed | failed | max_steps_reached | stuck
    total_steps: int = 0
    model: str = ""
    final_summary: str = ""
    metadata: dict = field(default_factory=dict)
```

### Agent Loop

The `run()` method implements the core agent loop.

```
run(goal, start_url, login_first=True, username="", password="")
```

When `login_first` is `True` and credentials are provided, the goal is
augmented:

```
First, log in to iDRAC using username '<user>' and password '<pass>'.
After login, <original goal>
```

#### Flow

```
1. Navigate to start_url
2. Sleep 2 seconds (initial page load)
3. Take initial accessibility snapshot

4. FOR step = 1 .. max_steps:
   a. Build LLM messages (system + goal + sliding window history + snapshot)
   b. Call LLM  ->  raw JSON text
   c. Parse JSON into AgentAction
   d. IF require_confirmation AND action is destructive:
        Prompt user  ->  if declined, mark failed, continue
   e. IF action_type == "done":
        Mark session completed, break
   f. Execute action via MCPBrowserDriver
      - On success: take new snapshot
      - On failure: mark action failed, take fresh snapshot for recovery
   g. Stuck detection: if last N snapshots have identical MD5 hashes
        Mark session "stuck", break

5. IF loop exhausted without break:
     status = "max_steps_reached"

6. Generate summary via LLM
7. Return AgentSession
```

#### Action Execution

The `_execute_action()` method dispatches on `action_type`:

| Action Type | Driver Method | Key Arguments |
|-------------|--------------|---------------|
| `click` | `driver.click(ref)` | `ref` |
| `type` | `driver.type(ref, text)` | `ref`, `text` |
| `navigate` | `driver.navigate(url)` | `url` |
| `select_option` | `driver.select_option(ref, value)` | `ref`, `value` |
| `press_key` | `driver.press_key(key)` | `key` |
| `hover` | `driver.hover(ref)` | `ref` |
| `wait` | `driver.wait(seconds)` | `value` (parsed as float, default 2.0) |
| `file_upload` | `driver.file_upload(paths)` | `paths` |
| `screenshot` | `driver.screenshot()` | (none) |
| `done` | (no-op) | Handled by caller before dispatch |

After every action (except `done`) the driver sleeps 0.5 seconds, then takes a
fresh snapshot.

### Message Construction (Sliding Window)

The `_build_messages()` method constructs the LLM conversation using a sliding
window to keep context manageable.

```
┌─────────────────────────────────────────────────────────────────────┐
│  1. System message                                     (always)    │
│     IDRAC_SYSTEM_PROMPT + BROWSER_AGENT_INSTRUCTIONS               │
├─────────────────────────────────────────────────────────────────────┤
│  2. User message: "**Goal:** <goal>"                   (always)    │
├─────────────────────────────────────────────────────────────────────┤
│  3. Older turns (outside sliding window)               (optional)  │
│     Compressed to one-liner summaries in a single assistant msg    │
│     Format: "Step N: action_type 'desc' [ref=eXX] -- reasoning"   │
├─────────────────────────────────────────────────────────────────────┤
│  4. Recent turns (inside sliding window)               (optional)  │
│     For each action:                                               │
│       assistant: { action JSON }                                   │
│       user: "Action succeeded/FAILED.\nPage snapshot: ..."         │
├─────────────────────────────────────────────────────────────────────┤
│  5. Current turn                                       (always)    │
│     user: "Current page snapshot:\n```\n...\n```\n                 │
│            What should I do next to achieve the goal?"             │
└─────────────────────────────────────────────────────────────────────┘
```

The window size (`sliding_window_size`) and max snapshot character count
(`max_snapshot_chars`) are both read from `config.agent`.

### LLM Response Format

The agent expects the LLM to respond with a **single JSON object**:

```json
{
  "action": "click | type | navigate | select_option | press_key | hover | wait | file_upload | screenshot | done",
  "ref": "e12",
  "text": "value to type (for type action)",
  "url": "https://... (for navigate action)",
  "value": "option value (for select_option) or seconds (for wait)",
  "key": "Enter (for press_key action)",
  "paths": ["/path/to/file (for file_upload)"],
  "reasoning": "Brief explanation of why this action was chosen"
}
```

Only `action` and `reasoning` are always required. Other fields are
action-specific.

#### System Prompt Rules

The agent's system prompt includes these key instructions:

- Use `"done"` only when the goal is **fully accomplished** and the result is
  visible in the current snapshot.
- Do **not** say `"done"` right after login -- login is a prerequisite, not the
  goal.
- Only include fields relevant to the chosen action.
- Use element refs exactly as shown in the snapshot (e.g. `"e5"`, `"e42"`).
- If a page is loading or unchanged, use `wait` with a short delay.
- If stuck, try a different approach instead of repeating the same action.
- For login: type username, type password, click submit (in that order).
- When navigating menus, click the parent menu first, wait, then click the
  child.

### Destructive Action Safety Gate

The agent checks every action against a list of destructive keywords before
execution.

#### Keyword List

```python
DESTRUCTIVE_KEYWORDS = [
    "reboot", "reset", "shutdown", "power off", "power cycle",
    "format disk", "delete", "remove", "erase", "factory default",
    "factory reset", "clear log", "wipe", "firmware update",
    "flash firmware", "initialize raid", "destroy",
]
```

#### Detection

Four fields are concatenated and lowercased to form a search haystack:

- `action.element_description`
- `action.element_name`
- `action.llm_reasoning`
- `action.text`

If **any** keyword is found in the haystack and `config.agent.require_confirmation`
is `True`, the user is prompted via stdin:

```
============================================================
DESTRUCTIVE ACTION -- confirmation required
  Step:    3
  Action:  click e15
  Element: button "Reboot Server"
  Reason:  Need to reboot to apply firmware update
============================================================
Allow this action? [y/N]
```

If stdin is unavailable (e.g. CI environments), the action is automatically
denied. Declined actions are recorded with `success=False` and the error
message `"User declined destructive action"`.

### Stuck Detection

After each step, the last **N** snapshots (where N = `config.agent.stuck_threshold`)
are hashed with MD5. If all hashes are identical, the agent is considered stuck
and the session ends with `status = "stuck"`.

```python
def _detect_stuck(self, snapshots: list[str]) -> bool:
    n = self._settings.stuck_threshold
    if len(snapshots) < n:
        return False
    recent = snapshots[-n:]
    hashes = [hashlib.md5(s.encode()).hexdigest() for s in recent]
    return len(set(hashes)) == 1
```

### Conversion Utilities

#### `agent_session_to_recording(session) -> RecordingSession`

Converts an `AgentSession` into a `RecordingSession` for compatibility with the
analysis and workflow-generation pipelines.

**Action type mapping:**

| Agent Action | RecordedAction `ActionType` |
|-------------|---------------------------|
| `click` | `CLICK` |
| `type` | `INPUT` |
| `navigate` | `NAVIGATE` |
| `select_option` | `SELECT` |
| `press_key` | `KEYBOARD` |
| `hover` | `HOVER` |
| `wait` | `WAIT` |
| `screenshot` | `SCREENSHOT` |
| `scroll` | `SCROLL` |
| `done` | `ASSERT` (closest semantic match) |
| `file_upload` | `CLICK` (no direct equivalent) |

**ARIA role to HTML tag mapping:**

| ARIA Role | HTML Tag |
|-----------|----------|
| `button` | `button` |
| `link` | `a` |
| `textbox` | `input` |
| `checkbox` | `input` |
| `radio` | `input` |
| `combobox` | `select` |
| `listbox` | `select` |
| `option` | `option` |
| `heading` | `h2` |
| `img` | `img` |
| `navigation` | `nav` |
| `table` | `table` |
| `row` | `tr` |
| `cell` | `td` |
| `tab` | `button` |
| `menuitem` | `a` |
| `dialog` | `div` |

Each converted `RecordedAction` carries agent metadata in its `metadata` dict:

```python
metadata = {
    "ref": action.ref,
    "reasoning": action.llm_reasoning,
    "element_description": action.element_description,
    "agent_step": action.step_number,
    "success": action.success,
    # DOM metadata (populated when DOM capture succeeds)
    "dom_text": action.dom_text,
    "dom_aria_label": action.dom_aria_label,
    "dom_name_attr": action.dom_name_attr,
    "dom_placeholder": action.dom_placeholder,
    "dom_role": action.dom_role,
    "dom_type": action.dom_type,
    "dom_data_testid": action.dom_data_testid,
}
```

#### DOM Metadata in Recording Conversion

When converting an `AgentSession` to a `RecordingSession`, the converter now
uses DOM metadata to build robust selectors:

- **Selector preference**: `#id` (when non-dynamic) → attribute-based CSS
  (`[data-testid=...]` > `[name=...]` > `[aria-label=...]` > `[placeholder=...]`)
  → positional DOM selector from the agent's original capture.
- **Text field**: Uses `dom_text` (real visible text from the DOM) over the
  ARIA `element_name` from the accessibility snapshot.
- **XPath**: Preserved from the agent's DOM capture as a separate field.
- **Tag**: Preserved from the agent's DOM capture or mapped from ARIA role.

This ensures that downstream YAML workflows (generated by `WorkflowGenerator`)
contain deterministic locators that resolve via strategies 1-6.

### Serialisation

#### `save_agent_session(session, filepath)`

Serialises an `AgentSession` to a JSON file using `dataclasses.asdict()`.
Creates parent directories as needed.

#### `load_agent_session(filepath) -> AgentSession`

Deserialises an `AgentSession` from a JSON file. Reconstructs nested
`AgentAction` objects from the `"actions"` list.

### Helper Functions

#### `_parse_json_response(text, fallback=None) -> dict`

Robust JSON parser for LLM responses:

1. Strips leading/trailing whitespace.
2. Removes Markdown code fences (` ```json ... ``` ` or ` ``` ... ``` `).
3. Attempts `json.loads()`.
4. On failure, uses `re.search(r"\{[\s\S]*\}", text)` to extract the first
   JSON object.
5. Returns the `fallback` dict on total failure (default:
   `{"action": "wait", "value": "2", "reasoning": "Failed to parse LLM response"}`).

#### `_extract_element_info(ref, snapshot) -> (description, role, name)`

Extracts element metadata from a snapshot line matching `[ref=<ref>]`.

Snapshot lines follow the pattern:

```
role "name" [ref=eXX]
```

**Examples:**

| Snapshot Line | Returns |
|--------------|---------|
| `textbox "Username" [ref=e12]` | `('textbox "Username"', 'textbox', 'Username')` |
| `button "Submit" [ref=e20]` | `('button "Submit"', 'button', 'Submit')` |
| `separator [ref=e7]` | `('separator', 'separator', '')` |
| (no match) | `('', '', '')` |

---

## Configuration Dependencies

The agent system reads from three configuration sections:

| Section | Key Settings |
|---------|-------------|
| `config.mcp` | `server_command`, `server_args` -- MCP server launch parameters |
| `config.browser` | `headless`, `window_width`, `window_height` -- browser display settings |
| `config.ai` | `openai_api_key`, `base_url`, `model`, `temperature` -- LLM connection |
| `config.agent` | `max_steps`, `sliding_window_size`, `max_snapshot_chars`, `stuck_threshold`, `require_confirmation` -- agent behaviour |
| `config.idrac` | `host` -- target iDRAC address |
