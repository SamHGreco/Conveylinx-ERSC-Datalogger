"""Application-wide logging configuration.

Provides a single entry point, :func:`configure_logging`, used by ``main.py``
and by background workers so that all log records share a consistent format
and destination. Keeping this separate from business logic lets later phases
(acquisition, control, database) log to the same rotating file without each
module reconfiguring the logging system.
"""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

DEFAULT_LOG_DIR = Path("logs")
DEFAULT_LOG_FILE = "conveylinx_monitor.log"
LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"


def configure_logging(
    log_dir: Path | str = DEFAULT_LOG_DIR,
    level: int = logging.INFO,
    max_bytes: int = 5 * 1024 * 1024,
    backup_count: int = 5,
) -> logging.Logger:
    """Configure the root application logger.

    Sets up a rotating file handler plus a console handler so engineers can
    see diagnostics both on screen and in persisted log files, which is
    required for troubleshooting long-duration recording sessions.

    Args:
        log_dir: Directory where log files are written. Created if missing.
        level: Minimum severity level to record.
        max_bytes: Maximum size of a single log file before rotation.
        backup_count: Number of rotated backup files to retain.

    Returns:
        The configured application logger (``conveylinx_monitor``).
    """
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("conveylinx_monitor")
    logger.setLevel(level)
    logger.handlers.clear()

    formatter = logging.Formatter(LOG_FORMAT)

    file_handler = logging.handlers.RotatingFileHandler(
        log_dir / DEFAULT_LOG_FILE,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    return logger
