"""Tests for gui.dashboard.DashboardTab (Phase 7).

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
from conveylinx_monitor.gui.dashboard import DashboardTab
from conveylinx_monitor.utilities.configuration import ApplicationConfig, ControllerConfig

SIGNAL_TIMEOUT_MS = 5000


@pytest.fixture
def simulated_controller() -> Iterator[SimulatedController]:
    controller = SimulatedController()
    controller.set_register(
        INPUT_ASSEMBLY.base_offset + INPUT_ASSEMBLY.register("left_motor_current").offset,
        1900,
    )
    controller.start()
    try:
        yield controller
    finally:
        controller.stop()


@pytest.fixture
def db(tmp_path: Path) -> Iterator[DatabaseManager]:
    manager = DatabaseManager(tmp_path / "dashboard.db")
    try:
        yield manager
    finally:
        manager.close()


@pytest.fixture
def registry() -> Iterator[ControllerSessionRegistry]:
    app_config = ApplicationConfig(hardware_commands_enabled=True, polling_interval_ms=100)
    reg = ControllerSessionRegistry(app_config)
    try:
        yield reg
    finally:
        reg.shutdown()


@pytest.fixture
def session_manager(db: DatabaseManager, registry: ControllerSessionRegistry) -> SessionManager:
    return SessionManager(db, registry)


@pytest.fixture
def dashboard(qtbot: QtBot, registry: ControllerSessionRegistry, session_manager: SessionManager) -> DashboardTab:
    widget = DashboardTab(registry, session_manager)
    qtbot.addWidget(widget)
    return widget


def test_connecting_a_controller_adds_two_rows(
    qtbot: QtBot, dashboard: DashboardTab, registry: ControllerSessionRegistry, simulated_controller: SimulatedController
) -> None:
    controller_config = ControllerConfig(
        ip_address=simulated_controller.host, port=simulated_controller.port, operating_mode="PLC I/O"
    )
    session = registry.add(controller_config)
    with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
        assert session.start()

    assert dashboard.table.rowCount() == 2
    assert dashboard.selection_list.count() == 2


def test_snapshot_updates_table_values(
    qtbot: QtBot, dashboard: DashboardTab, registry: ControllerSessionRegistry, simulated_controller: SimulatedController
) -> None:
    controller_config = ControllerConfig(
        ip_address=simulated_controller.host, port=simulated_controller.port, operating_mode="PLC I/O"
    )
    session = registry.add(controller_config)
    with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
        assert session.start()
    with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
        pass

    row = dashboard._row_index[(simulated_controller.host, MotorSide.LEFT)]  # noqa: SLF001
    assert dashboard.table.item(row, 2).text() == "1.90"


def test_disconnecting_removes_rows(
    qtbot: QtBot, dashboard: DashboardTab, registry: ControllerSessionRegistry, simulated_controller: SimulatedController
) -> None:
    controller_config = ControllerConfig(
        ip_address=simulated_controller.host, port=simulated_controller.port, operating_mode="PLC I/O"
    )
    session = registry.add(controller_config)
    with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
        assert session.start()
    assert dashboard.table.rowCount() == 2

    registry.remove(controller_config.ip_address)
    assert dashboard.table.rowCount() == 0
    assert dashboard.selection_list.count() == 0


def test_start_recording_requires_a_selection(dashboard: DashboardTab) -> None:
    dashboard.test_name_edit.setText("My Test")
    dashboard._on_start_recording_clicked()  # noqa: SLF001
    assert dashboard.session_manager.is_recording is False
    assert "Select at least one motor" in dashboard.recording_status_label.text()


def test_start_and_stop_recording_updates_controls(
    qtbot: QtBot, dashboard: DashboardTab, registry: ControllerSessionRegistry, simulated_controller: SimulatedController
) -> None:
    controller_config = ControllerConfig(
        ip_address=simulated_controller.host, port=simulated_controller.port, operating_mode="PLC I/O"
    )
    session = registry.add(controller_config)
    with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
        assert session.start()

    dashboard.test_name_edit.setText("My Test")
    dashboard.selection_list.item(0).setSelected(True)
    dashboard._on_start_recording_clicked()  # noqa: SLF001

    assert dashboard.session_manager.is_recording is True
    assert dashboard.start_recording_button.isEnabled() is False
    assert dashboard.stop_recording_button.isEnabled() is True

    dashboard._on_stop_recording_clicked()  # noqa: SLF001
    assert dashboard.session_manager.is_recording is False
    assert dashboard.start_recording_button.isEnabled() is True
    assert dashboard.stop_recording_button.isEnabled() is False
