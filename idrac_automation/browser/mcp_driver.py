"""Playwright MCP-based browser driver for LLM-driven automation.

Provides an alternative browser backend that communicates with a Playwright
MCP server, allowing an LLM to drive browser interactions through structured
tool calls (``browser_click``, ``browser_type``, ``browser_snapshot``, etc.).

The MCP server is launched as a subprocess (``npx @playwright/mcp@latest``)
and communicated with over stdio using the ``mcp`` Python SDK.
"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from idrac_automation.config import AppConfig, get_config
from idrac_automation.utils.logger import get_logger

logger = get_logger(__name__)


class MCPBrowserDriver:
    """Browser driver that delegates to a Playwright MCP server.

    Instead of calling Playwright APIs directly, this driver launches
    a Playwright MCP server process and sends tool calls to it.  An LLM
    can use the accessibility snapshots returned by the server to make
    decisions about which elements to interact with.

    Usage::

        driver = MCPBrowserDriver(get_config())
        driver.setup()
        driver.navigate("https://192.168.1.100")
        snapshot = driver.snapshot()
        driver.click(ref="e12")
        driver.close()
    """

    def __init__(self, config: Optional[AppConfig] = None) -> None:
        self.config: AppConfig = config or get_config()
        self._process: Optional[subprocess.Popen] = None
        self._session: Any = None  # MCP ClientSession
        self._read_stream: Any = None
        self._write_stream: Any = None
        self._stdio_cm: Any = None  # stdio_client context manager
        self._session_cm: Any = None  # ClientSession context manager
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._last_snapshot: Optional[str] = None

    # ------------------------------------------------------------------
    # Setup / teardown
    # ------------------------------------------------------------------

    def setup(self) -> "MCPBrowserDriver":
        """Start the Playwright MCP server and establish a connection."""
        mcp_cfg = self.config.mcp
        cmd = [mcp_cfg.server_command] + list(mcp_cfg.server_args)

        # Add headless flag if configured.
        bc = self.config.browser
        if bc.headless and "--headless" not in mcp_cfg.server_args:
            cmd.append("--headless")

        # Add viewport size.
        viewport_flag = f"--viewport-size={bc.window_width}x{bc.window_height}"
        if not any(a.startswith("--viewport-size") for a in mcp_cfg.server_args):
            cmd.append(viewport_flag)

        # On Linux (WSL2, etc.) use system Chrome and --no-sandbox.
        import shutil
        import sys
        if sys.platform == "linux":
            if "--no-sandbox" not in mcp_cfg.server_args:
                cmd.append("--no-sandbox")
            # Prefer system Chrome over Playwright's bundled Chromium for
            # better WSLg display support.
            if not any(a.startswith("--browser") for a in mcp_cfg.server_args):
                chrome_path = shutil.which("google-chrome") or shutil.which("chromium-browser")
                if chrome_path:
                    cmd.extend(["--browser", "chrome", "--executable-path", chrome_path])

        logger.info("Starting MCP server: %s", " ".join(cmd))

        # Create event loop for async MCP SDK.
        self._loop = asyncio.new_event_loop()
        self._loop.run_until_complete(self._async_setup(cmd))

        logger.info("MCP server connected")
        return self

    async def _async_setup(self, cmd: List[str]) -> None:
        """Async setup: launch server and initialize MCP session."""
        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
        except ImportError:
            raise ImportError(
                "The 'mcp' package is required for MCP mode. "
                "Install it with: pip install mcp"
            )

        import os
        server_params = StdioServerParameters(
            command=cmd[0],
            args=cmd[1:],
            env=dict(os.environ),
        )

        # Must store the context managers to keep the connection alive.
        self._stdio_cm = stdio_client(server_params)
        self._read_stream, self._write_stream = await self._stdio_cm.__aenter__()
        self._session_cm = ClientSession(self._read_stream, self._write_stream)
        self._session = await self._session_cm.__aenter__()
        await self._session.initialize()

        # List available tools for logging.
        tools = await self._session.list_tools()
        tool_names = [t.name for t in tools.tools]
        logger.debug("MCP tools available: %s", tool_names)

    def close(self) -> None:
        """Shut down the MCP session and server process."""
        if self._loop and self._session:
            try:
                self._loop.run_until_complete(self._async_close())
            except Exception:
                # anyio cancel-scope task mismatch is expected when using
                # run_until_complete for both setup and teardown — harmless.
                pass
        self._session = None
        self._loop = None
        logger.info("MCP server closed")

    async def _async_close(self) -> None:
        """Async cleanup."""
        if self._session_cm:
            await self._session_cm.__aexit__(None, None, None)
            self._session_cm = None
        if self._stdio_cm:
            await self._stdio_cm.__aexit__(None, None, None)
            self._stdio_cm = None

    def __enter__(self) -> "MCPBrowserDriver":
        self.setup()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Tool call helper
    # ------------------------------------------------------------------

    def _call_tool(self, tool_name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
        """Call an MCP tool synchronously."""
        if not self._session or not self._loop:
            raise RuntimeError("MCP session not initialized. Call setup() first.")
        return self._loop.run_until_complete(
            self._session.call_tool(tool_name, arguments or {})
        )

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def navigate(self, url: str) -> str:
        """Navigate to a URL and return the page snapshot."""
        logger.info("MCP: navigating to %s", url)
        result = self._call_tool("browser_navigate", {"url": url})
        return self._extract_text(result)

    def go_back(self) -> str:
        """Go back in browser history."""
        result = self._call_tool("browser_go_back")
        return self._extract_text(result)

    def go_forward(self) -> str:
        """Go forward in browser history."""
        result = self._call_tool("browser_go_forward")
        return self._extract_text(result)

    # ------------------------------------------------------------------
    # Page observation
    # ------------------------------------------------------------------

    def snapshot(self) -> str:
        """Get the accessibility tree snapshot of the current page.

        Returns a structured text representation where each interactive
        element has a ``ref`` identifier (e.g. ``[ref=e12]``) that can
        be used in subsequent tool calls.
        """
        result = self._call_tool("browser_snapshot")
        text = self._extract_text(result)
        self._last_snapshot = text
        return text

    def screenshot(self, path: Optional[Union[str, Path]] = None) -> Any:
        """Capture a screenshot of the current page."""
        args: Dict[str, Any] = {}
        if path:
            args["path"] = str(path)
        result = self._call_tool("browser_screenshot", args)
        return result

    def get_console_messages(self) -> str:
        """Get browser console log messages."""
        result = self._call_tool("browser_console_messages")
        return self._extract_text(result)

    def get_network_requests(self) -> str:
        """Get network request log."""
        result = self._call_tool("browser_network_requests")
        return self._extract_text(result)

    # ------------------------------------------------------------------
    # Interaction
    # ------------------------------------------------------------------

    def click(self, ref: str) -> str:
        """Click an element by its ref ID from the accessibility snapshot."""
        logger.debug("MCP: click ref=%s", ref)
        result = self._call_tool("browser_click", {"ref": ref})
        return self._extract_text(result)

    def type(self, ref: str, text: str) -> str:
        """Type text into an element (clears existing content first)."""
        logger.debug("MCP: type ref=%s text=%s", ref, text[:50])
        result = self._call_tool("browser_type", {"ref": ref, "text": text})
        return self._extract_text(result)

    def select_option(self, ref: str, value: str) -> str:
        """Select an option from a dropdown."""
        logger.debug("MCP: select_option ref=%s value=%s", ref, value)
        result = self._call_tool("browser_select_option", {"ref": ref, "value": value})
        return self._extract_text(result)

    def hover(self, ref: str) -> str:
        """Hover over an element."""
        result = self._call_tool("browser_hover", {"ref": ref})
        return self._extract_text(result)

    def press_key(self, key: str) -> str:
        """Press a keyboard key."""
        result = self._call_tool("browser_press_key", {"key": key})
        return self._extract_text(result)

    def file_upload(self, paths: List[str]) -> str:
        """Upload files to a file input element."""
        logger.info("MCP: file_upload paths=%s", paths)
        result = self._call_tool("browser_file_upload", {"paths": paths})
        return self._extract_text(result)

    def handle_dialog(self, accept: bool = True, text: Optional[str] = None) -> str:
        """Accept or dismiss a browser dialog."""
        args: Dict[str, Any] = {"accept": accept}
        if text is not None:
            args["text"] = text
        result = self._call_tool("browser_handle_dialog", args)
        return self._extract_text(result)

    # ------------------------------------------------------------------
    # Wait
    # ------------------------------------------------------------------

    def wait(self, seconds: float) -> str:
        """Wait for a specified number of seconds."""
        result = self._call_tool("browser_wait", {"time": int(seconds * 1000)})
        return self._extract_text(result)

    # ------------------------------------------------------------------
    # Tab management
    # ------------------------------------------------------------------

    def tab_list(self) -> str:
        """List all open tabs."""
        result = self._call_tool("browser_tab_list")
        return self._extract_text(result)

    def tab_create(self, url: Optional[str] = None) -> str:
        """Open a new tab."""
        args = {"url": url} if url else {}
        result = self._call_tool("browser_tab_create", args)
        return self._extract_text(result)

    def tab_select(self, index: int) -> str:
        """Switch to a tab by index."""
        result = self._call_tool("browser_tab_select", {"index": index})
        return self._extract_text(result)

    def tab_close(self, index: Optional[int] = None) -> str:
        """Close a tab."""
        args = {"index": index} if index is not None else {}
        result = self._call_tool("browser_tab_close", args)
        return self._extract_text(result)

    # ------------------------------------------------------------------
    # Utility
    # ------------------------------------------------------------------

    def evaluate(self, script: str, ref: Optional[str] = None) -> str:
        """Execute JavaScript in the browser context.

        Parameters
        ----------
        script:
            An arrow function, e.g. ``() => document.title`` or
            ``(element) => element.id`` when *ref* is provided.
        ref:
            Optional element ref from the accessibility snapshot.
            When given, the element is passed as the first argument
            to the arrow function.
        """
        args: Dict[str, Any] = {"function": script}
        if ref:
            args["ref"] = ref
        result = self._call_tool("browser_evaluate", args)
        return self._extract_text(result)

    def resize(self, width: int, height: int) -> str:
        """Resize the browser viewport."""
        result = self._call_tool("browser_resize", {"width": width, "height": height})
        return self._extract_text(result)

    def pdf_save(self, path: Optional[str] = None) -> Any:
        """Save the current page as PDF."""
        args = {"path": path} if path else {}
        return self._call_tool("browser_pdf_save", args)

    # ------------------------------------------------------------------
    # Snapshot parsing helpers
    # ------------------------------------------------------------------

    def find_ref_by_text(self, text: str, snapshot: Optional[str] = None) -> Optional[str]:
        """Find a ref ID in the snapshot by matching element text.

        Parameters
        ----------
        text:
            Text to search for in the snapshot.
        snapshot:
            Accessibility snapshot text. Uses the last cached snapshot
            if not provided.

        Returns
        -------
        str or None
            The ref ID (e.g. "e12") or None if not found.
        """
        snap = snapshot or self._last_snapshot
        if not snap:
            return None

        import re
        # Look for patterns like: textbox "Username" [ref=e12]
        # or: button "Log in" [ref=e20]
        pattern = rf'[^"]*"{re.escape(text)}"[^[]*\[ref=([^\]]+)\]'
        match = re.search(pattern, snap)
        if match:
            return match.group(1)

        # Broader search: any line containing the text and a ref
        for line in snap.splitlines():
            if text.lower() in line.lower():
                ref_match = re.search(r'\[ref=([^\]]+)\]', line)
                if ref_match:
                    return ref_match.group(1)

        return None

    def find_ref_by_role(
        self,
        role: str,
        name: Optional[str] = None,
        snapshot: Optional[str] = None,
    ) -> Optional[str]:
        """Find a ref ID by role and optional name.

        Parameters
        ----------
        role:
            ARIA role to search for (e.g. "button", "textbox", "link").
        name:
            Optional accessible name to match.
        snapshot:
            Accessibility snapshot text.

        Returns
        -------
        str or None
        """
        snap = snapshot or self._last_snapshot
        if not snap:
            return None

        import re
        for line in snap.splitlines():
            line_stripped = line.strip()
            if not line_stripped.startswith(f"- {role}"):
                continue
            if name and f'"{name}"' not in line_stripped:
                continue
            ref_match = re.search(r'\[ref=([^\]]+)\]', line_stripped)
            if ref_match:
                return ref_match.group(1)

        return None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_text(result: Any) -> str:
        """Extract text content from an MCP tool result."""
        if result is None:
            return ""
        if isinstance(result, str):
            return result
        # MCP results are typically lists of content blocks.
        if hasattr(result, "content"):
            parts = []
            for block in result.content:
                if hasattr(block, "text"):
                    parts.append(block.text)
            return "\n".join(parts)
        return str(result)
