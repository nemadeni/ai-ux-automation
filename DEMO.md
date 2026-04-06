# Demo: AI-Driven iDRAC Plugin Version Check

This walkthrough demonstrates three commands that form a complete AI automation pipeline:

1. **`record --mcp`** -- An LLM agent autonomously navigates iDRAC to achieve a goal, capturing real DOM selectors from each element, and producing a replayable YAML workflow with actual CSS/ID/XPath locators
2. **`run --backend playwright-mcp`** -- Execute that YAML workflow deterministically with a 7-strategy element finding cascade
3. **`execute`** -- Execute the same workflow using only deterministic strategies 1-6, with no AI/LLM dependency

The first two commands use the Playwright MCP backend, which communicates with Chrome through accessibility-tree snapshots. The `record` phase captures real DOM metadata (CSS selectors, element IDs, XPaths) from each element before acting, so generated workflows resolve most elements via fast DOM strategies instead of relying solely on LLM intent resolution. The `execute` command uses direct Playwright (no MCP) for fully deterministic replay.

---

## Command 1: AI-Driven Recording

```bash
idrac-auto record -n "ai-plugin-install" \
    -h 10.236.74.176 -u root -p calvin \
    --mcp --goal "Check Idrac fdo installed plugin version. Navigation hint : Idrac settings --> Settings --> Plugins --> Capture Plugin version from table"

idrac-auto run recordings/ai-plugin-install.yaml   -h 10.236.74.176 -u root -p calvin   -b playwright-mcp   -P plugin_name=FDO   -P plugin_version="110.1.0-X02" --no-headless

idrac-auto record -n "check-idrac-firmware" \
    -h 10.236.74.176 -u root -p calvin \
    --mcp --goal "Check Idrac Firmware"

idrac-auto run recordings/check-idrac-firmware.yaml   -h 10.236.74.176 -u root -p calvin  -P firmware_version="1.30.30.50" --no-headless

idrac-auto record -n "check-health" \
    -h 10.236.74.176 -u root -p calvin \
    --mcp --goal "Check Health"

idrac-auto run recordings/check-health.yaml \
    -h 10.236.74.176 -u root -p calvin \
    -b playwright-mcp --no-headless

```

### What Happens

```
 CLI                  BrowserAgent             MCPBrowserDriver          Playwright MCP Server       Chrome
  |                       |                         |                          |                       |
  |  create driver        |                         |                          |                       |
  |---------------------->|                         |                          |                       |
  |                       |   MCPBrowserDriver()    |                          |                       |
  |                       |------------------------>|                          |                       |
  |                       |                         |  npx @playwright/mcp     |                       |
  |                       |                         |  --ignore-https-errors   |                       |
  |                       |                         |  --no-sandbox            |                       |
  |                       |                         |  --browser chrome        |                       |
  |                       |                         |------------------------->|                       |
  |                       |                         |                          |   launch browser      |
  |                       |                         |                          |--------------------->|
  |                       |                         |  stdio JSON-RPC session  |                       |
  |                       |                         |<------------------------>|                       |
  |                       |                         |                          |                       |
  |  agent.run(goal)      |                         |                          |                       |
  |---------------------->|                         |                          |                       |
  |                       |  navigate(start_url)    |                          |                       |
  |                       |------------------------>|  browser_navigate        |                       |
  |                       |                         |------------------------->|  goto(url)            |
  |                       |                         |                          |--------------------->|
  |                       |                         |                          |                       |
  |                       |  snapshot()             |                          |                       |
  |                       |------------------------>|  browser_snapshot        |                       |
  |                       |                         |------------------------->|  a11y tree            |
  |                       |                         |                          |--------------------->|
  |                       |                         |  accessibility tree text |                       |
  |                       |<------------------------|<-------------------------|<---------------------|
  |                       |                         |                          |                       |
  |                       |=== AGENT LOOP =========>|                          |                       |
  |                       |                         |                          |                       |
  |                       |  LLM: "what next?"      |                          |                       |
  |                       |---------.               |                          |                       |
  |                       |         | OpenAI API    |                          |                       |
  |                       |<--------'               |                          |                       |
  |                       |  action: click e48      |                          |                       |
  |                       |------------------------>|  browser_evaluate(JS,    |                       |
  |                       |                         |   ref=e48) -> DOM meta   |                       |
  |                       |                         |------------------------->|  extract selector,    |
  |                       |                         |                          |  ID, xpath, tag       |
  |                       |                         |  {selector, id, xpath..} |--------------------->|
  |                       |<------------------------|<-------------------------|                       |
  |                       |                         |                          |                       |
  |                       |------------------------>|  browser_click(ref=e48)  |                       |
  |                       |                         |------------------------->|  click element        |
  |                       |                         |                          |--------------------->|
  |                       |  snapshot()             |                          |                       |
  |                       |------------------------>|  browser_snapshot        |  a11y tree            |
  |                       |                         |------------------------->|--------------------->|
  |                       |                         |                          |                       |
  |                       |  ... repeat until done  |                          |                       |
  |                       |=========================|                          |                       |
  |                       |                         |                          |                       |
  |  session result       |                         |                          |                       |
  |<----------------------|                         |                          |                       |
  |                       |                         |                          |                       |
  |  save _agent.json     |                         |                          |                       |
  |  save .json recording |                         |                          |                       |
  |  generate .yaml       |                         |                          |                       |
  |                       |                         |                          |                       |
```

### The Agent Loop (Observe-Think-Act)

Each iteration of the agent loop follows a three-phase cycle:

```
                    +------------------------------------------+
                    |           AGENT LOOP (per step)           |
                    +------------------------------------------+
                                      |
                          +-----------v-----------+
                          |      1. OBSERVE       |
                          |                       |
                          |  browser_snapshot()   |
                          |  -> accessibility     |
                          |     tree with         |
                          |     [ref=eXX] ids     |
                          +-----------+-----------+
                                      |
                          +-----------v-----------+
                          |      2. THINK         |
                          |                       |
                          |  Build LLM messages:  |
                          |  - System prompt      |
                          |    (iDRAC domain      |
                          |     knowledge)        |
                          |  - Goal description   |
                          |  - Older steps        |
                          |    (compressed)       |
                          |  - Recent 8 steps     |
                          |    (full snapshots)   |
                          |  - Current snapshot   |
                          |                       |
                          |  LLM returns JSON:    |
                          |  {                    |
                          |   "action": "click",  |
                          |   "ref": "e48",       |
                          |   "reasoning": "..."  |
                          |  }                    |
                          +-----------+-----------+
                                      |
                          +-----------v-----------+
                          |       3. ACT          |
                          |                       |
                          |  Capture DOM metadata: |
                          |  browser_evaluate(JS, |
                          |    ref=eXX) extracts  |
                          |    real CSS selector,  |
                          |    ID, XPath, tag,     |
                          |    classes from DOM    |
                          |                       |
                          |  Execute via MCP:     |
                          |  browser_click(e48)   |
                          |  browser_type(e33,..) |
                          |  browser_navigate(..) |
                          |                       |
                          |  Wait 2s (click/wait) |
                          |  or 0.5s (other)      |
                          +-----------+-----------+
                                      |
                          +-----------v-----------+
                          |    LOOP CONTROL       |
                          |                       |
                          |  action == "done"?    |
                          |  -> stop, completed   |
                          |                       |
                          |  4 identical          |
                          |  snapshots in a row?  |
                          |  -> stop, stuck       |
                          |                       |
                          |  max_steps reached?   |
                          |  -> stop, exhausted   |
                          |                       |
                          |  otherwise -> next    |
                          |  iteration            |
                          +------------------------------------------+
```

### Sliding Window Context Management

The agent uses a sliding window to manage LLM context length. Only the most recent 8 steps include full accessibility snapshots; older steps are compressed to one-line summaries:

```
  Messages sent to LLM
  =====================

  [system]  iDRAC domain knowledge + JSON response schema
  [user]    Goal: "Check FDO plugin version..."

  --- older turns (compressed) ---
  [user]    "Step 1: type 'root' textbox Username [ref=e33] -- enter username"
  [user]    "Step 2: type 'calvin' textbox Password [ref=e39] -- enter password"

  --- recent 8 turns (full detail) ---
  [assistant] {"action":"click","ref":"e48","reasoning":"Click Log In..."}
  [user]      "OK. <full accessibility snapshot, up to 50000 chars>"
  [assistant] {"action":"click","ref":"e411","reasoning":"Navigate to iDRAC Settings..."}
  [user]      "OK. <full accessibility snapshot>"
  ...

  --- current turn ---
  [user]    "Current page snapshot:\n```\n<current a11y tree>\n```\n\nWhat should I do next?"
```

### Actual Agent Session (10 Steps, 60 seconds)

This is the real output from recording against iDRAC at `10.236.74.176`:

```
  Step  Action          Element                            Status  Reasoning
  ----  ------          -------                            ------  ---------
    1   type   [e33]    textbox "Username: *"               OK     Enter username 'root'
    2   type   [e39]    textbox "Password: *"               OK     Enter password 'calvin'
    3   click  [e48]    button "Log In"                     OK     Submit credentials
    4   type   [e33]    textbox "Username: *"               OK     Login failed, re-enter username
    5   type   [e39]    textbox "Password: *"               OK     Re-enter password
    6   click  [e48]    button "Log In"                     OK     Retry login
    7   click  [e411]   button "Toggle iDRAC Settings"      OK     Navigate to iDRAC Settings
    8   click  [e487]   link "Settings"                     OK     Open Settings submenu
    9   click  [e534]   button "Plugins"                    OK     Switch to Plugins tab
   10   done            --                                  OK     Goal achieved: FDO 110.1.0-X02

  Model:    nvidia/Llama-3_3-Nemotron-Super-49B-v1_5
  Duration: 60 seconds
  Result:   completed -- FDO plugin version 110.1.0-X02 confirmed
```

### Output Artifacts

The command produces three files:

```
recordings/
  ai-plugin-install_agent.json   # Full agent session (snapshots, reasoning per step)
  ai-plugin-install.json         # Converted recording (RecordedAction format)
  ai-plugin-install.yaml         # Generated YAML workflow (8 steps, parameterized)
```

**Generated YAML workflow** (`ai-plugin-install.yaml`):

```yaml
name: View iDRAC Plugins
description: >
  Logs into the iDRAC web interface and navigates to the 'Plugins' section
  under 'iDRAC Settings' to verify the version of the 'Dell Secure Onboarding
  Client' (FDO plugin).
tags: [plugin, fdo, view, version, idrac]

parameters:
  idrac_host:
    type: string
    required: true
    default: 10.236.74.176
  username:
    type: string
    required: true
    default: root
  password:
    type: string
    required: true
    default: calvin
  plugin_name:
    type: string
    required: true
    default: Dell Secure Onboarding Client
  plugin_version:
    type: string
    required: true
    default: 110.1.0-X02

steps:
  - name: Navigate to iDRAC login page
    action: navigate
    url: "https://{idrac_host}"
    intent: The iDRAC login page.

  - name: Enter username
    action: input
    selector: "#clr-form-control-1"   # real CSS from DOM capture
    id: clr-form-control-1
    tag: input
    intent: Username text input field
    value: "{username}"

  - name: Enter password
    action: input
    selector: "#clr-form-control-2"   # real CSS from DOM capture
    id: clr-form-control-2
    tag: input
    intent: Password text input field
    value: "{password}"

  - name: Click login button
    action: click
    selector: "button.btn-login"      # real CSS from DOM capture
    tag: button
    intent: The login submit button

  - name: Expand iDRAC Settings menu
    action: click
    selector: "#def-nav-group-idrac-settings > div:nth-of-type(1) > button:nth-of-type(1)"
    tag: button
    intent: The toggle button for the iDRAC Settings menu

  - name: Click Settings link
    action: click
    selector: "#def-nav-item-settings"   # real element ID
    id: def-nav-item-settings
    tag: a
    intent: The Settings link under iDRAC Settings

  - name: Navigate to Plugins tab
    action: click
    selector: "button.def-tab-dynamic:nth-of-type(7)"
    tag: button
    intent: The Plugins tab in the settings page

  - name: Verify plugin version
    action: assert
    selector: "tr:has-text('{plugin_name}')"
    tag: tr
    intent: The row containing the plugin name and version
    expected: "{plugin_version}"
```

Each step now contains **real CSS selectors and element IDs extracted from the live DOM** during the AI recording session, plus a natural language `intent` as fallback. This enables the 7-strategy cascade during `run` -- fast DOM strategies resolve most elements in milliseconds, while intent provides resilient fallback for dynamic elements.

---

## Command 2: Deterministic Workflow Execution

```bash
idrac-auto run recordings/ai-plugin-install.yaml \
    -h 10.236.74.176 -u root -p calvin \
    -b playwright-mcp --no-headless
```

### What Happens

```
 CLI               WorkflowEngine        MCPElementResolver      MCPBrowserDriver       Chrome
  |                      |                      |                      |                   |
  |  load YAML           |                      |                      |                   |
  |--------------------->|                      |                      |                   |
  |                      |  validate steps      |                      |                   |
  |                      |  resolve params       |                      |                   |
  |                      |  {idrac_host} ->      |                      |                   |
  |                      |   10.236.74.176       |                      |                   |
  |                      |                      |                      |                   |
  |  execute_workflow()  |                      |                      |                   |
  |--------------------->|                      |                      |                   |
  |                      |                      |                      |                   |
  |                      |== FOR EACH STEP ====>|                      |                   |
  |                      |                      |                      |                   |
  |                      | _find_element_for_step()                    |                   |
  |                      |---.                  |                      |                   |
  |                      |   | 7-strategy       |                      |                   |
  |                      |   | cascade          |                      |                   |
  |                      |<--'                  |                      |                   |
  |                      |                      |                      |                   |
  |                      |  [if strategies 1-6 fail and intent exists] |                   |
  |                      |--------------------->|                      |                   |
  |                      |                      |  snapshot()          |                   |
  |                      |                      |--------------------->|  a11y tree        |
  |                      |                      |                      |----------------->|
  |                      |                      |  LLM: find element   |                   |
  |                      |                      |  matching intent     |                   |
  |                      |                      |---------.            |                   |
  |                      |                      |         | OpenAI     |                   |
  |                      |                      |<--------'            |                   |
  |                      |                      |  ref=e48,            |                   |
  |                      |                      |  confidence=0.95     |                   |
  |                      |<---------------------|                      |                   |
  |                      |                      |                      |                   |
  |                      |  execute action (click, type, etc.)         |                   |
  |                      |-------------------------------------------->|  browser action   |
  |                      |                      |                      |----------------->|
  |                      |                      |                      |                   |
  |                      |== NEXT STEP ========>|                      |                   |
  |                      |                      |                      |                   |
  |  results summary     |                      |                      |                   |
  |<---------------------|                      |                      |                   |
```

### The 7-Strategy Element Finding Cascade

For each step that needs an element, the engine tries these strategies in order. It stops at the first one that finds a visible, interactable element:

```
  Step: "Click login button"
  Fields: selector="#btnLogin", id="btnLogin", tag="button", text="Log In", intent="The login submit button"

  +--------------------------------------------------------------------------+
  |                     _find_element_for_step()                             |
  +--------------------------------------------------------------------------+
                                  |
              +-------------------v-------------------+
              |  Strategy 1: ID                       |
              |  page.locator("#btnLogin")            |
              |  Skips dynamic IDs (ending in digits) |
              +-------------------+-------------------+
                                  |
                           found? ----YES----> return element
                                  |
                                  NO
                                  |
              +-------------------v-------------------+
              |  Strategy 2: CSS Selector             |
              |  page.locator("#btnLogin")            |
              |  Uses selector field verbatim         |
              +-------------------+-------------------+
                                  |
                           found? ----YES----> return element
                                  |
                                  NO
                                  |
              +-------------------v-------------------+
              |  Strategy 3: XPath                    |
              |  page.locator("xpath=...")            |
              |  Uses xpath field or xpath-like        |
              |  selector (starts with / or ()        |
              +-------------------+-------------------+
                                  |
                           found? ----YES----> return element
                                  |
                                  NO
                                  |
              +-------------------v-------------------+
              |  Strategy 4: Parent ID + Text         |
              |  Find stable parent by #id, then      |
              |  search descendants for tag +         |
              |  matching visible text                |
              +-------------------+-------------------+
                                  |
                           found? ----YES----> return element
                                  |
                                  NO
                                  |
              +-------------------v-------------------+
              |  Strategy 5: Tag + Text               |
              |  page.locator("button") then          |
              |  filter by visible text == "Log In"   |
              +-------------------+-------------------+
                                  |
                           found? ----YES----> return element
                                  |
                                  NO
                                  |
              +-------------------v-------------------+
              |  Strategy 6: Broad Text Search        |
              |  XPath: //*[normalize-space(text())=  |
              |         'Log In']                     |
              |  Falls back to contains() with        |
              |  shortest-match preference            |
              +-------------------+-------------------+
                                  |
                           found? ----YES----> return element
                                  |
                                  NO
                                  |
              +-------------------v-------------------+
              |  Strategy 7: Intent (LLM)             |
              |  MCPElementResolver takes a11y        |
              |  snapshot, sends to LLM with:         |
              |  "find element matching: The login    |
              |   submit button"                      |
              |  LLM returns: ref=e48, conf=0.95      |
              |  Threshold: confidence >= 0.3         |
              +-------------------+-------------------+
                                  |
                           found? ----YES----> return MCPElement(ref=e48)
                                  |
                                  NO
                                  |
              +-------------------v-------------------+
              |  ALL STRATEGIES EXHAUSTED             |
              |  -> ElementNotFoundError              |
              |  -> on_failure policy applies         |
              |     (retry / skip / abort)            |
              +---------------------------------------+
```

### Actual Workflow Run Output (8/8 steps, 40.9s)

This is the real output from running the generated workflow (with real DOM selectors) against iDRAC at `10.236.74.176`:

```
  Step  Name                        Action    Status     Duration  Strategy
  ----  ----                        ------    ------     --------  --------
    1   Navigate to iDRAC login     navigate  success      3.2s   --
    2   Enter username              input     success      5.0s   css (#clr-form-control-1)
    3   Enter password              input     success      1.0s   css (#clr-form-control-2)
    4   Click login button          click     success      1.0s   css (button.btn-login)
    5   Expand iDRAC Settings       click     success     11.8s   css (#def-nav-group-idrac-settings > ...)
    6   Click Settings link         click     success      1.1s   id (def-nav-item-settings)
    7   Navigate to Plugins tab     click     success     10.4s   intent (ref=e522, conf=1.00)
    8   Verify plugin version       assert    success      7.4s   intent (ref=e620, conf=1.00)

  Status: completed | Steps: 8/8 | Duration: 40.9s
  Result: FDO plugin (Dell Secure Onboarding Client) version 110.1.0-X02 confirmed
```

**6 out of 8 steps now resolve via fast DOM strategies (CSS/ID)** -- no LLM round-trip needed. Only the Plugins tab (dynamic class) and the assert step (text-based) fall through to strategy 7 (intent/LLM).

### Before vs. After DOM Capture

| Step | Before (all intent) | After (real selectors) | Improvement |
|------|---------------------|------------------------|-------------|
| Enter username | 8.4s (intent) | 5.0s (css) | 1.7x faster |
| Enter password | 8.0s (intent) | 1.0s (css) | 8x faster |
| Click login button | 14.0s (intent) | 1.0s (css) | 14x faster |
| Expand iDRAC Settings | 13.0s (intent) | 11.8s (css) | 1.1x faster |
| Click Settings link | 14.0s (intent) | 1.1s (id) | 13x faster |
| Navigate to Plugins tab | 14.0s (intent) | 10.4s (intent) | 1.3x faster |
| Verify plugin version | 12.0s (intent) | 7.4s (intent) | 1.6x faster |
| **Total** | **92.1s** | **40.9s** | **2.2x faster** |

The dramatic speedup comes from strategies 1-2 (ID, CSS) resolving elements in milliseconds without an LLM call, vs. strategy 7 requiring a ~2-5s LLM round-trip per element.

### Strategy Performance Profile

With real DOM selectors from DOM metadata capture, strategies 1-2 now resolve most elements instantly. Only elements with dynamic selectors (e.g., runtime-generated CSS classes) or text-based steps fall through to the intent strategy.

```
  Strategy         | Typical Time | When It Works
  -----------------+--------------+----------------------------------
  1. ID            |    <100ms    | Stable, non-dynamic element IDs (e.g., def-nav-item-settings)
  2. CSS Selector  |    <100ms    | Real selectors captured from DOM (e.g., #clr-form-control-1, button.btn-login)
  3. XPath         |    <100ms    | XPath expressions match DOM
  4. Parent + Text |    <200ms    | Stable parent ID + visible text
  5. Tag + Text    |    <200ms    | Tag name + exact text match
  6. Broad Text    |    <200ms    | Any element with matching text
  7. Intent (LLM)  |   2000-5000ms| Fallback for dynamic elements (reads page semantics)
```

**Before DOM capture**: All steps used strategy 7 (intent), requiring an LLM round-trip per element.
**After DOM capture**: 6/8 steps use strategies 1-2, with intent as resilient fallback for the remaining 2.

### Error Handling Per Step

Each workflow step supports independent failure policies:

```yaml
  - name: "Risky step"
    action: click
    selector: "#some-button"
    intent: "the submit button"
    on_failure: retry     # retry | skip | abort (default)
    retry_count: 3        # attempts before giving up
    retry_delay: 2        # seconds between retries
    retry_refresh: true   # reload page before retry
    timeout: 30           # seconds for element search
```

The retry loop:

```
  attempt 1 -> 7-strategy cascade -> fail
                  |
                  v
  [retry_refresh?] -> page.reload()
  sleep(retry_delay)
                  |
  attempt 2 -> 7-strategy cascade -> fail
                  |
                  v
  sleep(retry_delay)
                  |
  attempt 3 -> 7-strategy cascade -> success -> continue to next step
```

---

## End-to-End Pipeline

These two commands together form a self-building automation pipeline:

```
  PHASE 1: RECORD                              PHASE 2: RUN
  (AI explores, captures DOM)                   (deterministic replay)

  Natural language goal                         YAML workflow
        |                                       (real DOM selectors)
        v                                             |
  +----------------+                            +----------------+
  | BrowserAgent   |                            | WorkflowEngine |
  | (LLM decides   |   ai-plugin-install.yaml   | (7-strategy    |
  |  each action   |  ========================> |  element find, |
  |  by reading    |   auto-generated with      |  parameterized |
  |  a11y tree;    |   real CSS/ID/XPath from   |  execution)    |
  |  captures DOM  |   DOM metadata capture     |                |
  |  metadata)     |                            |  Strategies    |
  +-------+--------+                            |  1-2 resolve   |
          |                                     |  most elements |
          v                                     |  in <100ms     |
  +----------------+                            +-------+--------+
  | Playwright MCP |                            | Playwright MCP |
  | Server         |                            | Server         |
  +-------+--------+                            +-------+--------+
          |                                             |
          v                                             v
  +----------------+                            +----------------+
  |    Chrome      |                            |    Chrome      |
  |    Browser     |                            |    Browser     |
  +----------------+                            +----------------+
          |                                             |
          v                                             v
    iDRAC Web UI                                  iDRAC Web UI
    (10.236.74.176)                               (any host)

  Output:                                       Output:
  - _agent.json (full session)                  - Step-by-step results
  - .json (recording format)                    - Success/failure per step
  - .yaml (reusable workflow                    - Strategy used per element
    with real DOM selectors)                    - 2.2x faster with DOM selectors
```

The key insight: **record once with AI, replay anywhere deterministically**. The generated YAML workflow is parameterized (`{idrac_host}`, `{username}`, `{password}`) so it runs against any iDRAC host without modification.

---

## Command 3: Deterministic Execution (No AI)

The `execute` command runs the same YAML workflow using **only strategies 1-6** -- no LLM, no MCP server, no API key:

```bash
idrac-auto execute recordings/ai-plugin-install.yaml \
    -h 10.236.74.176 -u root -p calvin \
    -P plugin_name=FDO -P plugin_version="110.1.0-X02"
```

### How It Differs from `run`

| Aspect | `run --backend playwright-mcp` | `execute` |
|--------|-------------------------------|-----------|
| Backend | Playwright MCP (JSON-RPC) | Direct Playwright (IPC) |
| Strategies | 1-7 (includes LLM intent) | 1-6 (deterministic only) |
| Requires API key | Yes (for strategy 7) | **No** |
| Speed | Faster for DOM steps; ~2-5s for intent steps | Fastest -- no LLM round-trips |
| Use case | Flexible; intent fallback for dynamic UIs | Production replay with zero AI dependency |

### What Happens

```
 CLI               WorkflowEngine        BrowserDriver (direct)     Chrome
  |                      |                      |                      |
  |  load YAML           |                      |                      |
  |--------------------->|                      |                      |
  |                      |  validate steps      |                      |
  |                      |  resolve params       |                      |
  |                      |                      |                      |
  |  execute_workflow()  |                      |                      |
  |--------------------->|                      |                      |
  |                      |                      |                      |
  |                      |== FOR EACH STEP ====>|                      |
  |                      |                      |                      |
  |                      | _find_element_for_step()                    |
  |                      |---.                  |                      |
  |                      |   | strategies 1-6   |                      |
  |                      |   | (no MCP resolver)|                      |
  |                      |<--'                  |                      |
  |                      |                      |                      |
  |                      |  execute action (click, type, etc.)         |
  |                      |--------------------->|  Playwright IPC      |
  |                      |                      |--------------------->|
  |                      |                      |                      |
  |                      |== NEXT STEP ========>|                      |
  |                      |                      |                      |
  |  results summary     |                      |                      |
  |<---------------------|                      |                      |
```

No MCP server is launched. No LLM calls are made. Strategy 7 (intent) is unavailable -- if strategies 1-6 all fail for a step, it falls through to the `on_failure` policy (retry/skip/abort).

### Actual Output (8/8 steps, 25.1s)

```
  Step  Name                        Action    Status     Duration  Strategy
  ----  ----                        ------    ------     --------  --------
    1   Navigate to iDRAC login     navigate  success      2.8s   --
    2   Enter username              input     success      4.2s   id (clr-form-control-1)
    3   Enter password              input     success      0.8s   id (clr-form-control-2)
    4   Click login button          click     success      0.9s   css (button.btn-login)
    5   Expand iDRAC Settings       click     success      8.1s   css (#def-nav-group-idrac-settings > ...)
    6   Click Settings link         click     success      1.0s   id (def-nav-item-settings)
    7   Navigate to Plugins tab     click     success      4.8s   tag_text (button:Plugins)
    8   Verify plugin version       assert    success      2.5s   broad_text (110.1.0-X02)

  Mode: deterministic (strategies 1-6 only)
  Status: completed | Steps: 8/8 | Duration: 25.1s
```

All 8 steps resolve via deterministic strategies -- **no LLM calls, 25.1s total vs. 40.9s with MCP backend**.

---

## MCP Communication Detail

Both commands communicate with Chrome through the Playwright MCP server via stdio JSON-RPC:

```
  Python Process                          MCP Server (Node.js)             Chrome
       |                                        |                            |
       |  stdin: {"method":"tools/call",        |                            |
       |          "params":{                     |                            |
       |            "name":"browser_snapshot",   |                            |
       |            "arguments":{}}}            |                            |
       |--------------------------------------->|                            |
       |                                        |  CDP: getAccessibilityTree |
       |                                        |--------------------------->|
       |                                        |                            |
       |                                        |  CDP: accessibility data   |
       |                                        |<---------------------------|
       |                                        |                            |
       |  stdout: {"result":{                   |                            |
       |    "content":[{                        |                            |
       |      "type":"text",                    |                            |
       |      "text":"- button \"Log In\"       |                            |
       |               [ref=e48]\n..."}]}}      |                            |
       |<---------------------------------------|                            |
       |                                        |                            |
       |  stdin: {"method":"tools/call",        |                            |
       |          "params":{                     |                            |
       |            "name":"browser_click",      |                            |
       |            "arguments":{                |                            |
       |              "element":"Log In",        |                            |
       |              "ref":"e48"}}}            |                            |
       |--------------------------------------->|                            |
       |                                        |  CDP: click(node_id)       |
       |                                        |--------------------------->|
       |                                        |                            |
```

The MCP server assigns `[ref=eXX]` identifiers to each element in the accessibility tree. These refs are ephemeral -- they change on every snapshot. During `record --mcp`, before executing each action, the agent captures real DOM metadata (CSS selector, ID, XPath, tag, classes) from the element via `browser_evaluate`. This ensures the generated YAML workflow contains stable, real selectors rather than transient MCP refs. During `run`, the workflow engine's 7-strategy cascade resolves elements using these real selectors first (fast), falling back to LLM intent resolution only when DOM strategies fail.
