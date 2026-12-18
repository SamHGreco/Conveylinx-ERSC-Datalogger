"""Tests for utilities.logging_config (Phase 1)."""

from __future__ import annotations

import logging
from pathlib import Path

from conveylinx_monitor.utilities.logging_config import configure_logging


def test_configure_logging_creates_log_file(tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    logger = configure_logging(log_dir=log_dir, level=logging.DEBUG)

    logger.info("test message")
    for handler in logger.handlers:
        handler.flush()

    log_file = log_dir / "conveylinx_monitor.log"
    assert log_file.exists()
    assert "test message" in log_file.read_text(encoding="utf-8")


def test_configure_logging_is_idempotent(tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    configure_logging(log_dir=log_dir)
    logger = configure_logging(log_dir=log_dir)

    # Reconfiguring must not stack duplicate handlers.
    assert len(logger.handlers) == 2
