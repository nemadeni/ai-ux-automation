# iDRAC Browser Automation (Playwright) - Project Notes

## Build and Run Commands

```bash
# Install dependencies
uv pip install -e ".[dev]"

# No 'playwright install chromium' needed on Linux/WSL2 --
# the tool auto-detects system Chrome (/usr/bin/google-chrome).
# On other platforms: playwright install chromium

# Run the CLI
idrac-auto --help

# Run tests
pytest -v

# Lint
ruff check .
```

## Project Architecture

- **Browser automation**: Playwright sync API with bundled Chromium
- **MCP backend**: Playwright MCP server for LLM-driven automation
- **Action recording**: JavaScript injection captures clicks, inputs, navigation
- **AI analysis**: OpenAI-compatible LLM analyzes recordings to identify workflows
- **Workflow engine**: YAML-defined reusable automation workflows (dual-backend)
- **Page models**: Page Object Model pattern for iDRAC UI pages

## iDRAC UI Notes

- iDRAC 9 uses a single-page app at `/restgui/start.html`
- Login page selectors: `#user`, `#password`, `#btnLogin`
- Dashboard shows: system health, alerts, power, temperatures
- Uses iframes in some views - use `page.frame_locator()` (stateless)
- Self-signed SSL certs handled by `ignore_https_errors=True`
- Session timeout dialogs handled via `page.on("dialog", ...)`

## LLM Configuration

Supports any OpenAI-compatible API:
- OpenAI direct
- Anthropic (via `AI_BASE_URL=https://api.anthropic.com/v1/`)
- Ollama local (`AI_BASE_URL=http://localhost:11434/v1`)
- LiteLLM proxy
- Dell internal gateway (openai/gpt-oss-120b)

### Model auto-detection

When `AI_MODEL` is not set (or `ai_model` is empty in `config/default.json`),
the model name is automatically read from the Devin CLI configuration at
`~/.config/cognition/config.json` (`agent.model` key). If Devin is not
installed or the config is missing, falls back to `gpt-4`.

Priority order: env var `AI_MODEL` > `config/default.json` `ai_model` > Devin config > `gpt-4`.

## Playwright-specific Notes

- Playwright auto-waits on every action — no explicit `WebDriverWait` needed
- No implicit wait toggling — each locator action has its own timeout
- Frame access is stateless via `page.frame_locator("#id")`
- File uploads work on hidden inputs via `locator.set_input_files(path)`
- `locator.click(force=True)` replaces JS click fallback
- `locator.fill(text)` replaces `clear()` + `send_keys()`

## MCP Agent Commands

Three commands support natural-language / LLM-driven automation via Playwright MCP:

### `idrac-auto explore` — Free-form AI agent

```bash
idrac-auto explore "check what firmware is installed" -h 10.0.0.1 -u root -p calvin
idrac-auto explore "install the DTM plugin" -h 10.0.0.1 --save-session session.json --generate-workflow
```

Drives the browser autonomously — no YAML, no selectors. The LLM reads
accessibility snapshots and decides what to click/type at each step.

### `idrac-auto run --backend playwright-mcp` — MCP-backed workflow execution

```bash
idrac-auto run idrac-plugin-installation -h 10.0.0.1 -u root -p calvin -b playwright-mcp
```

Executes existing YAML workflows using the MCP backend. Uses the 7-strategy
element finding cascade (ID → CSS → XPath → parent+text → tag+text →
broad text → intent/LLM) for resilient element resolution.

### `idrac-auto execute` — Deterministic workflow execution (no AI)

```bash
idrac-auto execute recordings/ai-plugin-install.yaml -h 10.0.0.1 -u root -p calvin
idrac-auto execute recordings/ai-plugin-install.yaml -h 10.0.0.1 --dry-run
```

Executes YAML workflows using **only deterministic strategies 1-6** (ID → CSS →
XPath → parent+text → tag+text → broad text). No MCP server, no LLM, no API key.
Always uses the direct Playwright backend. This is the intended way to replay
AI-generated workflows in production.

### `idrac-auto record --mcp` — AI-recorded workflow

```bash
idrac-auto record -n "my-workflow" -h 10.0.0.1 -u root -p calvin --mcp --goal "install plugin from /tmp/dtm.exe"
```

The AI agent explores iDRAC to achieve the goal, then the session is saved
as a recording + YAML workflow for deterministic future replays.

## Key Architecture Files (MCP)

| File | Purpose |
|------|---------|
| `ai_engine/browser_agent.py` | Multi-turn LLM agent loop (BrowserAgent, AgentAction, AgentSession) |
| `browser/mcp_driver.py` | MCP stdio client wrapping Playwright MCP server |
| `browser/mcp_element_resolver.py` | Intent-based element finding via snapshots + LLM |
| `config.py` → `AgentSettings` | Agent config: max_steps, stuck_threshold, confirmation, timeouts |

### YAML Workflow Step Fields

Steps support multiple locator fields for the 7-strategy element cascade:

```yaml
- name: "Click login button"
  action: click
  selector: "button.btn.btn-primary"           # CSS selector (strategies 1-2)
  id: "btnLogin"                               # element ID (strategy 1)
  xpath: "//button[@type='submit']"            # XPath (strategy 3)
  text: "Log In"                               # visible text (strategies 4-6)
  tag: "button"                                # HTML tag (strategies 4-5)
  intent: "The primary login submit button"    # LLM fallback (strategy 7)
```

Resolution cascade: ID → CSS selector → XPath → parent ID + text → tag + text → broad text search → intent (LLM).

### Deterministic Workflow Design

The recording pipeline is hardened to ensure reusable YAML workflows execute
via deterministic strategies (1-6) and never fall back to LLM intent (strategy 7):

- **`_DOM_METADATA_JS`** captures 12 fields per element: `selector`, `id`, `xpath`,
  `tag`, `classes`, `text`, `aria_label`, `name_attr`, `placeholder`, `role`, `type`,
  `data_testid`.
- **`_build_attr_selector()`** builds stable CSS selectors from DOM attributes
  (preference: `data-testid` > `name` > `aria-label` > `placeholder`).
- **`_build_fallback_yaml()`** emits `xpath` as a separate field, replaces positional
  selectors with attribute-based ones, and warns when steps lack deterministic locators.
- **`generate_workflow_yaml()`** strips ephemeral `[ref=eXX]` selectors and validates
  that every actionable step has at least one deterministic locator.
- **`test_deterministic_workflows.py`** enforces these invariants with 38 tests.
