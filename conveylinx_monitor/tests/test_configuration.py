"""Tests for utilities.configuration (Phase 1)."""

from __future__ import annotations

from pathlib import Path

from conveylinx_monitor.utilities.configuration import (
    ApplicationConfig,
    ControllerConfig,
)


def test_default_config_has_safe_defaults() -> None:
    config = ApplicationConfig()
    assert config.polling_interval_ms == 500
    assert config.simulation_mode is True
    assert config.hardware_commands_enabled is False
    assert config.controllers == []


def test_save_and_load_round_trip(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    original = ApplicationConfig(
        polling_interval_ms=250,
        database_path=tmp_path / "test.db",
        controllers=[
            ControllerConfig(ip_address="192.168.1.10", name="Zone 1", operating_mode="PLC I/O"),
        ],
    )

    original.save(config_path)
    loaded = ApplicationConfig.load(config_path)

    assert loaded.polling_interval_ms == 250
    assert loaded.database_path == original.database_path
    assert len(loaded.controllers) == 1
    assert loaded.controllers[0].ip_address == "192.168.1.10"
    assert loaded.controllers[0].operating_mode == "PLC I/O"


def test_load_missing_file_returns_defaults(tmp_path: Path) -> None:
    missing_path = tmp_path / "does_not_exist.json"
    loaded = ApplicationConfig.load(missing_path)
    assert loaded == ApplicationConfig()
