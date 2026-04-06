# idrac\_automation — Internal Python API Reference

> **Package version:** `0.1.0`
>
> This document describes every public class, method, data structure, and
> module-level function exposed by the `idrac_automation` package.
> Organised by module.

---

## Table of Contents

- [idrac\_automation.config](#idrac_automationconfig)
- [idrac\_automation.browser.driver](#idrac_automationbrowserdriver)
- [idrac\_automation.browser.mcp\_driver](#idrac_automationbrowsermcp_driver)
- [idrac\_automation.browser.mcp\_element\_resolver](#idrac_automationbrowsermcp_element_resolver)
- [idrac\_automation.browser.element\_locator](#idrac_automationbrowserelement_locator)
- [idrac\_automation.recorder.action\_recorder](#idrac_automationrecorderaction_recorder)
- [idrac\_automation.replayer.action\_replayer](#idrac_automationreplayeraction_replayer)
- [idrac\_automation.ai\_engine.action\_analyzer](#idrac_automationai_engineaction_analyzer)
- [idrac\_automation.ai\_engine.browser\_agent](#idrac_automationai_enginebrowser_agent)
- [idrac\_automation.ai\_engine.workflow\_generator](#idrac_automationai_engineworkflow_generator)
- [idrac\_automation.workflows.workflow\_engine](#idrac_automationworkflowsworkflow_engine)
- [idrac\_automation.page\_models](#idrac_automationpage_models)
- [idrac\_automation.utils.logger](#idrac_automationutilslogger)
- [idrac\_automation.utils.helpers](#idrac_automationutilshelpers)

---

## `idrac_automation.config`

Configuration module.  Uses **pydantic-settings** to load configuration from
environment variables, a `.env` file, and a fallback `config/default.json`.

### Module-Level Functions

#### `get_config() -> AppConfig`

Singleton accessor.  On first call it constructs an `AppConfig` instance,
loading values from environment variables, `.env`, and
`config/default.json`.  Subsequent calls return the cached instance.

#### `_load_default_json() -> dict`

Loads `config/default.json` (relative to the project root) and returns
its contents as a dictionary.  Returns `{}` when the file does not exist.

#### `_read_devin_model() -> str`

Reads the AI model name from the Devin CLI configuration at
`~/.config/cognition/config.json`.  Extracts the `agent.model` key.
Strips JS-style single-line (`//`) and block (`/* */`) comments before
parsing.  Returns an empty string when the file is missing, unreadable,
or does not contain the expected key.

### Classes

#### `IdracConnectionSettings(BaseSettings)`

iDRAC connection parameters.

| Setting | `env_prefix` | Description |
|---------|-------------|-------------|
| — | `IDRAC_` | — |

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `host` | `str` | `"192.168.1.100"` | iDRAC host IP or hostname |
| `username` | `str` | `"root"` | iDRAC login username |
| `password` | `str` | `"calvin"` | iDRAC login password |
| `port` | `int` | `443` | iDRAC HTTPS port |

**Properties**

| Property | Return Type | Description |
|----------|-------------|-------------|
| `base_url` | `str` | Full base URL, e.g. `https://192.168.1.100:443` |

---

#### `BrowserSettings(BaseSettings)`

Browser / Playwright settings.

| Setting | `env_prefix` | Description |
|---------|-------------|-------------|
| — | `BROWSER_` | — |

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `type` | `str` | `"chromium"` | Browser type (`chromium`, `firefox`, or `webkit`) |
| `headless` | `bool` | `False` | Run browser in headless mode |
| `timeout` | `int` | `30` | Default timeout in seconds |
| `window_size` | `str` | `"1920x1080"` | Browser window size as `WIDTHxHEIGHT` |
| `extra_args` | `List[str]` | `[]` | Additional browser launch arguments |
| `backend` | `str` | `"playwright"` | Browser backend: `"playwright"` or `"playwright-mcp"` |

**Properties**

| Property | Return Type | Description |
|----------|-------------|-------------|
| `window_width` | `int` | Parsed width from `window_size` |
| `window_height` | `int` | Parsed height from `window_size` |

---

#### `AISettings(BaseSettings)`

AI / LLM settings.

| Setting | `env_prefix` | Description |
|---------|-------------|-------------|
| — | `AI_` | — |

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `openai_api_key` | `str` | `""` | OpenAI (or compatible provider) API key |
| `base_url` | `Optional[str]` | `None` | Base URL for an OpenAI-compatible API endpoint |
| `model` | `str` | auto-detect / `"gpt-4"` | LLM model name (auto-detected from Devin config when available) |
| `temperature` | `float` | `0.1` | LLM sampling temperature |

**Validators**

| Validator | Mode | Description |
|-----------|------|-------------|
| `_resolve_model` | `before` | Falls through to auto-detection (`_read_devin_model() or "gpt-4"`) when the value is empty |
| `_normalize_base_url` | `before` | Treats an empty string as `None` so callers can rely on truthiness |

---

#### `PluginSettings(BaseSettings)`

Plugin installation settings.

| Setting | `env_prefix` |
|---------|-------------|
| — | `PLUGIN_` |

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `path` | `str` | `""` | Full local path to the plugin package file (`.exe`, `.d9`, etc.) |

---

#### `RecordingSettings(BaseSettings)`

Session recording settings.

| Setting | `env_prefix` |
|---------|-------------|
| — | `RECORDING_` |

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `output_dir` | `str` | `"recordings"` | Directory where recordings and screenshots are saved |
| `capture_screenshots` | `bool` | `True` | Capture screenshots during recording |
| `capture_dom` | `bool` | `True` | Capture DOM snapshots during recording |
| `min_interval` | `float` | `1.0` | Minimum interval in seconds between captures |

---

#### `LoggingSettings(BaseSettings)`

Logging configuration.

| Setting | `env_prefix` |
|---------|-------------|
| — | `LOG_` |

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `level` | `str` | `"INFO"` | Log level |
| `file` | `str` | `""` | Optional log file path |

---

#### `MCPSettings(BaseSettings)`

MCP (Model Context Protocol) server settings.

| Setting | `env_prefix` |
|---------|-------------|
| — | `MCP_` |

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `server_command` | `str` | `"npx"` | Command to start the MCP server |
| `server_args` | `List[str]` | `["@playwright/mcp@latest"]` | Arguments passed to the server command |

---

#### `AgentSettings(BaseSettings)`

LLM browser agent settings.

| Setting | `env_prefix` |
|---------|-------------|
| — | `AGENT_` |

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `max_steps` | `int` | `50` | Maximum number of agent steps |
| `stuck_threshold` | `int` | `3` | Consecutive identical snapshots before declaring "stuck" |
| `require_confirmation` | `bool` | `True` | Prompt before destructive actions |
| `action_timeout` | `int` | `30` | Per-action timeout in seconds |
| `max_snapshot_chars` | `int` | `20000` | Maximum snapshot characters sent to LLM |
| `sliding_window_size` | `int` | `10` | Number of recent messages kept in the LLM context window |

---

#### `AppConfig(BaseSettings)`

Top-level configuration aggregator.  Composes all settings sub-models.

| Attribute | Type |
|-----------|------|
| `idrac` | `IdracConnectionSettings` |
| `browser` | `BrowserSettings` |
| `ai` | `AISettings` |
| `plugin` | `PluginSettings` |
| `recording` | `RecordingSettings` |
| `logging` | `LoggingSettings` |
| `mcp` | `MCPSettings` |
| `agent` | `AgentSettings` |

---

## `idrac_automation.browser.driver`

Browser driver management.  Wraps Playwright with convenience methods
tailored to automating the Dell iDRAC web UI, including self-signed
certificate handling, DOM snapshot extraction, and an injectable
action-recorder script.

### Module-Level Functions

#### `_to_playwright_selector(by: str, value: str) -> str`

Converts a Selenium-style `(by, value)` pair to a Playwright selector
string.

| `by` value | Playwright output |
|-----------|-------------------|
| `"id"` | `#value` |
| `"xpath"` | `xpath=value` |
| `"css selector"` | `value` (passthrough) |
| `"tag name"` | `value` (passthrough) |
| `"class name"` | `.value` |
| `"name"` | `[name="value"]` |
| `"link text"` | `a:has-text("value")` |
| `"partial link text"` | `a:has-text("value")` |

### Constants

#### `_RECORDER_JS`

JavaScript (~225 lines) injected into the browser to capture DOM events.
Tracks click, input, change, select, scroll, keyboard (modifier keys
+ Enter/Escape/Tab), and navigation (via `MutationObserver` and
`popstate`).  Recorded actions are stored in
`window.__idrac_recorded_actions`.

#### `_DOM_SNAPSHOT_JS`

JavaScript for simplified DOM tree extraction.  Walks the DOM to a
maximum depth of **8**, skipping `<script>`, `<style>`, and `<noscript>`
elements.  Returns a nested JSON structure with `tag`, `id`, `classes`,
`attrs`, `text`, and `children` keys.

### Classes

#### `BrowserDriver`

High-level browser driver wrapping Playwright's synchronous API.

```python
class BrowserDriver:
    def __init__(self, config: Optional[AppConfig] = None) -> None: ...
```

**Setup / Teardown**

| Method | Returns | Description |
|--------|---------|-------------|
| `setup()` | `BrowserDriver` | Launches Playwright Chromium with configured args; creates context with `ignore_https_errors=True` |
| `close()` | `None` | Closes browser and stops Playwright |
| `__enter__()` | `BrowserDriver` | Context manager entry — calls `setup()` |
| `__exit__(...)` | `None` | Context manager exit — calls `close()` |

**Chrome Launch Arguments** (always applied):

```
--ignore-certificate-errors
--no-sandbox
--disable-dev-shm-usage
--disable-gpu
--allow-insecure-localhost
--disable-background-timer-throttling
--disable-backgrounding-occluded-windows
--disable-renderer-backgrounding
--disable-hang-monitor
--disable-ipc-flooding-protection
--disable-features=TranslateUI
--disable-extensions
```

**Properties**

| Property | Type | Description |
|----------|------|-------------|
| `driver` | `Page` | The underlying Playwright `Page` instance |
| `page` | `Page` | Alias for `driver` |

**Navigation**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `navigate` | `(url: str)` | `None` | Navigate to a URL and wait for load |
| `get_current_url` | `()` | `str` | Return the current page URL |
| `get_window_size` | `()` | `dict` | Return `{"width": int, "height": int}` |
| `get_browser_info` | `()` | `dict` | Return browser name, version, viewport, and user agent |

**Element Finding**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `find_element` | `(by: str, value: str)` | `Locator` | Find a single element using Selenium-style selectors |
| `find_elements` | `(by: str, value: str)` | `List[Locator]` | Find all matching elements |

**Script Execution**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `execute_script` | `(script: str, *args)` | `Any` | Execute JavaScript in the page context |

**Waits**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `wait_for_element` | `(by: str, value: str, timeout: int)` | `Locator` | Wait for an element to appear |
| `wait_for_page_load` | `(timeout: int)` | `None` | Wait for `domcontentloaded` state |

**Content**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `get_page_source` | `()` | `str` | Return the full page HTML |
| `take_screenshot` | `(filepath: str)` | `Path` | Capture a screenshot, auto-creating parent directories |
| `get_dom_snapshot` | `()` | `Optional[dict]` | Extract a simplified DOM tree via `_DOM_SNAPSHOT_JS` |

**Recorder**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `inject_recorder_script` | `()` | `None` | Inject `_RECORDER_JS` into the page |
| `get_recorded_actions` | `()` | `list` | Retrieve and clear recorded actions from `window.__idrac_recorded_actions` |
| `clear_recorded_actions` | `()` | `None` | Clear the recorded actions buffer without retrieving |

---

## `idrac_automation.browser.mcp_driver`

Playwright MCP-based browser driver for LLM-driven automation.  Launches
a Playwright MCP server as a subprocess (`npx @playwright/mcp@latest`)
and communicates over stdio using the `mcp` Python SDK.

### Classes

#### `MCPBrowserDriver`

```python
class MCPBrowserDriver:
    def __init__(self, config: Optional[AppConfig] = None) -> None: ...
```

**Setup / Teardown**

| Method | Returns | Description |
|--------|---------|-------------|
| `setup()` | `MCPBrowserDriver` | Start the MCP server subprocess and establish a session |
| `close()` | `None` | Shut down the MCP session and server process |
| `__enter__()` | `MCPBrowserDriver` | Context manager entry |
| `__exit__(...)` | `None` | Context manager exit |

**Navigation**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `navigate` | `(url: str)` | `str` | Navigate to a URL; returns page snapshot |
| `go_back` | `()` | `str` | Go back in browser history |
| `go_forward` | `()` | `str` | Go forward in browser history |

**Observation**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `snapshot` | `()` | `str` | Get the accessibility-tree snapshot; each interactive element has a `[ref=eXX]` identifier |
| `screenshot` | `(path: Optional[str])` | `Any` | Capture a screenshot of the current page |
| `get_console_messages` | `()` | `str` | Get browser console log messages |
| `get_network_requests` | `()` | `str` | Get captured network requests |

**Interaction**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `click` | `(ref: str)` | `str` | Click an element by its accessibility ref |
| `type` | `(ref: str, text: str)` | `str` | Type text into a field identified by ref |
| `select_option` | `(ref: str, value: str)` | `str` | Select a dropdown option |
| `hover` | `(ref: str)` | `str` | Hover over an element |
| `press_key` | `(key: str)` | `str` | Press a keyboard key |
| `file_upload` | `(paths: list)` | `str` | Upload one or more files |
| `handle_dialog` | `(accept: bool, text: str)` | `str` | Accept or dismiss a dialog |

**Wait**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `wait` | `(seconds: int)` | `str` | Wait for a specified number of seconds |

**Tabs**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `tab_list` | `()` | `str` | List open browser tabs |
| `tab_create` | `(url: str)` | `str` | Create a new tab with the given URL |
| `tab_select` | `(index: int)` | `str` | Switch to a tab by index |
| `tab_close` | `(index: int)` | `str` | Close a tab by index |

**Utility**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `evaluate` | `(script: str)` | `str` | Execute JavaScript and return the result |
| `resize` | `(width: int, height: int)` | `str` | Resize the browser viewport |
| `pdf_save` | `(path: str)` | `str` | Save the current page as a PDF |

**Helpers**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `find_ref_by_text` | `(text: str, snapshot: Optional[str])` | `Optional[str]` | Find an element ref by its visible text content |
| `find_ref_by_role` | `(role: str, name: str, snapshot: Optional[str])` | `Optional[str]` | Find an element ref by ARIA role and name |

**Static Methods**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `_extract_text` | `(result) -> str` | `str` | Extract text content from an MCP tool call result |

---

## `idrac_automation.browser.mcp_element_resolver`

MCP Element Resolver — find page elements via accessibility snapshots +
LLM.  Used as a fallback when CSS/XPath selectors fail.

### Constants

| Constant | Value | Description |
|----------|-------|-------------|
| `_CONFIDENCE_THRESHOLD` | `0.3` | Minimum LLM confidence score to accept a match |
| `_RESOLVE_PROMPT` | *(template)* | LLM prompt template; placeholders: `{snapshot}`, `{intent}`, `{action_type}`, `{step_name}` |

### Classes

#### `ElementNotFoundError(Exception)`

Raised when intent-based element resolution fails.

| Attribute | Type | Description |
|-----------|------|-------------|
| `intent` | `str` | The natural-language intent that could not be resolved |
| `reason` | `str` | Explanation of why resolution failed |

---

#### `MCPElementResolver`

Resolve elements by intent description using MCP accessibility snapshots + LLM.

```python
class MCPElementResolver:
    def __init__(self, mcp_driver: MCPBrowserDriver, config: AppConfig) -> None: ...
```

**Public Methods**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `resolve_by_intent` | `(intent: str, action_type: str = "click", step_name: str = "", timeout: int = 30)` | `tuple[str, str]` | Find an element matching the intent; returns `(ref_id, element_description)`. Retries until timeout. Raises `ElementNotFoundError` on failure. |
| `resolve_with_fallback` | `(selector: str, intent: str, page: Any, action_type: str = "click", timeout: int = 30)` | `Locator \| tuple[str, str]` | Try CSS selector first (direct Playwright), fall back to MCP intent resolution. Returns a `Locator` if the selector matched, or `(ref, description)` if MCP resolution was needed. |

**Internal Methods**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `_ask_llm` | `(intent: str, action_type: str, step_name: str, snapshot: str)` | `dict[str, Any]` | Send snapshot + intent to the LLM and return parsed JSON result with keys: `ref`, `confidence`, `reasoning`, `element_description` |

---

## `idrac_automation.browser.element_locator`

Smart element locator with multi-strategy location and fuzzy-matching
fallback.  Designed to handle the often inconsistent or dynamic selectors
found in Dell iDRAC web UIs.

### Constants

| Constant | Description |
|----------|-------------|
| `_INTERACTIVE_TAGS` | Set of HTML tag names considered interactive: `a`, `button`, `input`, `select`, `textarea`, `label`, `details`, `summary`, `option` |
| `_INTERACTIVE_CSS` | CSS selector matching interactive/clickable elements (includes ARIA roles `button`, `link`, `tab`, `menuitem`, and `[onclick]`, `[tabindex]`) |

### Classes

#### `ElementLocator`

```python
class ElementLocator:
    def __init__(self, driver: Any) -> None: ...
```

The `driver` argument should be a `BrowserDriver` instance; the Playwright
`Page` is accessed via `driver.page`.

**Public Methods**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `find_by_multiple_strategies` | `(descriptor: Dict[str, str], timeout: int = ...)` | `Locator` | Tries strategies in order: **ID** → **CSS** → **XPath** → **link text** → **partial link text**. Raises `Exception` when no strategy succeeds. |
| `find_similar_element` | `(descriptor: Dict[str, str])` | `Locator` | Fuzzy matching against all interactive elements on the page. Uses weighted scoring: tag **0.15**, ID **0.30**, class **0.20**, text **0.35**. Minimum score threshold: **0.2**. |
| `generate_robust_selector` | `(element: Locator)` | `Dict[str, str]` | Generates multiple selector types for an element. Returns dict with keys: `css`, `xpath`, `id`, `text`. |
| `get_interactive_elements` | `()` | `List[Dict[str, Any]]` | Returns all interactive/clickable elements on the page. Each dict includes `tag`, `id`, `classes`, `text`, `href`, `type`, `selector`, `xpath`, `is_visible`, `bounding_box`. |

---

## `idrac_automation.recorder.action_recorder`

Action recorder for capturing user interactions in the iDRAC web UI.
Recorded sessions can be saved to disk and later replayed via
`ActionReplayer`.

### Enums

#### `ActionType(Enum)`

Types of user interactions that can be recorded.

| Member | Value |
|--------|-------|
| `CLICK` | `"click"` |
| `INPUT` | `"input"` |
| `SELECT` | `"select"` |
| `NAVIGATE` | `"navigate"` |
| `SCROLL` | `"scroll"` |
| `WAIT` | `"wait"` |
| `KEYBOARD` | `"keyboard"` |
| `HOVER` | `"hover"` |
| `SCREENSHOT` | `"screenshot"` |
| `ASSERT` | `"assert"` |

### Dataclasses

#### `RecordedAction`

A single recorded user interaction.

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `action_type` | `ActionType` | *(required)* | Type of interaction |
| `timestamp` | `str` | *(required)* | ISO-format timestamp |
| `target_selector` | `str` | `""` | CSS selector for the target element |
| `target_xpath` | `str` | `""` | XPath expression for the target element |
| `target_id` | `str` | `""` | DOM `id` attribute |
| `target_tag` | `str` | `""` | HTML tag name |
| `target_text` | `str` | `""` | Visible text content |
| `target_classes` | `list[str]` | `[]` | CSS class names |
| `value` | `str` | `""` | Value associated with the action |
| `coordinates` | `dict` | `{}` | Screen coordinates `{x, y}` |
| `url` | `str` | `""` | Page URL at time of action |
| `page_title` | `str` | `""` | Page title at time of action |
| `screenshot_path` | `str` | `""` | Path to captured screenshot |
| `dom_snapshot_path` | `str` | `""` | Path to captured DOM snapshot |
| `metadata` | `dict` | `{}` | Additional context |

**Methods**

| Method | Returns | Description |
|--------|---------|-------------|
| `to_dict()` | `dict` | Serializes to a plain dictionary; converts `ActionType` enum to its string value |
| `from_dict(data)` | `RecordedAction` | *Class method.* Deserializes from a dictionary |

---

#### `RecordingSession`

Container for a complete recording session.

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `name` | `str` | *(required)* | Human-readable session name |
| `start_time` | `str` | *(required)* | ISO-format start timestamp |
| `end_time` | `str` | `""` | ISO-format end timestamp |
| `idrac_host` | `str` | `""` | iDRAC host that was recorded |
| `actions` | `list[RecordedAction]` | `[]` | Ordered list of recorded actions |
| `metadata` | `dict` | `{}` | Additional session metadata (browser info, screen size, etc.) |

**Methods**

| Method | Returns | Description |
|--------|---------|-------------|
| `to_dict()` | `dict` | Serializes the entire session to a JSON-compatible dictionary |
| `from_dict(data)` | `RecordingSession` | *Class method.* Deserializes from a dictionary |

### Classes

#### `ActionRecorder`

```python
class ActionRecorder:
    def __init__(self, browser_driver: BrowserDriver, config: AppConfig) -> None: ...
```

**Public Methods**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `start_recording` | `(name: str)` | `None` | Creates output directory, injects JS recorder into the page, initialises a `RecordingSession` |
| `stop_recording` | `()` | `RecordingSession` | Performs a final `poll_actions()`, sets `end_time`, deactivates the recorder, returns the completed session |
| `poll_actions` | `()` | `list[RecordedAction]` | Collects events from the browser via `get_recorded_actions()`, enriches them with URL/title, optionally captures screenshots and DOM snapshots |
| `save_recording` | `(session: RecordingSession, filepath: str)` | `None` | *Static method.* Serializes the session to a JSON file at the given path |
| `load_recording` | `(filepath: str)` | `RecordingSession` | *Static method.* Deserializes a `RecordingSession` from a JSON file |

**Internal Methods**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `_auto_fill_file_input` | `(action: RecordedAction)` | `None` | Auto-populates file input actions with the `PLUGIN_PATH` from config |
| `_capture_screenshot` | `(action_index: int)` | `str` | Captures a screenshot, returns the file path |
| `_capture_dom_snapshot` | `(action_index: int)` | `str` | Captures a DOM snapshot, returns the file path |

---

## `idrac_automation.replayer.action_replayer`

Action replayer for reproducing recorded iDRAC UI interactions.  Takes a
`RecordingSession` and replays each captured action against a live iDRAC
web interface.

### Dataclasses

#### `ActionResult`

Outcome of replaying a single recorded action.

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `action_index` | `int` | *(required)* | Zero-based position within the session |
| `action_type` | `str` | *(required)* | String name of the action type |
| `status` | `str` | *(required)* | One of `"success"`, `"failed"`, `"skipped"` |
| `error_message` | `str` | `""` | Human-readable error description |
| `screenshot_path` | `str` | `""` | Path to post-action screenshot |
| `element_found_by` | `str` | `""` | Strategy that located the element (e.g. `"css_selector"`, `"xpath"`, `"id"`, `"ai_assisted"`) |

---

#### `ReplayResult`

Aggregate result of replaying an entire recording session.

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `session_name` | `str` | *(required)* | Name of the replayed session |
| `total_actions` | `int` | *(required)* | Total actions in the session |
| `successful` | `int` | `0` | Actions that replayed successfully |
| `failed` | `int` | `0` | Actions that failed |
| `skipped` | `int` | `0` | Actions that were skipped |
| `action_results` | `list[ActionResult]` | `[]` | Per-action results in session order |
| `duration_seconds` | `float` | `0.0` | Wall-clock replay duration |

### Classes

#### `ActionReplayer`

```python
class ActionReplayer:
    def __init__(
        self,
        browser_driver: BrowserDriver,
        element_locator: ElementLocator,
        config: AppConfig,
    ) -> None: ...
```

**Key Behaviours**

- **6-strategy element finding cascade** with 20 s timeout:
  1. By DOM `id` (skipping dynamically-generated IDs)
  2. By CSS selector
  3. By XPath
  4. By stable parent ID + descendant text match
  5. By tag + visible text (exact match)
  6. Broad XPath text search (exact, then `contains()`)

- **Pre-processing:** deduplication of consecutive identical actions and validation warnings.
- **Login auto-detection:** recognises iDRAC login pages and adapts replay.
- **Overlay handling:** waits for spinner overlays to disappear before acting.
- **File input interception:** uses `PLUGIN_PATH` config for file upload actions.
- **Dead session detection:** detects browser/connection loss and skips remaining actions.

**Public Methods**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `replay_session` | `(session: RecordingSession, speed: float = 1.0)` | `ReplayResult` | Replay all actions. `speed` is a multiplier (1.0 = original speed). |
| `replay_action` | `(action: RecordedAction)` | `ActionResult` | Replay a single action with element location and retry logic |
| `validate_session` | `(session: RecordingSession)` | `list[str]` | Pre-flight validation; returns warning strings |

---

## `idrac_automation.ai_engine.action_analyzer`

AI-powered analysis of recorded sessions.  Uses an LLM with deep iDRAC
domain knowledge to produce structured analysis results.

### Constants

| Constant | Description |
|----------|-------------|
| `IDRAC_SYSTEM_PROMPT` | System prompt embedding iDRAC domain knowledge (UI layout, common operations, firmware update workflows, power management, storage topology, etc.) |

### Classes

#### `ActionAnalyzer`

```python
class ActionAnalyzer:
    def __init__(self, config: AppConfig) -> None: ...
```

**Public Methods**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `analyze` | `(session: RecordingSession)` | `AnalysisResult` | Analyse a single recording session; returns structured insights |

---

## `idrac_automation.ai_engine.browser_agent`

Core multi-turn LLM browser agent for exploratory iDRAC automation.
Drives a browser via Playwright MCP, interpreting accessibility-tree
snapshots to decide which UI actions to take.

### Constants

| Constant | Type | Description |
|----------|------|-------------|
| `DESTRUCTIVE_KEYWORDS` | `list[str]` | Keywords triggering confirmation prompts: `"reboot"`, `"reset"`, `"shutdown"`, `"power off"`, `"power cycle"`, `"format disk"`, `"delete"`, `"remove"`, `"erase"`, `"factory default"`, `"factory reset"`, `"clear log"`, `"wipe"`, `"firmware update"`, `"flash firmware"`, `"initialize raid"`, `"destroy"` |
| `_ACTION_TYPE_MAP` | `dict` | Maps agent action strings to `ActionType` enum values |
| `_ROLE_TAG_MAP` | `dict` | Maps ARIA roles to HTML tag names |

### Dataclasses

#### `AgentAction`

A single action decided by the LLM browser agent.

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `step_number` | `int` | *(required)* | Sequential step number |
| `action_type` | `str` | *(required)* | One of: `navigate`, `click`, `type`, `select_option`, `press_key`, `hover`, `wait`, `file_upload`, `screenshot`, `done` |
| `ref` | `str` | `""` | Accessibility-tree element ref (e.g. `"e12"`) |
| `url` | `str` | `""` | URL for navigate actions |
| `text` | `str` | `""` | Text for type actions |
| `value` | `str` | `""` | Value for select/wait actions |
| `key` | `str` | `""` | Key name for press_key actions |
| `paths` | `list[str]` | `[]` | File paths for file_upload |
| `element_description` | `str` | `""` | Human-readable element description |
| `element_role` | `str` | `""` | ARIA role of the target element |
| `element_name` | `str` | `""` | Accessible name of the target element |
| `llm_reasoning` | `str` | `""` | LLM's reasoning for the action |
| `snapshot_before` | `str` | `""` | Accessibility snapshot before the action |
| `snapshot_after` | `str` | `""` | Accessibility snapshot after the action |
| `page_url` | `str` | `""` | Page URL when the action was taken |
| `timestamp` | `str` | `""` | ISO-format timestamp |
| `success` | `bool` | `True` | Whether the action succeeded |
| `error_message` | `str` | `""` | Error message if the action failed |
| `dom_text` | `str` | `""` | Visible text of the target element at action time |
| `dom_aria_label` | `str` | `""` | `aria-label` attribute of the target element |
| `dom_name_attr` | `str` | `""` | `name` attribute of the target element |
| `dom_placeholder` | `str` | `""` | `placeholder` attribute of the target element |
| `dom_role` | `str` | `""` | ARIA role of the target element |
| `dom_type` | `str` | `""` | `type` attribute of the target element (e.g. `"text"`, `"submit"`) |
| `dom_data_testid` | `str` | `""` | `data-testid` attribute of the target element |

---

#### `AgentSession`

Complete LLM agent session.

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `name` | `str` | *(required)* | Session name (auto-generated: `agent_YYYYMMDD_HHMMSS`) |
| `goal` | `str` | *(required)* | Natural-language goal |
| `idrac_host` | `str` | *(required)* | Target iDRAC host |
| `start_time` | `str` | *(required)* | ISO-format start timestamp |
| `end_time` | `str` | `""` | ISO-format end timestamp |
| `actions` | `list[AgentAction]` | `[]` | Ordered list of agent actions |
| `status` | `str` | `""` | Final status: `"completed"`, `"failed"`, `"max_steps_reached"`, `"stuck"` |
| `total_steps` | `int` | `0` | Total steps executed |
| `model` | `str` | `""` | LLM model used |
| `final_summary` | `str` | `""` | LLM-generated summary of what was accomplished |
| `metadata` | `dict` | `{}` | Additional metadata |

### Classes

#### `BrowserAgent`

Multi-turn LLM agent that drives a browser via Playwright MCP.

```python
class BrowserAgent:
    def __init__(self, mcp_driver: MCPBrowserDriver, config: AppConfig) -> None: ...
```

**Public Methods**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `run` | `(goal: str, start_url: str, login_first: bool = True, username: str = "", password: str = "")` | `AgentSession` | Execute the agent loop until the goal is achieved or limits are hit. The agent takes snapshots, asks the LLM for the next action, executes it, and loops. |

### Module-Level Functions

| Function | Signature | Returns | Description |
|----------|-----------|---------|-------------|
| `agent_session_to_recording` | `(session: AgentSession)` | `RecordingSession` | Convert an `AgentSession` to a `RecordingSession` for replay/analysis compatibility |
| `save_agent_session` | `(session: AgentSession, filepath: str)` | `None` | Serialize an `AgentSession` to a JSON file |
| `load_agent_session` | `(filepath: str)` | `AgentSession` | Deserialize an `AgentSession` from a JSON file |
| `_parse_json_response` | `(text: str, fallback: dict)` | `dict` | Parse JSON from LLM output, stripping code fences |
| `_extract_element_info` | `(ref: str, snapshot: str)` | `tuple[str, str, str]` | Extract `(role, name, description)` for an element ref from a snapshot string |

#### `_build_attr_selector(action: AgentAction) -> str`

Builds a stable CSS attribute selector from DOM metadata captured on an
`AgentAction`.  Preference order:

1. `[data-testid="..."]` (with tag prefix if available)
2. `[name="..."]` (with tag prefix if available)
3. `[aria-label="..."]` (with tag prefix if available)
4. `[placeholder="..."]` (defaults to `input` tag if no tag recorded)

Returns an empty string when none of these attributes are present.

---

## `idrac_automation.ai_engine.workflow_generator`

Converts analysis results into executable workflow definitions.

### Classes

#### `WorkflowGenerator`

```python
class WorkflowGenerator:
    def __init__(self, config: AppConfig) -> None: ...
```

**Public Methods**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `generate_yaml` | `(analysis_result)` | `str` | Convert an analysis result to a YAML workflow definition |
| `generate_python` | `(analysis_result)` | `str` | Convert an analysis result to a Python automation script |

Uses **Jinja2** templates for code generation.

### Module-Level Functions

#### `_build_attr_selector_from_metadata(metadata: dict) -> str`

Module-level helper that builds a CSS attribute selector from a recording
metadata dictionary.  Same preference order as `_build_attr_selector()`
but reads from dict keys (`dom_data_testid`, `dom_name_attr`,
`dom_aria_label`, `dom_placeholder`).

Returns an empty string when no usable attribute is found.

---

## `idrac_automation.workflows.workflow_engine`

Workflow execution engine.  Loads YAML workflow definitions and executes
them step-by-step using the browser driver and page models.  Uses a
7-strategy element finding cascade (ID → CSS → XPath → parent ID + text
→ tag + text → broad text search → intent/LLM).  Supports
parameterisation, conditional logic, and error recovery.

### Constants

| Constant | Description |
|----------|-------------|
| `_VALID_ACTIONS` | `frozenset` of valid step actions: `navigate`, `click`, `input`, `select`, `wait`, `screenshot`, `assert`, `conditional`, `script` |
| `_VALID_ON_FAILURE` | `frozenset` of valid failure strategies: `skip`, `abort`, `retry` |
| `_VALID_PARAM_TYPES` | `frozenset` of valid parameter types: `string`, `int`, `bool`, `file` |

### Dataclasses

#### `StepResult`

Result of a single workflow step execution.

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `step_name` | `str` | *(required)* | Name of the step |
| `action` | `str` | *(required)* | Action type |
| `status` | `str` | *(required)* | `"success"`, `"failed"`, or `"skipped"` |
| `error_message` | `str` | `""` | Error description |
| `duration_seconds` | `float` | `0.0` | Step execution time |
| `screenshot_path` | `str` | `""` | Path to post-step screenshot |

---

#### `WorkflowResult`

Aggregate result of a full workflow execution.

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `workflow_name` | `str` | *(required)* | Name of the workflow |
| `status` | `str` | *(required)* | `"completed"`, `"failed"`, or `"partial"` |
| `total_steps` | `int` | *(required)* | Total number of steps |
| `completed_steps` | `int` | `0` | Successfully completed steps |
| `failed_steps` | `int` | `0` | Failed steps |
| `skipped_steps` | `int` | `0` | Skipped steps |
| `step_results` | `list[StepResult]` | `[]` | Per-step results |
| `duration_seconds` | `float` | `0.0` | Total execution time |
| `parameters_used` | `dict` | `{}` | Resolved parameters |

### Classes

#### `_MCPElement`

Lightweight wrapper that mimics the Playwright `Locator` interface.
When a `ref` is available (from an accessibility-tree snapshot), operations
route through the MCP driver.  When only a CSS `selector` is available,
operations fall back to JavaScript via `driver.evaluate()`.

```python
class _MCPElement:
    def __init__(
        self,
        driver: Any,
        *,
        selector: str = "",
        ref: str = "",
        description: str = "",
    ) -> None: ...
```

**Locator-Compatible Methods**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `click` | `(force: bool = False)` | `None` | Click the element |
| `fill` | `(value: str)` | `None` | Fill a text field |
| `select_option` | `(*, label: str = "", value: str = "")` | `None` | Select a dropdown option by label or value |
| `set_input_files` | `(paths: Any)` | `None` | Upload files |
| `is_visible` | `()` | `bool` | Check element visibility |
| `text_content` | `()` | `Optional[str]` | Get text content |
| `wait_for` | `(**kwargs)` | `None` | No-op (MCP actions auto-wait) |
| `evaluate` | `(expression: str)` | `str` | Evaluate JS expression against the element |
| `count` | `()` | `int` | Always returns `1` |

**Properties**

| Property | Type | Description |
|----------|------|-------------|
| `first` | `_MCPElement` | Returns `self` |

---

#### `WorkflowEngine`

```python
class WorkflowEngine:
    def __init__(
        self,
        browser_driver,
        element_locator,
        config=None,
        mcp_element_resolver=None,
    ) -> None: ...
```

**Public Methods**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `load_workflow` | `(filepath: str)` | `dict` | Load and validate a YAML workflow definition |
| `execute_workflow` | `(workflow: dict, params: dict = {})` | `WorkflowResult` | Execute a complete workflow with parameter substitution |
| `execute_step` | `(step: dict, params: dict)` | `StepResult` | Execute a single step with retry logic |
| `list_workflows` | `(directory: str)` | `list[dict]` | List YAML workflow files with metadata (name, description, parameter count) |

**Step Handlers** (internal)

| Handler | Action Type | Description |
|---------|-------------|-------------|
| `_handle_navigate` | `navigate` | Navigate to a URL (with optional `alt_url` fallback) |
| `_handle_click` | `click` | Click an element; detects file inputs for special handling |
| `_handle_input` | `input` | Type text into a field; handles file uploads via `set_input_files` or MCP `file_upload` |
| `_handle_select` | `select` | Select a dropdown option by visible text |
| `_handle_wait` | `wait` | Wait for a duration or element visibility |
| `_handle_screenshot` | `screenshot` | Capture a screenshot |
| `_handle_assert` | `assert` | Assert element existence, visibility, or text content (contains/equals) |
| `_handle_conditional` | `conditional` | Evaluate a condition expression and execute `then`/`else` sub-steps |
| `_handle_script` | `script` | Execute arbitrary JavaScript |

**Internal Methods**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `_resolve_params` | `(text: str, params: dict)` | `str` | Substitute `{param}` placeholders in text |
| `_find_element` | `(step: dict, params: dict)` | `Locator \| _MCPElement` | 7-strategy element cascade: ID → CSS selector → XPath → parent ID + text → tag + text → broad text search → intent/LLM (strategy 7, via MCP accessibility snapshot when `mcp_element_resolver` is set and step has `intent` field) |

Strategies 1-6 are wrapped in a **polling loop** that retries until the
step's `timeout` expires, handling slow-loading iDRAC SPA pages where
elements appear after an initial render delay.  Strategy 7 (intent/LLM)
runs outside the polling loop as a single-shot fallback.

| `_validate_workflow` | `(workflow: dict, filepath: str)` | `None` | Structural validation of a workflow definition |
| `_prepare_params` | `(workflow: dict, params: dict)` | `dict` | Resolve default values and coerce parameter types |

---

## `idrac_automation.page_models`

Page Object Model implementations for iDRAC UI pages.  Each class
encapsulates selectors, navigation, and domain-specific interactions for
a specific page in the iDRAC web console.

### Classes

#### `BasePage`

Base class for all iDRAC page objects.

```python
class BasePage:
    url_path: str = "/"

    def __init__(
        self,
        browser_driver,
        config: Optional[AppConfig] = None,
    ) -> None: ...
```

Accepts either a raw Playwright `Page` or a `BrowserDriver` wrapper.

**Constants**

| Constant | Description |
|----------|-------------|
| `_LOADING_SELECTORS` | Tuple of CSS selectors for iDRAC loading indicators (`.loading`, `#loading_overlay`, `.spinner`, `#main_loading`, `.progress-bar-striped`) |
| `_SESSION_TIMEOUT_SELECTORS` | Tuple of CSS selectors for session timeout dialogs |
| `_MAIN_FRAME_IDS` | Tuple of common iDRAC iframe identifiers (`cim_main`, `mainFrame`, `frame_main`) |

**Navigation**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `navigate` | `()` | `None` | Navigate to `base_url + url_path`, handle certificate warnings, wait for load |
| `is_current_page` | `()` | `bool` | Check if the browser is on this page (substring URL match) |

**Wait / Readiness**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `wait_for_load` | `(timeout: Optional[int] = None)` | `None` | Wait for `domcontentloaded`, loading spinners to disappear, and resolve main iframe |
| `wait_for_element` | `(selector: str, timeout: Optional[int] = None, state: str = "visible")` | `Locator` | Wait for an element to reach the desired state |

**Frame Handling**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `switch_to_main_frame` | `()` | `None` | Resolve and cache the main iDRAC content iframe |
| `switch_to_default` | `()` | `None` | Reset to top-level page context |

**Element Finding**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `find_element` | `(selector: str, timeout: Optional[int] = None)` | `Locator` | Find an element in the current frame context |
| `find_elements` | `(selector: str)` | `list[Locator]` | Find all matching elements |

**Utility**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `handle_certificate_warning` | `()` | `None` | Dismiss browser certificate warnings |
| `handle_session_timeout` | `()` | `bool` | Detect and dismiss session timeout dialogs |
| `take_screenshot` | `(name: str)` | `str` | Capture a screenshot with a descriptive filename |

---

#### `LoginPage(BasePage)`

iDRAC login page.  Supports three UI variants: **iDRAC 9** (default),
**iDRAC 8**, and **Clarity**.

| Attribute | Value |
|-----------|-------|
| `url_path` | `/login.html` |

**Selectors** (iDRAC 9 — primary)

| Selector | Target |
|----------|--------|
| `#user` | Username input field |
| `#password` | Password input field |
| `#btnLogin` | Login submit button |

Also recognises iDRAC 8 (`input[name='user']`, `.login-btn`) and
Clarity (`input[name='username']`, `button.btn-login`) layouts.

**Methods**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `login` | `(username: str, password: str)` | `None` | Fill credentials and click login; auto-detects UI variant; waits for dashboard |
| `logout` | `()` | `None` | Click logout button or navigate to `/data/logout` as fallback |

---

#### `DashboardPage(BasePage)`

iDRAC dashboard / system overview page.  Supports iDRAC 8/9/10 layouts.

**Methods**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `get_system_health` | `()` | `dict` | Per-component health status (CPU, memory, fans, temperature, voltages, PSUs, batteries) |
| `get_system_info` | `()` | `dict` | System model, service tag, BIOS version, iDRAC firmware, hostname, OS |
| `get_alerts_summary` | `()` | `dict` | Alert counts by severity (critical, warning, info) |
| `get_power_state` | `()` | `str` | Current server power state: `"On"`, `"Off"`, `"Standby"`, or `"Unknown"` |
| `get_temperatures` | `()` | `list[dict]` | Temperature sensor readings from the dashboard table |
| `get_fan_speeds` | `()` | `list[dict]` | Fan speed readings from the dashboard table |
| `get_power_consumption` | `()` | `dict` | Current, peak, and average power consumption in watts |
| `navigate_to` | `(section: str)` | `None` | Navigate to a sub-section: `"storage"`, `"network"`, `"firmware"`, `"power"`, `"alerts"`, `"idrac"`, `"system"` |

---

#### `FirmwarePage(BasePage)`

iDRAC firmware inventory and update page.

**Methods**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `get_installed_firmware` | `()` | `list[dict]` | Parse the firmware inventory table (name, version, updateable, health) |
| `upload_firmware` | `(file_path: str)` | `None` | Click upload button, send file to `<input type="file">`, wait for completion |
| `start_update` | `()` | `None` | Initiate the firmware update process with confirmation dialog handling |
| `get_update_status` | `()` | `dict` | Returns progress percentage, message, and component being updated |

---

#### `StoragePage(BasePage)`

iDRAC storage management page.

**Methods**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `get_physical_disks` | `()` | `list[dict]` | Read physical disk inventory (name, capacity, type, status, slot, serial) |
| `get_virtual_disks` | `()` | `list[dict]` | Read virtual disk configuration (name, RAID level, size, status, policy) |
| `get_controllers` | `()` | `list[dict]` | Read storage controllers (name, firmware, status, battery status) |
| `create_virtual_disk` | `(config: dict)` | `None` | Multi-step wizard: open → name/RAID level → select disks → finish |
| `delete_virtual_disk` | `(vd_name: str)` | `None` | Select a virtual disk row, click delete, confirm |

---

#### `PowerPage(BasePage)`

iDRAC power management page.

**Methods**

| Method | Signature | Returns | Description |
|--------|-----------|---------|-------------|
| `get_power_state` | `()` | `str` | Read the current power state: `"On"`, `"Off"`, `"Standby"`, or `"Unknown"` |
| `power_on` | `()` | `None` | Power on the server with confirmation |
| `power_off` | `(graceful: bool = True)` | `None` | Graceful shutdown (default) or forced power off |
| `power_cycle` | `()` | `None` | Power cycle / reboot the server |
| `get_power_budget` | `()` | `dict` | Read power budget info (current, max, min, cap enabled) |
| `get_power_history` | `()` | `list[dict]` | Read timestamped power consumption history entries |
| `set_power_cap` | `(watts: int)` | `None` | Enable power capping and set the wattage limit |

All power actions include post-action state verification.

---

## `idrac_automation.utils.logger`

Logging utilities.  Uses **Rich** (`RichHandler`) for colorised console
output with formatted tracebacks.  An optional file handler uses
ISO-8601 timestamps.

### Functions

#### `get_logger(name: str) -> logging.Logger`

Returns a configured `Logger` instance under the `idrac_automation`
namespace.  Applies the logging settings from `AppConfig` (level,
optional file handler).  Initialisation is performed once on first call.

---

## `idrac_automation.utils.helpers`

General-purpose helper utilities.

### Functions

#### `timestamp_str() -> str`

Returns the current UTC time as an ISO-8601 formatted string.

#### `sanitize_filename(name: str) -> str`

Makes a string safe for use as a filename by replacing or removing
illegal characters.

#### `ensure_dir(path: str | Path) -> None`

Creates the directory (and any parent directories) if it does not
already exist.  No-op when the directory is already present.

#### `take_screenshot(driver, path: str | Path) -> Path`

Captures a full-page screenshot from the given Playwright `Page` or
`BrowserDriver` instance and saves it to `path`.

#### `get_element_descriptor(element: Locator) -> dict`

Extracts a descriptor dictionary from a Playwright `Locator`:
`tag`, `id`, `class`, `text`, `xpath`.

#### `retry(fn=None, *, retries: int = 3, delay: float = 1.0)`

Retry decorator.  Supports both `@retry` and `@retry(retries=5)`
invocation styles.  Retries the decorated function up to `retries`
times with `delay` seconds between attempts.
