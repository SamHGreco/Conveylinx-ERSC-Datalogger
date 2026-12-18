"""Tests for database.database_manager (Phase 6)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conveylinx_monitor.acquisition.data_processor import MotorMeasurement
from conveylinx_monitor.control.command_manager import CommandOutcome, CommandRecord, CommandType
from conveylinx_monitor.control.motor_controller import MotorSide
from conveylinx_monitor.database.database_manager import DatabaseManager


def _measurement(running: bool = True) -> MotorMeasurement:
    return MotorMeasurement(
        current_amps=1.9,
        frequency_hz=300,
        temperature_calculated_c=42,
        temperature_sensor_c=39,
        running=running,
        rotation_status="running_cw" if running else "stopped_braking",
        digital_mode=False,
        faults=frozenset(),
        raw_status_word=0,
    )


@pytest.fixture
def db(tmp_path: Path):
    manager = DatabaseManager(tmp_path / "test.db")
    try:
        yield manager
    finally:
        manager.close()


def test_schema_is_created(db: DatabaseManager) -> None:
    db.flush()
    tables = {row["name"] for row in db.query("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {
        "controllers",
        "motors",
        "recording_sessions",
        "session_motor_selections",
        "measurement_samples",
        "motor_commands",
        "motor_status_events",
        "fault_events",
        "communication_events",
    } <= tables


def test_wal_mode_enabled(db: DatabaseManager) -> None:
    db.flush()
    rows = db.query("PRAGMA journal_mode")
    assert rows[0][0].lower() == "wal"


def test_start_and_end_session_round_trip(db: DatabaseManager) -> None:
    session_id = db.start_session("Endurance test", 500, [("192.168.1.10", MotorSide.LEFT)])
    db.end_session(session_id, datetime(2026, 1, 1, tzinfo=timezone.utc))
    db.flush()

    rows = db.query("SELECT * FROM recording_sessions WHERE session_id = ?", (session_id,))
    assert len(rows) == 1
    assert rows[0]["test_name"] == "Endurance test"
    assert rows[0]["end_timestamp"] is not None

    selections = db.query("SELECT * FROM session_motor_selections WHERE session_id = ?", (session_id,))
    assert len(selections) == 1
    assert selections[0]["side"] == "left"


def test_record_sample_persists_engineering_units(db: DatabaseManager) -> None:
    session_id = db.start_session("Test", 500, [("192.168.1.10", MotorSide.LEFT)])
    timestamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    db.record_sample(session_id, "192.168.1.10", MotorSide.LEFT, _measurement(), 400, 23.5, timestamp)
    db.flush()

    rows = db.query("SELECT * FROM measurement_samples WHERE session_id = ?", (session_id,))
    assert len(rows) == 1
    assert rows[0]["current_amps"] == pytest.approx(1.9)
    assert rows[0]["commanded_speed_reference"] == 400
    assert rows[0]["running"] == 1


def test_record_command_persists(db: DatabaseManager) -> None:
    session_id = db.start_session("Test", 500, [("192.168.1.10", MotorSide.LEFT)])
    record = CommandRecord(
        timestamp=datetime.now(timezone.utc),
        controller_ip="192.168.1.10",
        side=MotorSide.LEFT,
        command_type=CommandType.START,
        requested_value=True,
        previous_value=False,
        outcome=CommandOutcome.ACCEPTED,
        details="",
    )
    db.record_command(session_id, "192.168.1.10", record)
    db.flush()

    rows = db.query("SELECT * FROM motor_commands WHERE session_id = ?", (session_id,))
    assert len(rows) == 1
    assert rows[0]["command_type"] == "start"
    assert rows[0]["outcome"] == "accepted"


def test_record_fault_and_status_events(db: DatabaseManager) -> None:
    session_id = db.start_session("Test", 500, [("192.168.1.10", MotorSide.LEFT)])
    timestamp = datetime.now(timezone.utc)
    db.record_status_event(session_id, "192.168.1.10", MotorSide.LEFT, "running_cw", timestamp)
    db.record_fault_event(session_id, "192.168.1.10", MotorSide.LEFT, "over_current", True, timestamp)
    db.record_fault_event(
        session_id, "192.168.1.10", MotorSide.LEFT, "over_current", False, timestamp + timedelta(seconds=5)
    )
    db.flush()

    status_rows = db.query("SELECT * FROM motor_status_events WHERE session_id = ?", (session_id,))
    assert len(status_rows) == 1

    fault_rows = db.query(
        "SELECT * FROM fault_events WHERE session_id = ? ORDER BY timestamp", (session_id,)
    )
    assert len(fault_rows) == 2
    assert fault_rows[0]["active"] == 1
    assert fault_rows[1]["active"] == 0


def test_record_communication_event(db: DatabaseManager) -> None:
    session_id = db.start_session("Test", 500, [("192.168.1.10", MotorSide.LEFT)])
    db.record_communication_event(session_id, "192.168.1.10", False, datetime.now(timezone.utc))
    db.flush()

    rows = db.query("SELECT * FROM communication_events WHERE session_id = ?", (session_id,))
    assert len(rows) == 1
    assert rows[0]["connected"] == 0


def test_upsert_controller_and_motor(db: DatabaseManager) -> None:
    db.upsert_controller("192.168.1.10", "Zone 1")
    db.upsert_motor("192.168.1.10", MotorSide.LEFT, "Infeed")
    db.upsert_controller("192.168.1.10", "Zone 1 Renamed")
    db.flush()

    controllers = db.query("SELECT * FROM controllers")
    assert len(controllers) == 1
    assert controllers[0]["name"] == "Zone 1 Renamed"

    motors = db.query("SELECT * FROM motors")
    assert len(motors) == 1
    assert motors[0]["name"] == "Infeed"


def test_batched_writes_flush_before_query(tmp_path: Path) -> None:
    manager = DatabaseManager(tmp_path / "batch.db", batch_size=1000, flush_interval_s=60)
    try:
        session_id = manager.start_session("Test", 500, [("192.168.1.10", MotorSide.LEFT)])
        for _ in range(10):
            manager.record_sample(
                session_id, "192.168.1.10", MotorSide.LEFT, _measurement(), 400, 23.5, datetime.now(timezone.utc)
            )
        manager.flush()
        rows = manager.query("SELECT COUNT(*) AS n FROM measurement_samples WHERE session_id = ?", (session_id,))
        assert rows[0]["n"] == 10
    finally:
        manager.close()


def test_close_flushes_pending_writes(tmp_path: Path) -> None:
    db_path = tmp_path / "close_test.db"
    manager = DatabaseManager(db_path, batch_size=1000, flush_interval_s=60)
    session_id = manager.start_session("Test", 500, [("192.168.1.10", MotorSide.LEFT)])
    manager.record_sample(
        session_id, "192.168.1.10", MotorSide.LEFT, _measurement(), 400, 23.5, datetime.now(timezone.utc)
    )
    manager.close()

    conn = sqlite3.connect(str(db_path))
    try:
        count = conn.execute("SELECT COUNT(*) FROM measurement_samples").fetchone()[0]
        assert count == 1
    finally:
        conn.close()


def test_is_disk_space_low_reflects_real_disk(db: DatabaseManager) -> None:
    # Just confirm this runs and returns a bool; cannot reliably force a
    # low-disk-space condition in a test environment.
    assert isinstance(db.is_disk_space_low(), bool)
    assert db.free_disk_bytes() > 0
