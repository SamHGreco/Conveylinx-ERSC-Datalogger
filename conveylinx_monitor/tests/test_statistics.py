"""Tests for reporting.statistics (Phase 10)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conveylinx_monitor.acquisition.data_processor import MotorMeasurement
from conveylinx_monitor.control.command_manager import CommandOutcome, CommandRecord, CommandType
from conveylinx_monitor.control.motor_controller import MotorSide
from conveylinx_monitor.database.database_manager import DatabaseManager
from conveylinx_monitor.reporting.statistics import (
    compute_motor_statistics,
    fetch_samples,
    list_session_motors,
    list_sessions,
)

CONTROLLER_IP = "192.168.202.20"


def _measurement(current_amps: float = 1.9, running: bool = True) -> MotorMeasurement:
    return MotorMeasurement(
        current_amps=current_amps,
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


def test_list_sessions_returns_most_recent_first(db: DatabaseManager) -> None:
    first = db.start_session("First", 500, [(CONTROLLER_IP, MotorSide.LEFT)], datetime(2026, 1, 1, tzinfo=timezone.utc))
    second = db.start_session(
        "Second", 500, [(CONTROLLER_IP, MotorSide.LEFT)], datetime(2026, 1, 2, tzinfo=timezone.utc)
    )
    db.flush()

    sessions = list_sessions(db)
    session_ids = [s.session_id for s in sessions]
    assert session_ids.index(second) < session_ids.index(first)


def test_list_session_motors_returns_selected_motors(db: DatabaseManager) -> None:
    session_id = db.start_session(
        "Test", 500, [(CONTROLLER_IP, MotorSide.LEFT), (CONTROLLER_IP, MotorSide.RIGHT)]
    )
    db.flush()

    motors = list_session_motors(db, session_id)
    assert set(motors) == {(CONTROLLER_IP, MotorSide.LEFT), (CONTROLLER_IP, MotorSide.RIGHT)}


def test_compute_motor_statistics_aggregates_samples(db: DatabaseManager) -> None:
    session_id = db.start_session("Test", 500, [(CONTROLLER_IP, MotorSide.LEFT)])
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for i, current in enumerate((1.0, 2.0, 3.0)):
        db.record_sample(
            session_id, CONTROLLER_IP, MotorSide.LEFT, _measurement(current_amps=current), 400, 24.0,
            base + timedelta(seconds=i),
        )
    db.flush()

    stats = compute_motor_statistics(db, session_id, CONTROLLER_IP, MotorSide.LEFT)
    assert stats.sample_count == 3
    assert stats.running_sample_count == 3
    assert stats.current_min_amps == pytest.approx(1.0)
    assert stats.current_max_amps == pytest.approx(3.0)
    assert stats.current_avg_amps == pytest.approx(2.0)


def test_compute_motor_statistics_counts_fault_activations(db: DatabaseManager) -> None:
    session_id = db.start_session("Test", 500, [(CONTROLLER_IP, MotorSide.LEFT)])
    timestamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    db.record_fault_event(session_id, CONTROLLER_IP, MotorSide.LEFT, "over_current", True, timestamp)
    db.record_fault_event(
        session_id, CONTROLLER_IP, MotorSide.LEFT, "over_current", False, timestamp + timedelta(seconds=1)
    )
    db.record_fault_event(
        session_id, CONTROLLER_IP, MotorSide.LEFT, "stalled", True, timestamp + timedelta(seconds=2)
    )
    db.flush()

    stats = compute_motor_statistics(db, session_id, CONTROLLER_IP, MotorSide.LEFT)
    # Only "active" (activation) rows are counted, not recoveries.
    assert stats.fault_activation_count == 2


def test_compute_motor_statistics_counts_command_outcomes(db: DatabaseManager) -> None:
    session_id = db.start_session("Test", 500, [(CONTROLLER_IP, MotorSide.LEFT)])
    timestamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    accepted = CommandRecord(timestamp, CONTROLLER_IP, MotorSide.LEFT, CommandType.START, None, None, CommandOutcome.ACCEPTED)
    blocked = CommandRecord(timestamp, CONTROLLER_IP, MotorSide.LEFT, CommandType.STOP, None, None, CommandOutcome.BLOCKED)
    db.record_command(session_id, CONTROLLER_IP, accepted)
    db.record_command(session_id, CONTROLLER_IP, blocked)
    db.flush()

    stats = compute_motor_statistics(db, session_id, CONTROLLER_IP, MotorSide.LEFT)
    assert stats.command_outcome_counts == {"accepted": 1, "blocked": 1}


def test_compute_motor_statistics_handles_no_samples(db: DatabaseManager) -> None:
    session_id = db.start_session("Empty", 500, [(CONTROLLER_IP, MotorSide.LEFT)])
    db.flush()

    stats = compute_motor_statistics(db, session_id, CONTROLLER_IP, MotorSide.LEFT)
    assert stats.sample_count == 0
    assert stats.current_min_amps is None
    assert stats.fault_activation_count == 0
    assert stats.command_outcome_counts == {}


def test_fetch_samples_returns_all_when_under_max_points(db: DatabaseManager) -> None:
    session_id = db.start_session("Test", 500, [(CONTROLLER_IP, MotorSide.LEFT)])
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for i in range(10):
        db.record_sample(
            session_id, CONTROLLER_IP, MotorSide.LEFT, _measurement(), 400, 24.0, base + timedelta(seconds=i)
        )
    db.flush()

    rows = fetch_samples(db, session_id, CONTROLLER_IP, MotorSide.LEFT, max_points=100)
    assert len(rows) == 10


def test_fetch_samples_downsamples_when_over_max_points(db: DatabaseManager) -> None:
    session_id = db.start_session("Test", 500, [(CONTROLLER_IP, MotorSide.LEFT)])
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for i in range(1000):
        db.record_sample(
            session_id, CONTROLLER_IP, MotorSide.LEFT, _measurement(), 400, 24.0, base + timedelta(seconds=i)
        )
    db.flush()

    rows = fetch_samples(db, session_id, CONTROLLER_IP, MotorSide.LEFT, max_points=100)
    assert 0 < len(rows) <= 150
    # Still in chronological order.
    timestamps = [row["timestamp"] for row in rows]
    assert timestamps == sorted(timestamps)
