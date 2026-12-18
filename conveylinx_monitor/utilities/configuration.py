"""Application configuration: defaults, persistence, and controller entries.

This module defines the configuration data structures shared across the
communication, control, acquisition, and GUI layers, plus simple JSON
load/save so settings entered in the Controller Configuration screen persist
between runs.

Hardware motor command transmission defaults to disabled
(``hardware_commands_enabled = False``). This is the **sole** safety gate
in :mod:`control.command_manager`; it must remain False until the
manufacturer's Modbus register definitions and the controller's operating
mode have been verified (Phase 2, done) and controlled testing has been
performed on a safely isolated conveyor (Phase 5). ``simulation_mode`` is
informational only (e.g. GUI banner text) and has no bearing on whether
commands are transmitted — see ``ApplicationConfig.simulation_mode`` below
for why that distinction matters.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

DEFAULT_CONFIG_PATH = Path("config.json")
DEFAULT_POLLING_INTERVAL_MS = 500


@dataclass
class ControllerConfig:
    """Configuration for a single ConveyLinx-ERSC-E controller entry.

    Attributes:
        ip_address: Engineer-entered controller IP address.
        port: Modbus TCP port (default 502).
        name: Friendly display name for the controller.
        operating_mode: Controller operating mode as reported/configured on
            the hardware (e.g. "PLC I/O"). This is informational/reference
            only; the application does not change it automatically.
            Defaults to "" (unknown), which blocks all motor commands via
            CommandValidator until explicitly set to "PLC I/O" here.
        enabled: Whether this controller should be connected/polled.
        left_motor_name / right_motor_name: Engineer-assigned display names
            for each motor port (spec 3: "Allow engineers to assign custom
            names to individual motors").
        left_motor_installed_reversed / right_motor_installed_reversed:
            Per-motor installation orientation — see
            control.motor_controller.MotorController.installed_reversed.
            Must be set per the physical conveyor, not guessed.
    """

    ip_address: str
    port: int = 502
    name: str = ""
    operating_mode: str = ""
    enabled: bool = True
    left_motor_name: str = "Left Motor"
    right_motor_name: str = "Right Motor"
    left_motor_installed_reversed: bool = False
    right_motor_installed_reversed: bool = False


@dataclass
class ApplicationConfig:
    """Top-level application configuration.

    Attributes:
        polling_interval_ms: Default polling interval for all controllers.
        simulation_mode: Informational flag only (e.g. GUI banner text).
            **It does not gate whether motor commands are transmitted** —
            an earlier revision treated it as an alternate bypass for
            ``hardware_commands_enabled``, which was a bug: since this
            flag defaults to True, a controller IP pointed at real
            hardware would still receive real commands with no warning.
            Fixed before any real-hardware testing began (Phase 5).
        hardware_commands_enabled: The sole safety gate for transmitting
            motor commands to a controller, wherever it may be running
            (simulated or real). Must remain False until register
            definitions and operating mode are verified (done, Phase 2)
            and controlled testing has been performed on a safely isolated
            conveyor (Phase 5).
        database_path: Path to the SQLite database file.
        controllers: Configured controller entries.
    """

    polling_interval_ms: int = DEFAULT_POLLING_INTERVAL_MS
    simulation_mode: bool = True
    hardware_commands_enabled: bool = False
    database_path: Path = field(default_factory=lambda: Path("data/conveylinx_monitor.db"))
    controllers: list[ControllerConfig] = field(default_factory=list)

    def save(self, path: Path | str = DEFAULT_CONFIG_PATH) -> None:
        """Persist this configuration to a JSON file."""
        path = Path(path)
        payload = asdict(self)
        payload["database_path"] = str(self.database_path)
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path | str = DEFAULT_CONFIG_PATH) -> "ApplicationConfig":
        """Load configuration from a JSON file, falling back to defaults.

        Returns:
            An ``ApplicationConfig`` populated from ``path`` if it exists,
            otherwise a new instance with default values.
        """
        path = Path(path)
        if not path.exists():
            return cls()

        raw = json.loads(path.read_text(encoding="utf-8"))
        controllers = [ControllerConfig(**c) for c in raw.pop("controllers", [])]
        database_path = Path(raw.pop("database_path", "data/conveylinx_monitor.db"))
        return cls(controllers=controllers, database_path=database_path, **raw)

