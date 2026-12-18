"""SQLite schema and row shapes for recorded test data.

Tables (spec section 9): controllers, motors, recording_sessions,
session_motor_selections, measurement_samples, motor_commands,
motor_status_events, fault_events, communication_events.

``side`` columns store :class:`control.motor_controller.MotorSide` values
("left"/"right") as TEXT; ``controller_ip`` is used as the natural key for
controllers rather than a synthetic foreign key, since the application
already keys everything (ControllerConfig, ControllerSession, CommandManager)
by IP address.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS controllers (
    ip_address TEXT PRIMARY KEY,
    name TEXT
);

CREATE TABLE IF NOT EXISTS motors (
    controller_ip TEXT NOT NULL,
    side TEXT NOT NULL,
    name TEXT,
    PRIMARY KEY (controller_ip, side)
);

CREATE TABLE IF NOT EXISTS recording_sessions (
    session_id TEXT PRIMARY KEY,
    test_name TEXT NOT NULL,
    start_timestamp TEXT NOT NULL,
    end_timestamp TEXT,
    sampling_interval_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS session_motor_selections (
    session_id TEXT NOT NULL,
    controller_ip TEXT NOT NULL,
    side TEXT NOT NULL,
    PRIMARY KEY (session_id, controller_ip, side)
);

CREATE TABLE IF NOT EXISTS measurement_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    controller_ip TEXT NOT NULL,
    side TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    current_amps REAL,
    frequency_hz REAL,
    commanded_speed_reference INTEGER,
    temperature_calculated_c REAL,
    temperature_sensor_c REAL,
    module_voltage_volts REAL,
    running INTEGER,
    rotation_status TEXT
);
CREATE INDEX IF NOT EXISTS idx_measurement_samples_session
    ON measurement_samples (session_id, controller_ip, side, timestamp);

CREATE TABLE IF NOT EXISTS motor_commands (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT,
    controller_ip TEXT NOT NULL,
    side TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    command_type TEXT NOT NULL,
    requested_value TEXT,
    previous_value TEXT,
    outcome TEXT NOT NULL,
    details TEXT
);
CREATE INDEX IF NOT EXISTS idx_motor_commands_session
    ON motor_commands (session_id, controller_ip, side, timestamp);

CREATE TABLE IF NOT EXISTS motor_status_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    controller_ip TEXT NOT NULL,
    side TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    rotation_status TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_motor_status_events_session
    ON motor_status_events (session_id, controller_ip, side, timestamp);

CREATE TABLE IF NOT EXISTS fault_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    controller_ip TEXT NOT NULL,
    side TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    fault_name TEXT NOT NULL,
    active INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fault_events_session
    ON fault_events (session_id, controller_ip, side, timestamp);

CREATE TABLE IF NOT EXISTS communication_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    controller_ip TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    connected INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_communication_events_session
    ON communication_events (session_id, controller_ip, timestamp);
"""


@dataclass(frozen=True)
class SessionSummary:
    session_id: str
    test_name: str
    start_timestamp: datetime
    end_timestamp: datetime | None
    sampling_interval_ms: int


@dataclass(frozen=True)
class MeasurementSampleRow:
    timestamp: datetime
    controller_ip: str
    side: str
    current_amps: float | None
    frequency_hz: float | None
    commanded_speed_reference: int | None
    temperature_calculated_c: float | None
    temperature_sensor_c: float | None
    module_voltage_volts: float | None
    running: bool
    rotation_status: str


@dataclass(frozen=True)
class MotorCommandRow:
    timestamp: datetime
    controller_ip: str
    side: str
    command_type: str
    requested_value: str
    previous_value: str
    outcome: str
    details: str


@dataclass(frozen=True)
class FaultEventRow:
    timestamp: datetime
    controller_ip: str
    side: str
    fault_name: str
    active: bool


@dataclass(frozen=True)
class CommunicationEventRow:
    timestamp: datetime
    controller_ip: str
    connected: bool
