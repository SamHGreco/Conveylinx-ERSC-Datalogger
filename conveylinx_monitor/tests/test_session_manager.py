"""Tests for database.session_manager (Phase 6).

Uses the simulated controller so no real hardware is involved.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from conveylinx_monitor.communication.register_map import INPUT_ASSEMBLY
from conveylinx_monitor.communication.simulated_controller import SimulatedController
from conveylinx_monitor.control.motor_controller import MotorSide
from conveylinx_monitor.database.database_manager import DatabaseManager
from conveylinx_monitor.database.session_manager import SessionManager
from conveylinx_monitor.gui.controller_session import ControllerSessionRegistry
from conveylinx_monitor.utilities.configuration import ApplicationConfig, ControllerConfig

SIGNAL_TIMEOUT_MS = 5000


@pytest.fixture
def simulated_controller() -> Iterator[SimulatedController]:
    controller = SimulatedController()
    controller.set_register(
        INPUT_ASSEMBLY.base_offset + INPUT_ASSEMBLY.register("left_motor_status").offset,
        0b10,  # running_cw
    )
    controller.start()
    try:
        yield controller
    finally:
        controller.stop()


@pytest.fixture
def db(tmp_path: Path) -> Iterator[DatabaseManager]:
    manager = DatabaseManager(tmp_path / "session.db")
    try:
        yield manager
    finally:
        manager.close()


@pytest.fixture
def registry(simulated_controller: SimulatedController) -> Iterator[ControllerSessionRegistry]:
    app_config = ApplicationConfig(hardware_commands_enabled=True, polling_interval_ms=100)
    reg = ControllerSessionRegistry(app_config)
    try:
        yield reg
    finally:
        reg.shutdown()


@pytest.fixture
def controller_config(simulated_controller: SimulatedController) -> ControllerConfig:
    return ControllerConfig(
        ip_address=simulated_controller.host,
        port=simulated_controller.port,
        name="Test Controller",
        operating_mode="PLC I/O",
    )


def _connect(qtbot: QtBot, registry: ControllerSessionRegistry, controller_config: ControllerConfig):
    session = registry.add(controller_config)
    with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
        assert session.start()
    with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
        pass
    return session


def test_no_samples_recorded_before_start_session(
    qtbot: QtBot, db: DatabaseManager, registry: ControllerSessionRegistry, controller_config: ControllerConfig
) -> None:
    session_manager = SessionManager(db, registry)
    session = _connect(qtbot, registry, controller_config)

    with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
        pass
    db.flush()

    rows = db.query("SELECT COUNT(*) AS n FROM measurement_samples")
    assert rows[0]["n"] == 0
    assert session_manager.is_recording is False


def test_samples_recorded_only_for_selected_motors(
    qtbot: QtBot,
    db: DatabaseManager,
    registry: ControllerSessionRegistry,
    controller_config: ControllerConfig,
) -> None:
    session_manager = SessionManager(db, registry)
    session = _connect(qtbot, registry, controller_config)

    session_id = session_manager.start_session(
        "Endurance run", [(controller_config.ip_address, MotorSide.LEFT)], sampling_interval_ms=100
    )
    assert session_manager.is_recording is True

    with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
        pass
    db.flush()

    left_rows = db.query(
        "SELECT * FROM measurement_samples WHERE session_id = ? AND side = 'left'", (session_id,)
    )
    right_rows = db.query(
        "SELECT * FROM measurement_samples WHERE session_id = ? AND side = 'right'", (session_id,)
    )
    assert len(left_rows) >= 1
    assert len(right_rows) == 0
    assert left_rows[0]["running"] == 1


def test_stop_session_sets_end_timestamp_and_halts_recording(
    qtbot: QtBot,
    db: DatabaseManager,
    registry: ControllerSessionRegistry,
    controller_config: ControllerConfig,
) -> None:
    session_manager = SessionManager(db, registry)
    session = _connect(qtbot, registry, controller_config)

    session_id = session_manager.start_session(
        "Short run", [(controller_config.ip_address, MotorSide.LEFT)], sampling_interval_ms=100
    )
    with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
        pass

    session_manager.stop_session()
    assert session_manager.is_recording is False
    db.flush()

    rows = db.query("SELECT * FROM recording_sessions WHERE session_id = ?", (session_id,))
    assert rows[0]["end_timestamp"] is not None

    count_before = db.query(
        "SELECT COUNT(*) AS n FROM measurement_samples WHERE session_id = ?", (session_id,)
    )[0]["n"]

    with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
        pass
    db.flush()

    count_after = db.query(
        "SELECT COUNT(*) AS n FROM measurement_samples WHERE session_id = ?", (session_id,)
    )[0]["n"]
    assert count_after == count_before


def test_starting_a_second_session_while_active_raises(
    qtbot: QtBot,
    db: DatabaseManager,
    registry: ControllerSessionRegistry,
    controller_config: ControllerConfig,
) -> None:
    session_manager = SessionManager(db, registry)
    _connect(qtbot, registry, controller_config)
    session_manager.start_session("First", [(controller_config.ip_address, MotorSide.LEFT)], 100)

    with pytest.raises(RuntimeError):
        session_manager.start_session("Second", [(controller_config.ip_address, MotorSide.LEFT)], 100)


def test_status_event_recorded_only_on_change(
    qtbot: QtBot,
    db: DatabaseManager,
    registry: ControllerSessionRegistry,
    controller_config: ControllerConfig,
    simulated_controller: SimulatedController,
) -> None:
    session_manager = SessionManager(db, registry)
    session = _connect(qtbot, registry, controller_config)
    session_id = session_manager.start_session(
        "Status test", [(controller_config.ip_address, MotorSide.LEFT)], 100
    )

    # Let several identical snapshots arrive (status never changes).
    with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
        pass
    with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
        pass
    db.flush()

    status_rows = db.query(
        "SELECT * FROM motor_status_events WHERE session_id = ? AND side = 'left'", (session_id,)
    )
    # Exactly one event: the initial transition into "running_cw".
    assert len(status_rows) == 1


def test_command_recorded_during_session(
    qtbot: QtBot,
    db: DatabaseManager,
    registry: ControllerSessionRegistry,
    controller_config: ControllerConfig,
) -> None:
    session_manager = SessionManager(db, registry)
    session = _connect(qtbot, registry, controller_config)
    session_id = session_manager.start_session(
        "Command test", [(controller_config.ip_address, MotorSide.LEFT)], 100
    )

    session.command_manager.request_speed(MotorSide.LEFT, 400)
    db.flush()

    rows = db.query("SELECT * FROM motor_commands WHERE session_id = ?", (session_id,))
    assert len(rows) == 1
    assert rows[0]["command_type"] == "set_speed"
