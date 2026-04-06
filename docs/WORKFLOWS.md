# Workflow YAML Format Specification

> Comprehensive reference for authoring, validating, and executing iDRAC browser-automation workflows.

---

## Table of Contents

- [Overview](#overview)
- [Top-Level Fields](#top-level-fields)
- [Parameter Declarations](#parameter-declarations)
  - [Type Coercion](#type-coercion)
- [Step Schema](#step-schema)
- [Supported Actions](#supported-actions)
  - [navigate](#navigate)
  - [click](#click)
  - [input](#input)
  - [select](#select)
  - [wait](#wait)
  - [screenshot](#screenshot)
  - [assert](#assert)
  - [script](#script)
  - [conditional](#conditional)
- [Parameter Substitution](#parameter-substitution)
- [Intent-Based Steps (MCP Backend)](#intent-based-steps-mcp-backend)
  - [Resolution Priority](#resolution-priority)
  - [_MCPElement Adapter](#_mcpelement-adapter)
- [Error Handling](#error-handling)
  - [Failure Policies](#failure-policies)
  - [Retry Configuration](#retry-configuration)
- [Workflow Validation](#workflow-validation)
- [Result Dataclasses](#result-dataclasses)
- [Built-in Workflows](#built-in-workflows)
- [Workflow Name Resolution](#workflow-name-resolution)
- [Complete Example](#complete-example)

---

## Overview

Workflows are declarative YAML files that describe an ordered sequence of browser
actions to perform against a Dell iDRAC web interface. The workflow engine loads,
validates, parameterises, and executes each step, collecting structured results
along the way.

---

## Top-Level Fields

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `name` | string | **yes** | Human-readable workflow name. |
| `description` | string | no | Brief description of the workflow's purpose. |
| `version` | string | no | Semantic version string (e.g. `"1.0"`). |
| `author` | string | no | Workflow author or maintainer. |
| `idrac_versions` | list[string] | no | Supported iDRAC generations (e.g. `["9"]`). |
| `parameters` | dict | no | Named parameter declarations (see below). |
| `steps` | list[dict] | **yes** | Ordered list of workflow steps. |

Minimal valid workflow:

```yaml
name: "Minimal Example"
steps:
  - action: navigate
    value: "https://192.168.1.100"
```

---

## Parameter Declarations

Parameters let workflows accept runtime inputs. Declare them under the
top-level `parameters` key:

```yaml
parameters:
  idrac_host:
    type: string
    required: true
    description: "iDRAC hostname or IP address"

  username:
    type: string
    required: true
    default: "root"
    description: "iDRAC login username"

  password:
    type: string
    required: true
    description: "iDRAC login password"

  firmware_file:
    type: file
    required: false
    description: "Path to the firmware update package"

  dry_run:
    type: bool
    required: false
    default: "false"
    description: "Preview actions without applying changes"
```

Each parameter accepts the following properties:

| Property | Type | Required | Description |
|----------|------|----------|-------------|
| `type` | string | no | One of `string`, `int`, `bool`, `file`. Defaults to `string`. |
| `required` | bool | no | Whether the parameter must be provided at runtime. |
| `default` | string | no | Default value when the parameter is omitted. |
| `description` | string | no | Human-readable help text. |

### Type Coercion

All parameter values are coerced at runtime by `_coerce_param()`:

| Type | Coercion Rule |
|------|---------------|
| `string` | `str(value)` — accepts any value. |
| `int` | `int(value)` — raises `ValueError` on non-numeric input. |
| `bool` | `True` if value is in `("true", "1", "yes")` (case-insensitive); `False` otherwise. |
| `file` | `str(value)` — raises `FileNotFoundError` if the path does not exist on disk. |

---

## Step Schema

Each entry in the `steps` list is a dictionary with the following fields:

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `name` | string | no | Human-readable step label (used in logs and results). |
| `action` | string | **yes** | Action type — must be a member of `_VALID_ACTIONS`. |
| `selector` | string | conditional | CSS or XPath selector for the target element. |
| `id` | string | no | Element ID for strategy 1 (e.g. `btnLogin`). |
| `xpath` | string | no | XPath expression for strategy 3. |
| `text` | string | no | Visible text for strategies 4-6 (tag+text, broad text). |
| `tag` | string | no | HTML tag name for strategies 4-5 (e.g. `button`, `a`). |
| `intent` | string | conditional | Natural-language element description (MCP backend only). |
| `value` | string | conditional | Action payload — URL, text, JS code, filename, or seconds. |
| `url` | string | no | Alternative to `value` for `navigate` actions. |
| `alt_url` | string | no | Fallback URL if the primary URL fails. |
| `timeout` | int | no | Step-specific timeout override in **seconds**. |
| `on_failure` | string | no | Error policy: `abort` (default), `skip`, or `retry`. |
| `retry_count` | int | no | Maximum retry attempts (default `1`; auto-bumped to `>=2` when `on_failure: retry`). |
| `retry_delay` | float | no | Seconds to wait between retries (default `1`). |
| `retry_refresh` | bool | no | Reload the page before each retry attempt (default `false`). |
| `condition` | string | no | Condition expression — step is **skipped** when it evaluates to false. |

---

## Supported Actions

The `_VALID_ACTIONS` frozenset defines the complete list of recognised action
types. Each action is dispatched to a dedicated handler method.

### navigate

Go to a URL.

```yaml
- name: "Open iDRAC login page"
  action: navigate
  value: "https://{idrac_host}"
  alt_url: "https://{idrac_host}/restgui/start.html"
```

| Required Fields | Handler |
|-----------------|---------|
| `value` **or** `url` | `_handle_navigate()` |

- `alt_url` is attempted if the primary URL fails.

### click

Click a page element.

```yaml
- name: "Click the login button"
  action: click
  selector: "#btnLogin"
```

| Required Fields | Handler |
|-----------------|---------|
| `selector` and/or `intent` | `_handle_click()` |

### input

Type text into a form field. The field is cleared before typing.

```yaml
- name: "Enter username"
  action: input
  selector: "#user_id"
  value: "{username}"
```

| Required Fields | Handler |
|-----------------|---------|
| `selector`/`intent` + `value` | `_handle_input()` |

### select

Choose an option from a dropdown / `<select>` element.

```yaml
- name: "Choose time zone"
  action: select
  selector: "#timezone-dropdown"
  value: "America/Chicago"
```

| Required Fields | Handler |
|-----------------|---------|
| `selector`/`intent` + `value` | `_handle_select()` |

### wait

Wait for an element to appear or for a fixed number of seconds.

```yaml
# Wait for an element
- name: "Wait for dashboard"
  action: wait
  selector: ".dashboard-container"
  timeout: 30

# Wait for a fixed duration
- name: "Pause for firmware flash"
  action: wait
  value: "10"
```

| Required Fields | Handler |
|-----------------|---------|
| `selector`/`intent` **or** `value` (seconds) | `_handle_wait()` |

### screenshot

Capture a screenshot and save it to disk.

```yaml
- name: "Capture health status"
  action: screenshot
  value: "health_dashboard.png"
```

| Required Fields | Handler |
|-----------------|---------|
| `value` (filename) | `_handle_screenshot()` |

### assert

Assert that an element exists or contains specific text.

```yaml
# Assert element exists
- name: "Verify dashboard loaded"
  action: assert
  selector: ".system-health-ok"

# Assert element contains text
- name: "Verify firmware version"
  action: assert
  selector: "#firmware-version"
  value: "7.00.00.00"
```

| Required Fields | Handler |
|-----------------|---------|
| `selector`/`intent` + optional `value` | `_handle_assert()` |

- Without `value`: asserts the element exists and is visible.
- With `value`: asserts the element's text content contains `value`.

### script

Execute arbitrary JavaScript in the page context.

```yaml
- name: "Accept security warning"
  action: script
  value: "document.querySelector('#warning-accept')?.click()"
```

| Required Fields | Handler |
|-----------------|---------|
| `value` (JavaScript code) | `_handle_script()` |

### conditional

Conditionally execute sub-steps based on an expression.

```yaml
- name: "Upload firmware if file provided"
  action: conditional
  condition: "'{firmware_file}' != ''"
  steps:
    - action: click
      selector: "#upload-btn"
    - action: input
      selector: "#file-input"
      value: "{firmware_file}"
```

The `condition` expression is evaluated; sub-steps run only when it is truthy.

---

## Parameter Substitution

Placeholders of the form `{param_name}` appearing in `value`, `selector`,
`url`, and `alt_url` fields are replaced with their resolved parameter values
at runtime by `_resolve_params()`.

```yaml
parameters:
  idrac_host:
    type: string
    required: true

steps:
  - name: "Navigate to iDRAC"
    action: navigate
    value: "https://{idrac_host}"

  - name: "Enter credentials"
    action: input
    selector: "#user_id"
    value: "{username}"
```

Substitution occurs **before** the step is executed, so resolved values
participate in selector matching and URL construction.

---

## Intent-Based Steps (MCP Backend)

When the tool is launched with `--backend playwright-mcp` (via `run`) or when
the `execute` command is used, steps may include multiple locator fields for
the 7-strategy element finding cascade:

```yaml
- name: "Click login"
  action: click
  selector: "#btnLogin"          # Strategy 2: CSS selector
  id: "btnLogin"                 # Strategy 1: element ID
  xpath: "//button[@type='submit']"  # Strategy 3: XPath
  text: "Log In"                 # Strategies 4-6: text-based matching
  tag: "button"                  # Strategies 4-5: tag + text
  intent: "the login button"     # Strategy 7: LLM fallback (MCP only)
```

### Resolution Priority

The workflow engine tries these strategies in order, stopping at the first
match.  Strategies 1-6 are wrapped in a **polling loop** that retries until
the step's `timeout` expires (handling slow-loading iDRAC SPA pages).

| # | Strategy | Fields Used | Description |
|---|----------|------------|-------------|
| 1 | **ID** | `id` or extracted from `selector` | `#elementId` — skips dynamic IDs |
| 2 | **CSS Selector** | `selector` | Verbatim CSS selector |
| 3 | **XPath** | `xpath` or XPath-like `selector` | XPath expression |
| 4 | **Parent ID + Text** | `selector`/`xpath` (for parent ID) + `text` + `tag` | Stable parent `#id` + descendant text match |
| 5 | **Tag + Text** | `tag` + `text` | `<tag>` with exact visible text |
| 6 | **Broad Text Search** | `text` (>= 3 chars) | DOM-wide `normalize-space(text())` match |
| 7 | **Intent (LLM)** | `intent` | Accessibility snapshot + LLM (only with `--backend playwright-mcp`) |

The `execute` command forces strategies 1-6 only — strategy 7 is never
available, even if `intent` fields are present in the YAML.

### Deterministic Workflow Design

The recording pipeline (`record --mcp`) now captures 12 DOM metadata fields
per element (selector, id, xpath, tag, classes, text, aria-label, name,
placeholder, role, type, data-testid).  The workflow generator uses these to
produce YAML steps with robust deterministic locators:

- **Attribute-based selectors**: `[data-testid=...]` > `[name=...]` >
  `[aria-label=...]` > `[placeholder=...]` replace fragile positional selectors.
- **XPath as separate field**: Enables strategy 3 directly.
- **Post-LLM sanitisation**: Strips ephemeral `[ref=eXX]` selectors and
  validates that every actionable step has at least one deterministic locator.

This means workflows generated by the AI recording pipeline can be executed
deterministically via `execute` without any LLM dependency.

### _MCPElement Adapter

Elements resolved through intent are wrapped in a `_MCPElement` object that
mimics the Playwright `Locator` interface:

| Method | Behaviour |
|--------|-----------|
| `click(force=False)` | MCP click by `ref`; falls back to JS click via selector. |
| `fill(value)` | MCP type by `ref`; falls back to JS. |
| `select_option(label="", value="")` | MCP select by `ref`; falls back to JS. |
| `set_input_files(paths)` | Delegates to `driver.file_upload()`. |
| `is_visible()` | Returns visibility state. |
| `text_content()` | Returns the element's text. |
| `wait_for()` | Waits for the element to be attached. |
| `evaluate()` | Executes JS in the element's context. |
| `count()` | Returns the number of matching elements. |

---

## Error Handling

### Failure Policies

Each step's `on_failure` field controls what happens when the step fails:

| Policy | Behaviour |
|--------|-----------|
| `abort` | **(default)** Stop the entire workflow immediately. The workflow result status is `"failed"`. |
| `skip` | Log a warning and continue to the next step. The step result status is `"skipped"`. |
| `retry` | Re-attempt the step up to `retry_count` times before falling back to `abort`. |

### Retry Configuration

```yaml
- name: "Click flaky element"
  action: click
  selector: "#sometimes-missing"
  on_failure: retry
  retry_count: 3
  retry_delay: 2.0
  retry_refresh: true
```

| Field | Default | Description |
|-------|---------|-------------|
| `retry_count` | `1` (auto `>=2` when `on_failure: retry`) | Maximum number of attempts. |
| `retry_delay` | `1` | Seconds between retry attempts. |
| `retry_refresh` | `false` | Reload the page before each retry. |

---

## Workflow Validation

The `_validate_workflow()` method performs the following checks before
execution begins:

| # | Rule | Error |
|---|------|-------|
| 1 | Workflow must be a `dict`. | Raises validation error. |
| 2 | Must contain a `name` field. | Raises validation error. |
| 3 | Must contain a non-empty `steps` list. | Raises validation error. |
| 4 | Every step must have an `action` that belongs to `_VALID_ACTIONS`. | Raises validation error. |
| 5 | `on_failure`, if present, must be one of: `skip`, `abort`, `retry`. | Raises validation error. |
| 6 | Parameter `type`, if present, must be one of: `string`, `int`, `bool`, `file`. | Raises validation error. |

---

## Result Dataclasses

Workflow execution produces structured results via two dataclasses.

### StepResult

```python
@dataclass
class StepResult:
    step_name: str           # Human-readable step label
    action: str              # Action type that was executed
    status: str              # "success", "failed", or "skipped"
    error_message: str = ""
    duration_seconds: float = 0.0
    screenshot_path: str = ""
```

### WorkflowResult

```python
@dataclass
class WorkflowResult:
    workflow_name: str         # From the top-level `name` field
    status: str                # "completed", "failed", or "partial"
    total_steps: int
    completed_steps: int
    failed_steps: int
    skipped_steps: int
    step_results: list = field(default_factory=list)   # list[StepResult]
    duration_seconds: float = 0.0
    parameters_used: dict = field(default_factory=dict)
```

Status semantics:

| Status | Meaning |
|--------|---------|
| `"completed"` | All steps finished successfully (or were intentionally skipped). |
| `"failed"` | One or more steps failed and triggered `abort`. |
| `"partial"` | Some steps succeeded, some failed or were skipped, but execution was not aborted. |

---

## Built-in Workflows

The following workflows ship in `idrac_automation/workflows/builtin/`:

| Workflow | File | Steps | Parameters | Description |
|----------|------|-------|------------|-------------|
| `check_health` | `check_health.yaml` | ~8 | `idrac_host`, `username`, `password` | Login, inspect dashboard health, check alerts, storage, and firmware status. |
| `firmware_update` | `firmware_update.yaml` | ~12 | `idrac_host`, `username`, `password`, `firmware_file` | Upload and install a firmware update package. |
| `power_cycle` | `power_cycle.yaml` | ~10 | `idrac_host`, `username`, `password` | Perform a graceful power cycle with post-cycle state verification. |
| `idrac_plugin_installation` | `idrac_plugin_installation.yaml` | ~24 | `idrac_host`, `username`, `password`, `plugin_file_path`, `plugin_name` | Full plugin installation flow with built-in retry logic. |

---

## Workflow Name Resolution

The `_resolve_workflow_path()` function in `cli.py` searches for a workflow
file using the following strategy (first match wins):

1. **Exact file path** — if the provided string is an existing file on disk.
2. **Built-in workflows directory** — searches `idrac_automation/workflows/builtin/`.
3. **Recordings directory** — searches for recorded workflow files.
4. **Normalised matching** — converts hyphens to underscores (and vice versa),
   and performs case-insensitive comparison.

This means all of the following resolve to the same workflow:

```bash
idrac-auto run check_health
idrac-auto run check-health
idrac-auto run CHECK_HEALTH
idrac-auto run ./check_health.yaml
```

---

## Complete Example

```yaml
name: "Health Check"
description: "Login to iDRAC and verify system health indicators"
version: "1.0"
author: "Dell Automation Team"
idrac_versions: ["9"]

parameters:
  idrac_host:
    type: string
    required: true
    description: "iDRAC hostname or IP address"
  username:
    type: string
    required: true
    default: "root"
    description: "iDRAC login username"
  password:
    type: string
    required: true
    description: "iDRAC login password"

steps:
  - name: "Navigate to iDRAC"
    action: navigate
    value: "https://{idrac_host}"
    alt_url: "https://{idrac_host}/restgui/start.html"
    timeout: 30
    on_failure: abort

  - name: "Wait for login form"
    action: wait
    selector: "#user_id"
    timeout: 15

  - name: "Enter username"
    action: input
    selector: "#user_id"
    value: "{username}"

  - name: "Enter password"
    action: input
    selector: "#password"
    value: "{password}"

  - name: "Click login"
    action: click
    selector: "#btnLogin"
    intent: "the login button"
    on_failure: retry
    retry_count: 3
    retry_delay: 2.0

  - name: "Wait for dashboard"
    action: wait
    selector: ".dashboard-container"
    timeout: 30

  - name: "Verify health status"
    action: assert
    selector: ".system-health-ok"
    on_failure: skip

  - name: "Capture dashboard screenshot"
    action: screenshot
    value: "health_dashboard.png"
```
