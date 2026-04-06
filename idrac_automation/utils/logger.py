"""Logging utility for iDRAC Browser Automation.

Provides structured logging with Rich console output and optional file
handler. Use ``get_logger(name)`` to obtain a configured logger instance.
"""

import logging
from pathlib import Path
from typing import Optional

from rich.console import Console
from rich.logging import RichHandler

from idrac_automation.config import get_config

# Module-level console shared across all loggers.
_console = Console(stderr=True)

_initialized: bool = False


def _ensure_initialized() -> None:
    """Set up the root logger once with handlers from configuration."""
    global _initialized
    if _initialized:
        return

    cfg = get_config().logging

    # ------------------------------------------------------------------
    # Root logger configuration
    # ------------------------------------------------------------------
    root_logger = logging.getLogger("idrac_automation")
    root_logger.setLevel(getattr(logging, cfg.level.upper(), logging.INFO))

    # Avoid duplicate handlers if this is called more than once.
    if root_logger.handlers:
        _initialized = True
        return

    # ------------------------------------------------------------------
    # Rich console handler (structured, coloured output)
    # ------------------------------------------------------------------
    rich_handler = RichHandler(
        console=_console,
        show_time=True,
        show_path=True,
        rich_tracebacks=True,
        tracebacks_show_locals=False,
        markup=False,
    )
    rich_handler.setLevel(getattr(logging, cfg.level.upper(), logging.INFO))
    rich_fmt = logging.Formatter("%(message)s", datefmt="[%X]")
    rich_handler.setFormatter(rich_fmt)
    root_logger.addHandler(rich_handler)

    # ------------------------------------------------------------------
    # File handler (plain text)
    # ------------------------------------------------------------------
    if cfg.file:
        log_path = Path(cfg.file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(str(log_path), encoding="utf-8")
        file_handler.setLevel(getattr(logging, cfg.level.upper(), logging.INFO))
        file_fmt = logging.Formatter(
            "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S",
        )
        file_handler.setFormatter(file_fmt)
        root_logger.addHandler(file_handler)

    _initialized = True


def get_logger(name: Optional[str] = None) -> logging.Logger:
    """Return a configured logger.

    Parameters
    ----------
    name:
        Logger name.  If *None*, the package root logger is returned.
        Typically pass ``__name__`` from the calling module.

    Returns
    -------
    logging.Logger
        A logger that inherits the package-level handlers.
    """
    _ensure_initialized()
    if name is None:
        return logging.getLogger("idrac_automation")
    # Ensure all loggers live under the idrac_automation namespace.
    if not name.startswith("idrac_automation"):
        name = f"idrac_automation.{name}"
    return logging.getLogger(name)
