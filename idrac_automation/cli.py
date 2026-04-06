"""
CLI interface for iDRAC Browser Automation.

Provides commands for:
- Recording user interactions in iDRAC UI
- Replaying recorded sessions
- Running AI analysis on recordings
- Executing workflow automation
- Managing workflows and recordings
"""

import json
import os
import sys
import time
from pathlib import Path

import click
from rich.console import Console
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.table import Table

console = Console()


def _load_config():
    """Load application configuration."""
    from .config import get_config
    return get_config()


def _create_browser_driver(config, headless=None, backend=None):
    """Create and set up a browser driver instance.

    Parameters
    ----------
    config : AppConfig
        Application configuration.
    headless : bool or None
        Override headless setting.
    backend : str or None
        Override browser backend (``"playwright"`` or ``"playwright-mcp"``).
        Falls back to ``config.browser.backend``.
    """
    if headless is not None:
        config.browser.headless = headless

    effective_backend = backend or config.browser.backend

    if effective_backend == "playwright-mcp":
        from .browser.mcp_driver import MCPBrowserDriver
        driver = MCPBrowserDriver(config)
        driver.setup()
        return driver

    from .browser.driver import BrowserDriver
    driver = BrowserDriver(config)
    driver.setup()
    return driver


@click.group()
@click.version_option(version="0.2.0", prog_name="idrac-auto")
def main():
    """iDRAC Browser Automation - AI-driven Chrome automation for Dell iDRAC UI."""
    pass


# ---------------------------------------------------------------------------
# Record command
# ---------------------------------------------------------------------------
@main.command()
@click.option("--name", "-n", required=True, help="Name for the recording session.")
@click.option("--host", "-h", default=None, help="iDRAC host (overrides config).")
@click.option("--username", "-u", default=None, help="iDRAC username.")
@click.option("--password", "-p", default=None, help="iDRAC password (prompted if not given).")
@click.option("--output", "-o", default=None, help="Output directory for recordings.")
@click.option("--auto-login/--no-auto-login", default=True, help="Automatically log in to iDRAC.")
@click.option("--poll-interval", default=2.0, help="Seconds between action polls.")
@click.option("--mcp", is_flag=True,
              help="Use AI agent to record a workflow from a natural language goal.")
@click.option("--goal", "-g", default=None,
              help="Natural language goal for MCP recording mode.")
def record(name, host, username, password, output, auto_login, poll_interval, mcp, goal):
    """Record user interactions in iDRAC UI.

    Opens a Chrome browser pointed at the iDRAC UI and records all user
    clicks, inputs, and navigation. Press Ctrl+C to stop recording.

    With ``--mcp --goal "..."`` the AI agent explores iDRAC autonomously
    and the recorded actions are saved as a replayable session + YAML workflow.
    """
    config = _load_config()
    if host:
        config.idrac.host = host
    if username:
        config.idrac.username = username
    if password:
        config.idrac.password = password
    if output:
        config.recording.output_dir = output

    if not config.idrac.host:
        console.print("[red]Error: iDRAC host is required. Use --host or set IDRAC_HOST.[/red]")
        sys.exit(1)

    if auto_login and not password and not config.idrac.password:
        config.idrac.password = click.prompt("iDRAC password", hide_input=True)

    # ---- MCP agent-based recording mode ----
    if mcp:
        if not goal:
            console.print("[red]Error: --goal is required with --mcp mode.[/red]")
            sys.exit(1)
        if not config.ai.openai_api_key:
            console.print(
                "[red]Error: AI API key required for MCP recording. "
                "Set AI_OPENAI_API_KEY.[/red]"
            )
            sys.exit(1)

        console.print(Panel(
            f"[bold]MCP Agent Recording: {name}[/bold]\n"
            f"Host: {config.idrac.host}\n"
            f"Goal: {goal}\n"
            f"Model: {config.ai.model}",
            title="AI Agent - Record",
        ))

        driver = _create_browser_driver(config, headless=False, backend="playwright-mcp")
        try:
            from .ai_engine.browser_agent import (
                BrowserAgent,
                agent_session_to_recording,
                save_agent_session,
            )
            agent = BrowserAgent(driver, config)
            start_url = f"https://{config.idrac.host}:{config.idrac.port}"

            session = agent.run(
                goal=goal,
                start_url=start_url,
                login_first=auto_login,
                username=config.idrac.username,
                password=config.idrac.password,
            )

            # Display agent results (step table + summary)
            _display_agent_results(session)

            # Save agent session
            agent_path = Path(config.recording.output_dir) / f"{name}_agent.json"
            agent_path.parent.mkdir(parents=True, exist_ok=True)
            save_agent_session(session, str(agent_path))
            console.print(f"[green]Agent session saved: {agent_path}[/green]")

            # Convert to recording format and save
            recording = agent_session_to_recording(session)
            recording.name = name
            output_path = Path(config.recording.output_dir) / f"{name}.json"
            from .recorder.action_recorder import ActionRecorder
            ActionRecorder.save_recording(recording, str(output_path))
            console.print(f"[green]Recording saved: {output_path}[/green]")

            # Generate YAML workflow
            from .ai_engine.action_analyzer import ActionAnalyzer
            from .ai_engine.workflow_generator import WorkflowGenerator
            analyzer = ActionAnalyzer(config)
            analysis = analyzer.analyze_recording(recording)
            generator = WorkflowGenerator(config)
            yaml_content = generator.generate_workflow_yaml(analysis, recording)
            workflow_path = generator.save_workflow(
                yaml_content, name, config.recording.output_dir,
            )
            console.print(f"[green]Workflow generated: {workflow_path}[/green]")

            console.print(Panel(
                f"[green]MCP recording complete![/green]\n"
                f"Actions: {session.total_steps}\n"
                f"Status: {session.status}\n"
                f"Files: {agent_path.name}, {output_path.name}, {Path(workflow_path).name}",
                title="Recording Complete",
            ))
        finally:
            try:
                driver.close()
            except Exception:
                pass
        return

    # ---- Standard JS-injection recording mode ----

    console.print(Panel(
        f"[bold]Recording Session: {name}[/bold]\n"
        f"Host: {config.idrac.host}\n"
        f"Auto-login: {auto_login}\n\n"
        "Interact with the iDRAC UI in the browser window.\n"
        "Press [bold]Ctrl+C[/bold] to stop recording.",
        title="iDRAC Recorder",
    ))

    driver = _create_browser_driver(config, headless=False)
    try:
        from .recorder.action_recorder import ActionRecorder
        recorder = ActionRecorder(driver, config)

        # Navigate to iDRAC
        idrac_url = f"https://{config.idrac.host}:{config.idrac.port}"
        driver.navigate(idrac_url)
        driver.wait_for_page_load()
        # Allow time for iDRAC SPA redirect (e.g. /restgui/index.html -> /#/login)
        time.sleep(3)

        # Auto-login if requested
        if auto_login and config.idrac.username and config.idrac.password:
            console.print("Logging in to iDRAC...")
            from .page_models.login_page import LoginPage
            login_page = LoginPage(driver.driver, config)
            if login_page.login(config.idrac.username, config.idrac.password):
                console.print("[green]Login successful.[/green]")
            else:
                console.print("[yellow]Login may have failed. Continuing recording anyway.[/yellow]")

        # Start recording
        recorder.start_recording(name)
        console.print("[green]Recording started. Interact with iDRAC in the browser...[/green]")

        # Poll loop
        action_count = 0
        try:
            while True:
                try:
                    new_actions = recorder.poll_actions()
                except Exception as poll_err:
                    # Chrome may have crashed or been closed by the user.
                    console.print(
                        f"\n[yellow]Browser disconnected ({type(poll_err).__name__}). "
                        "Stopping recording.[/yellow]"
                    )
                    break
                if new_actions:
                    action_count += len(new_actions)
                    for action in new_actions:
                        console.print(
                            f"  [{action.action_type.value}] {action.target_selector or action.url} "
                            f"{'= ' + action.value if action.value else ''}"
                        )
                    console.print(f"  Total actions: {action_count}", style="dim")
                time.sleep(poll_interval)
        except KeyboardInterrupt:
            pass

        # Stop and save recording
        console.print("\n[yellow]Stopping recording...[/yellow]")
        try:
            session = recorder.stop_recording()
        except Exception:
            # Recorder may already be stopped or browser gone.
            session = getattr(recorder, "current_session", None)

        if session and session.actions:
            output_path = Path(config.recording.output_dir) / f"{name}.json"
            output_path.parent.mkdir(parents=True, exist_ok=True)
            recorder.save_recording(session, str(output_path))

            console.print(Panel(
                f"[green]Recording saved![/green]\n"
                f"File: {output_path}\n"
                f"Actions recorded: {len(session.actions)}\n"
                f"Duration: {session.end_time}",
                title="Recording Complete",
            ))
        else:
            console.print("[yellow]No actions were recorded.[/yellow]")

    finally:
        try:
            driver.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Replay command
# ---------------------------------------------------------------------------
@main.command()
@click.argument("recording_file", type=click.Path(exists=True))
@click.option("--speed", "-s", default=1.0, help="Playback speed multiplier (2.0 = 2x faster).")
@click.option("--host", "-h", default=None, help="Override iDRAC host from recording.")
@click.option("--headless/--no-headless", default=False, help="Run in headless mode.")
@click.option("--stop-on-failure/--continue-on-failure", default=False, help="Stop on first failure.")
@click.option("--auto-login/--no-auto-login", default=None,
              help="Auto-login before replay. Default: auto-detect from recording.")
def replay(recording_file, speed, host, headless, stop_on_failure, auto_login):
    """Replay a recorded iDRAC session.

    Replays all actions from a recording file, using smart element
    location and AI fallback when selectors don't match.

    By default, auto-login is skipped when the recording already
    contains login actions (input actions targeting login form fields).
    Use --auto-login or --no-auto-login to override.
    """
    config = _load_config()
    if host:
        config.idrac.host = host

    console.print(Panel(
        f"[bold]Replaying: {recording_file}[/bold]\n"
        f"Speed: {speed}x\n"
        f"Headless: {headless}",
        title="iDRAC Replay",
    ))

    from .browser.element_locator import ElementLocator
    from .recorder.action_recorder import ActionRecorder
    from .replayer.action_replayer import ActionReplayer

    # Load recording
    recorder = ActionRecorder(None, config)
    session = recorder.load_recording(recording_file)
    console.print(f"Loaded {len(session.actions)} actions from '{session.name}'")

    # Auto-detect whether the recording contains its own login actions
    if auto_login is None:
        from .recorder.action_recorder import ActionType
        _login_ids = {"clr-form-control-1", "clr-form-control-2", "#user", "#password"}
        _login_desc_keywords = {"username", "password"}

        def _is_login_action(a):
            if a.action_type != ActionType.INPUT:
                return False
            # Traditional JS-injection recordings: match by id/selector
            if (a.target_id in _login_ids
                    or (a.target_selector or "") in _login_ids):
                return True
            # MCP recordings: match by element_description in metadata
            meta = a.metadata or {}
            desc = (meta.get("element_description", "") or "").lower()
            if any(kw in desc for kw in _login_desc_keywords):
                return True
            return False

        has_login_actions = any(_is_login_action(a) for a in session.actions)
        if has_login_actions:
            auto_login = False
            console.print("[dim]Recording contains login actions; skipping auto-login.[/dim]")
        else:
            auto_login = True

    driver = _create_browser_driver(config, headless=headless)
    try:
        # Navigate to iDRAC
        idrac_url = f"https://{config.idrac.host}:{config.idrac.port}"
        driver.navigate(idrac_url)
        driver.wait_for_page_load()
        time.sleep(3)

        if auto_login and config.idrac.username and config.idrac.password:
            console.print("Logging in to iDRAC...")
            from .page_models.login_page import LoginPage
            login_page = LoginPage(driver.driver, config)
            if login_page.login(config.idrac.username, config.idrac.password):
                console.print("[green]Login successful.[/green]")
            else:
                console.print("[yellow]Login may have failed. Continuing replay anyway.[/yellow]")

            # Wait for spinner overlay to disappear before replaying
            console.print("Waiting for dashboard to finish loading...")
            from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
            try:
                driver.driver.locator(".spinner_overlay").wait_for(state="hidden", timeout=30000)
            except PlaywrightTimeoutError:
                pass
            time.sleep(2)
            console.print("[green]Dashboard ready.[/green]")
        else:
            console.print("[dim]Skipping auto-login; recording will handle login.[/dim]")

        locator = ElementLocator(driver)
        replayer = ActionReplayer(driver, locator, config)

        # Validate before replay
        issues = replayer.validate_session(session)
        if issues:
            console.print("[yellow]Validation warnings:[/yellow]")
            for issue in issues:
                console.print(f"  - {issue}")

        # Replay
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            console=console,
        ) as progress:
            task = progress.add_task("Replaying actions...", total=len(session.actions))
            result = replayer.replay_session(session, speed=speed)
            progress.update(task, completed=len(session.actions))

        # Display results
        _display_replay_results(result)

    finally:
        driver.close()


def _display_replay_results(result):
    """Display replay results in a formatted table."""
    table = Table(title=f"Replay Results: {result.session_name}")
    table.add_column("Step", style="dim", width=6)
    table.add_column("Action", width=12)
    table.add_column("Status", width=10)
    table.add_column("Found By", width=15)
    table.add_column("Error", width=40)

    for ar in result.action_results:
        status_style = {
            "success": "green",
            "failed": "red",
            "skipped": "yellow",
        }.get(ar.status, "white")
        table.add_row(
            str(ar.action_index),
            ar.action_type,
            f"[{status_style}]{ar.status}[/{status_style}]",
            ar.element_found_by,
            ar.error_message[:40] if ar.error_message else "",
        )

    console.print(table)
    console.print(
        f"\nTotal: {result.total_actions} | "
        f"[green]Passed: {result.successful}[/green] | "
        f"[red]Failed: {result.failed}[/red] | "
        f"[yellow]Skipped: {result.skipped}[/yellow] | "
        f"Duration: {result.duration_seconds:.1f}s"
    )


# ---------------------------------------------------------------------------
# Analyze command
# ---------------------------------------------------------------------------
@main.command()
@click.argument("recording_file", type=click.Path(exists=True))
@click.option("--generate-workflow/--no-generate-workflow", default=True,
              help="Generate a reusable workflow from the analysis.")
@click.option("--generate-script/--no-generate-script", default=False,
              help="Generate a standalone Python script.")
@click.option("--output-dir", "-o", default=None, help="Output directory for generated files.")
def analyze(recording_file, generate_workflow, generate_script, output_dir):
    """Analyze a recording with AI to understand the workflow.

    \b
    Usage:
        idrac-auto analyze recording.json
    """
    config = _load_config()
    output_dir = output_dir or config.recording.output_dir

    from .ai_engine.action_analyzer import ActionAnalyzer
    from .recorder.action_recorder import ActionRecorder

    recorder = ActionRecorder(None, config)

    # Detect AgentSession format (has "goal" key) vs RecordingSession
    with open(recording_file, "r", encoding="utf-8") as fh:
        raw_data = json.load(fh)

    if "goal" in raw_data and "status" in raw_data:
        # AgentSession format — convert to RecordingSession
        from .ai_engine.browser_agent import (
            agent_session_to_recording,
            load_agent_session,
        )
        agent_sess = load_agent_session(recording_file)
        session = agent_session_to_recording(agent_sess)
        console.print(
            f"Loaded agent session from '{recording_file}' "
            f"({len(session.actions)} actions, goal: {agent_sess.goal[:60]})"
        )
    else:
        session = recorder.load_recording(recording_file)
        console.print(f"Loaded {len(session.actions)} actions from '{session.name}' ({recording_file})")

    console.print(Panel(
        f"[bold]Analyzing: {recording_file}[/bold]",
        title="AI Analysis",
    ))

    # Analyze with AI
    analyzer = ActionAnalyzer(config)
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console,
    ) as progress:
        task = progress.add_task("Analyzing with AI...", total=None)
        analysis = analyzer.analyze_recording(session)
        progress.update(task, completed=1, total=1)

    # Display analysis
    console.print(Panel(
        f"[bold]{analysis.workflow_name}[/bold]\n\n"
        f"{analysis.workflow_description}\n\n"
        f"[bold]Intent:[/bold] {analysis.intent}\n"
        f"[bold]Confidence:[/bold] {analysis.confidence:.0%}\n"
        f"[bold]Pages:[/bold] {', '.join(analysis.key_pages)}\n"
        f"[bold]Tags:[/bold] {', '.join(analysis.tags)}",
        title="Analysis Result",
    ))

    console.print("\n[bold]Steps:[/bold]")
    for i, step in enumerate(analysis.steps_summary, 1):
        console.print(f"  {i}. {step}")

    if analysis.parameters:
        console.print("\n[bold]Extracted Parameters:[/bold]")
        for key, value in analysis.parameters.items():
            console.print(f"  {key}: {value}")

    if analysis.suggested_optimizations:
        console.print("\n[bold]Suggested Optimizations:[/bold]")
        for opt in analysis.suggested_optimizations:
            console.print(f"  - {opt}")

    # Generate workflow
    if generate_workflow:
        from .ai_engine.workflow_generator import WorkflowGenerator
        generator = WorkflowGenerator(config)
        yaml_content = generator.generate_workflow_yaml(analysis, session)
        workflow_path = generator.save_workflow(
            yaml_content, analysis.workflow_name, output_dir
        )
        console.print(f"\n[green]Workflow saved: {workflow_path}[/green]")

    # Generate script
    if generate_script:
        from .ai_engine.workflow_generator import WorkflowGenerator
        generator = WorkflowGenerator(config)
        script_content = generator.generate_python_script(analysis, session)
        script_name = analysis.workflow_name.lower().replace(" ", "_")
        script_path = Path(output_dir) / f"{script_name}.py"
        script_path.parent.mkdir(parents=True, exist_ok=True)
        script_path.write_text(script_content)
        console.print(f"[green]Script saved: {script_path}[/green]")


# ---------------------------------------------------------------------------
# Run command (execute workflow)
# ---------------------------------------------------------------------------
def _resolve_workflow_file(name_or_path: str) -> str:
    """Resolve a workflow name or path to an actual file path.

    If *name_or_path* points to an existing file it is returned as-is.
    Otherwise the builtin workflow directory is searched for a match by
    filename stem (with or without ``.yaml`` / ``.yml`` extension).
    """
    if os.path.isfile(name_or_path):
        return name_or_path

    builtin_dir = Path(__file__).parent / "workflows" / "builtin"
    # Try exact filename match first, then stem match
    for ext in ("", ".yaml", ".yml"):
        candidate = builtin_dir / (name_or_path + ext)
        if candidate.is_file():
            return str(candidate)

    # Fuzzy: match against stems ignoring case and hyphens/underscores
    normalised = name_or_path.lower().replace("-", "_").replace(" ", "_")
    for entry in builtin_dir.glob("*.y*ml"):
        if entry.suffix not in (".yaml", ".yml"):
            continue
        if entry.stem.lower().replace("-", "_") == normalised:
            return str(entry)

    # Nothing found – return original so Click reports a clear error
    return name_or_path


@main.command()
@click.argument("workflow_file")
@click.option("--host", "-h", required=True, help="iDRAC host.")
@click.option("--username", "-u", default=None, help="iDRAC username.")
@click.option("--password", "-p", default=None, help="iDRAC password.")
@click.option("--param", "-P", multiple=True, help="Workflow parameter as key=value.")
@click.option("--headless/--no-headless", default=True, help="Run in headless mode.")
@click.option("--dry-run", is_flag=True, help="Validate workflow without executing.")
@click.option("--backend", "-b", default=None, type=click.Choice(["playwright", "playwright-mcp"]),
              help="Browser backend (default: from config, typically 'playwright').")
def run(workflow_file, host, username, password, param, headless, dry_run, backend):
    """Execute a workflow automation against an iDRAC host.

    WORKFLOW_FILE can be a path to a YAML file or the name of a builtin
    workflow (e.g. ``idrac_plugin_installation``, ``firmware_update``).

    When ``--backend mcp`` is used, the workflow engine uses an LLM to
    resolve ``intent`` fields in workflow steps via accessibility snapshots,
    enabling resilient element resolution without fragile CSS selectors.
    """
    workflow_file = _resolve_workflow_file(workflow_file)
    if not os.path.isfile(workflow_file):
        console.print(f"[red]Workflow not found: {workflow_file}[/red]")
        console.print("Run [bold]idrac-auto workflows[/bold] to see available builtins.")
        sys.exit(1)
    config = _load_config()
    config.idrac.host = host
    if username:
        config.idrac.username = username
    if password:
        config.idrac.password = password
    elif not config.idrac.password:
        config.idrac.password = click.prompt("iDRAC password", hide_input=True)

    # Parse parameters
    params = {
        "idrac_host": config.idrac.host,
        "username": config.idrac.username,
        "password": config.idrac.password,
    }
    for p in param:
        if "=" not in p:
            console.print(f"[red]Invalid parameter format: {p} (expected key=value)[/red]")
            sys.exit(1)
        key, value = p.split("=", 1)
        params[key] = value

    from .workflows.workflow_engine import WorkflowEngine

    # Load workflow
    engine_stub = WorkflowEngine(None, None, config)
    workflow = engine_stub.load_workflow(workflow_file)

    console.print(Panel(
        f"[bold]{workflow['name']}[/bold]\n"
        f"{workflow.get('description', '')}\n\n"
        f"Host: {host}\n"
        f"Steps: {len(workflow.get('steps', []))}\n"
        f"Headless: {headless}",
        title="Workflow Execution",
    ))

    if dry_run:
        console.print("[yellow]Dry run - validating workflow only.[/yellow]")
        # Validate parameters
        for pname, pdef in workflow.get("parameters", {}).items():
            if pdef.get("required", False) and pname not in params:
                console.print(f"[red]Missing required parameter: {pname}[/red]")
        console.print("[green]Workflow validation complete.[/green]")
        return

    driver = _create_browser_driver(config, headless=headless, backend=backend)
    try:
        locator = None
        mcp_resolver = None

        effective_backend = backend or config.browser.backend
        if effective_backend == "playwright-mcp":
            from .browser.mcp_element_resolver import MCPElementResolver
            mcp_resolver = MCPElementResolver(driver, config)
            console.print("[dim]MCP intent-based element resolution enabled.[/dim]")
        else:
            from .browser.element_locator import ElementLocator
            locator = ElementLocator(driver)

        engine = WorkflowEngine(
            driver, locator, config,
            mcp_element_resolver=mcp_resolver,
        )

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            console=console,
        ) as progress:
            task = progress.add_task("Executing workflow...", total=len(workflow.get("steps", [])))
            result = engine.execute_workflow(workflow, params)
            progress.update(task, completed=result.completed_steps)

        # Display results
        _display_workflow_results(result)

    finally:
        driver.close()


# ---------------------------------------------------------------------------
# Execute command (deterministic, no AI/MCP dependency)
# ---------------------------------------------------------------------------
@main.command()
@click.argument("workflow_file")
@click.option("--host", "-h", required=True, help="iDRAC host.")
@click.option("--username", "-u", default=None, help="iDRAC username.")
@click.option("--password", "-p", default=None, help="iDRAC password.")
@click.option("--param", "-P", multiple=True, help="Workflow parameter as key=value.")
@click.option("--headless/--no-headless", default=True, help="Run in headless mode.")
@click.option("--dry-run", is_flag=True, help="Validate workflow without executing.")
def execute(workflow_file, host, username, password, param, headless, dry_run):
    """Execute a workflow using only deterministic element strategies (no AI).

    Like ``run``, but uses only strategies 1-6 (ID, CSS, XPath,
    parent+text, tag+text, broad text) for element resolution.
    Strategy 7 (LLM intent) is never attempted.

    WORKFLOW_FILE can be a path to a YAML file or the name of a builtin
    workflow (e.g. ``idrac_plugin_installation``, ``firmware_update``).

    \b
    Examples:
        idrac-auto execute recordings/ai-plugin-install.yaml -h 10.0.0.1
        idrac-auto execute idrac_plugin_installation -h 10.0.0.1 -u root -p calvin
    """
    workflow_file = _resolve_workflow_file(workflow_file)
    if not os.path.isfile(workflow_file):
        console.print(f"[red]Workflow not found: {workflow_file}[/red]")
        console.print("Run [bold]idrac-auto workflows[/bold] to see available builtins.")
        sys.exit(1)
    config = _load_config()
    config.idrac.host = host
    if username:
        config.idrac.username = username
    if password:
        config.idrac.password = password
    elif not config.idrac.password:
        config.idrac.password = click.prompt("iDRAC password", hide_input=True)

    # Parse parameters
    params = {
        "idrac_host": config.idrac.host,
        "username": config.idrac.username,
        "password": config.idrac.password,
    }
    for p in param:
        if "=" not in p:
            console.print(f"[red]Invalid parameter format: {p} (expected key=value)[/red]")
            sys.exit(1)
        key, value = p.split("=", 1)
        params[key] = value

    from .workflows.workflow_engine import WorkflowEngine

    # Load workflow
    engine_stub = WorkflowEngine(None, None, config)
    workflow = engine_stub.load_workflow(workflow_file)

    console.print(Panel(
        f"[bold]{workflow['name']}[/bold]\n"
        f"{workflow.get('description', '')}\n\n"
        f"Host: {host}\n"
        f"Steps: {len(workflow.get('steps', []))}\n"
        f"Headless: {headless}\n"
        f"Mode: deterministic (strategies 1-6 only)",
        title="Workflow Execution (deterministic)",
    ))

    if dry_run:
        console.print("[yellow]Dry run - validating workflow only.[/yellow]")
        for pname, pdef in workflow.get("parameters", {}).items():
            if pdef.get("required", False) and pname not in params:
                console.print(f"[red]Missing required parameter: {pname}[/red]")
        console.print("[green]Workflow validation complete.[/green]")
        return

    # Always use the direct Playwright backend — no MCP, no AI.
    driver = _create_browser_driver(config, headless=headless, backend="playwright")
    try:
        from .browser.element_locator import ElementLocator

        locator = ElementLocator(driver)
        engine = WorkflowEngine(driver, locator, config)

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            console=console,
        ) as progress:
            task = progress.add_task("Executing workflow...", total=len(workflow.get("steps", [])))
            result = engine.execute_workflow(workflow, params)
            progress.update(task, completed=result.completed_steps)

        # Display results
        _display_workflow_results(result)

    finally:
        driver.close()


def _display_workflow_results(result):
    """Display workflow execution results."""
    table = Table(title=f"Workflow Results: {result.workflow_name}")
    table.add_column("Step", style="dim", width=6)
    table.add_column("Name", width=30)
    table.add_column("Action", width=12)
    table.add_column("Status", width=10)
    table.add_column("Duration", width=10)
    table.add_column("Error", width=30)

    for i, sr in enumerate(result.step_results, 1):
        status_style = {
            "success": "green",
            "failed": "red",
            "skipped": "yellow",
        }.get(sr.status, "white")
        table.add_row(
            str(i),
            sr.step_name[:30],
            sr.action,
            f"[{status_style}]{sr.status}[/{status_style}]",
            f"{sr.duration_seconds:.1f}s",
            sr.error_message[:30] if sr.error_message else "",
        )

    console.print(table)
    status_color = "green" if result.status == "completed" else "red"
    console.print(
        f"\n[{status_color}]Status: {result.status}[/{status_color}] | "
        f"Steps: {result.completed_steps}/{result.total_steps} | "
        f"Duration: {result.duration_seconds:.1f}s"
    )


# ---------------------------------------------------------------------------
# Workflows list command
# ---------------------------------------------------------------------------
@main.command(name="workflows")
@click.option("--directory", "-d", default=None, help="Directory to search for workflows.")
def list_workflows(directory):
    """List available workflow definitions."""
    config = _load_config()
    workflow_dir = directory or str(
        Path(__file__).parent / "workflows" / "builtin"
    )

    from .workflows.workflow_engine import WorkflowEngine
    engine = WorkflowEngine(None, None, config)
    workflows = engine.list_workflows(workflow_dir)

    if not workflows:
        console.print("[yellow]No workflows found.[/yellow]")
        return

    table = Table(title="Available Workflows")
    table.add_column("Name", width=30)
    table.add_column("Description", width=50)
    table.add_column("Parameters", width=30)
    table.add_column("File", width=30)

    for wf in workflows:
        params = ", ".join(wf.get("parameters", {}).keys())
        table.add_row(
            wf.get("name", "Unknown"),
            wf.get("description", "")[:50],
            params,
            wf.get("file", ""),
        )

    console.print(table)


# ---------------------------------------------------------------------------
# Recordings list command
# ---------------------------------------------------------------------------
@main.command(name="recordings")
@click.option("--directory", "-d", default=None, help="Directory to search for recordings.")
def list_recordings(directory):
    """List saved recordings."""
    config = _load_config()
    rec_dir = Path(directory or config.recording.output_dir)

    if not rec_dir.exists():
        console.print("[yellow]No recordings directory found.[/yellow]")
        return

    recordings = list(rec_dir.glob("*.json"))
    if not recordings:
        console.print("[yellow]No recordings found.[/yellow]")
        return

    table = Table(title="Saved Recordings")
    table.add_column("Name", width=30)
    table.add_column("Actions", width=10)
    table.add_column("Date", width=20)
    table.add_column("Host", width=20)
    table.add_column("File", width=30)

    for rec_file in sorted(recordings):
        try:
            data = json.loads(rec_file.read_text())
            table.add_row(
                data.get("name", "Unknown"),
                str(len(data.get("actions", []))),
                data.get("start_time", "")[:19],
                data.get("idrac_host", ""),
                rec_file.name,
            )
        except (json.JSONDecodeError, KeyError):
            table.add_row("(corrupt)", "", "", "", rec_file.name)

    console.print(table)


if __name__ == "__main__":
    main()


# ---------------------------------------------------------------------------
# Explore command (natural language agent via MCP)
# ---------------------------------------------------------------------------
@main.command()
@click.argument("prompt")
@click.option("--host", "-h", required=True, help="iDRAC host.")
@click.option("--username", "-u", default=None, help="iDRAC username.")
@click.option("--password", "-p", default=None, help="iDRAC password.")
@click.option("--max-steps", default=None, type=int,
              help="Maximum agent steps (overrides AGENT_MAX_STEPS).")
@click.option("--headless/--no-headless", default=True, help="Run in headless mode.")
@click.option("--save-session", "-s", default=None,
              help="Save the agent session to this JSON file.")
@click.option("--generate-workflow", is_flag=True,
              help="Convert the agent session into a reusable YAML workflow.")
@click.option("--no-confirm", is_flag=True,
              help="Skip confirmation prompts for destructive actions.")
def explore(prompt, host, username, password, max_steps, headless,
            save_session, generate_workflow, no_confirm):
    """Explore iDRAC with a natural language prompt via AI agent.

    The agent navigates the iDRAC web UI autonomously using an LLM that
    reads accessibility snapshots and decides what to click, type, or
    navigate.  No YAML workflow or CSS selectors are needed.

    \b
    Examples:
        idrac-auto explore "check what firmware is installed" -h 10.0.0.1
        idrac-auto explore "install plugin from /tmp/dtm.exe" -h 10.0.0.1 -u root -p calvin
        idrac-auto explore "is the RAID controller healthy?" -h 10.0.0.1 --save-session raid.json
    """
    config = _load_config()
    config.idrac.host = host
    if username:
        config.idrac.username = username
    if password:
        config.idrac.password = password
    elif not config.idrac.password:
        config.idrac.password = click.prompt("iDRAC password", hide_input=True)
    if max_steps is not None:
        config.agent.max_steps = max_steps
    if no_confirm:
        config.agent.require_confirmation = False

    if not config.ai.openai_api_key:
        console.print(
            "[red]Error: AI API key is required for explore mode. "
            "Set AI_OPENAI_API_KEY.[/red]"
        )
        sys.exit(1)

    console.print(Panel(
        f"[bold]Exploring iDRAC[/bold]\n"
        f"Host: {host}\n"
        f"Prompt: {prompt}\n"
        f"Max steps: {config.agent.max_steps}\n"
        f"Model: {config.ai.model}\n"
        f"Headless: {headless}",
        title="AI Agent - Explore",
    ))

    driver = _create_browser_driver(config, headless=headless, backend="playwright-mcp")
    try:
        from .ai_engine.browser_agent import BrowserAgent

        agent = BrowserAgent(driver, config)
        start_url = f"https://{config.idrac.host}:{config.idrac.port}"

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            console=console,
        ) as progress:
            task = progress.add_task(
                "Agent exploring iDRAC...", total=config.agent.max_steps,
            )
            session = agent.run(
                goal=prompt,
                start_url=start_url,
                login_first=True,
                username=config.idrac.username,
                password=config.idrac.password,
            )
            progress.update(task, completed=session.total_steps)

        # Display results
        _display_agent_results(session)

        # Save session
        if save_session:
            from .ai_engine.browser_agent import (
                agent_session_to_recording,
                save_agent_session,
            )
            from .recorder.action_recorder import ActionRecorder

            save_path = Path(save_session)
            save_path.parent.mkdir(parents=True, exist_ok=True)
            save_agent_session(session, str(save_path))
            console.print(f"\n[green]Agent session saved: {save_path}[/green]")

            # Also save as RecordingSession format for the analyze pipeline
            recording = agent_session_to_recording(session)
            rec_path = save_path.with_name(
                save_path.stem + "_recording.json"
            )
            ActionRecorder.save_recording(recording, str(rec_path))
            console.print(f"[green]Recording saved: {rec_path}[/green]")

        # Generate workflow from session
        if generate_workflow and session.actions:
            from .ai_engine.action_analyzer import ActionAnalyzer
            from .ai_engine.browser_agent import agent_session_to_recording
            from .ai_engine.workflow_generator import WorkflowGenerator

            recording = agent_session_to_recording(session)
            analyzer = ActionAnalyzer(config)
            analysis = analyzer.analyze_recording(recording)
            generator = WorkflowGenerator(config)
            yaml_content = generator.generate_workflow_yaml(analysis, recording)
            workflow_path = generator.save_workflow(
                yaml_content, analysis.workflow_name,
                config.recording.output_dir,
            )
            console.print(f"[green]Workflow generated: {workflow_path}[/green]")

    finally:
        try:
            driver.close()
        except Exception:
            pass


def _display_agent_results(session):
    """Display agent session results in a formatted table."""
    table = Table(title=f"Agent Session: {session.name}")
    table.add_column("Step", style="dim", width=4)
    table.add_column("Action", width=10)
    table.add_column("Element", width=25)
    table.add_column("Status", width=6)
    table.add_column("Reasoning", width=50)

    for action in session.actions:
        status_style = "green" if action.success else "red"
        if action.action_type == "done":
            element_desc = "(goal reached)"
        else:
            element_desc = action.element_name or action.element_description or action.url
        table.add_row(
            str(action.step_number),
            action.action_type,
            (element_desc or "")[:25],
            f"[{status_style}]{'ok' if action.success else 'fail'}[/{status_style}]",
            (action.llm_reasoning or "")[:80],
        )

    console.print(table)

    status_color = "green" if session.status == "completed" else "red"
    console.print(
        f"\n[{status_color}]Status: {session.status}[/{status_color}] | "
        f"Steps: {session.total_steps} | "
        f"Goal: {session.goal[:60]}"
    )
    if session.final_summary:
        console.print(f"\n[bold]Summary:[/bold] {session.final_summary}")
