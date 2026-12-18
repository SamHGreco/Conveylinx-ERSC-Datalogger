"""Tests for gui.main_window.MainWindow: window-level Stop-All wiring.

Uses the simulated controller so no real hardware is involved.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from pytestqt.qtbot import QtBot

from conveylinx_monitor.communication.simulated_controller import SimulatedController
from conveylinx_monitor.control.command_manager import CommandOutcome
from conveylinx_monitor.control.motor_controller import MotorSide
from conveylinx_monitor.gui.main_window import MainWindow
from conveylinx_monitor.utilities.configuration import ApplicationConfig, ControllerConfig

SIGNAL_TIMEOUT_MS = 5000


@pytest.fixture
def simulated_controller() -> Iterator[SimulatedController]:
    controller = SimulatedController()
    controller.start()
    try:
        yield controller
    finally:
        controller.stop()


@pytest.fixture
def window(qtbot: QtBot, tmp_path) -> Iterator[MainWindow]:
    config = ApplicationConfig(hardware_commands_enabled=True, polling_interval_ms=100, database_path=tmp_path / "test.db")
    win = MainWindow(config=config)
    qtbot.addWidget(win)
    try:
        yield win
    finally:
        win.registry.shutdown()
        win.db.close()


def test_stop_all_button_is_outside_the_tab_widget(window: MainWindow) -> None:
    # The stop button and the QTabWidget must be siblings in the same
    # layout, not the stop button living inside one of the tabs, so it
    # stays visible regardless of which tab is selected.
    central_layout = window.centralWidget().layout()
    assert central_layout.itemAt(0).layout().itemAt(0).widget() is window.stop_all_button


def test_tabs_include_real_dashboard_motor_control_and_controller_configuration(window: MainWindow) -> None:
    tabs = window.centralWidget().layout().itemAt(1).widget()
    titles = [tabs.tabText(i) for i in range(tabs.count())]
    assert titles[0] == "Dashboard"
    assert "Motor Control" in titles
    assert "Controller Configuration" in titles


def test_stop_all_button_stops_a_connected_controllers_motor(
    qtbot: QtBot, window: MainWindow, simulated_controller: SimulatedController
) -> None:
    controller_config = ControllerConfig(
        ip_address=simulated_controller.host,
        port=simulated_controller.port,
        operating_mode="PLC I/O",
    )
    session = window.registry.add(controller_config)
    with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
        assert session.start()
    with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
        pass

    start_record = session.command_manager.request_start(MotorSide.LEFT)
    assert start_record.outcome is CommandOutcome.ACCEPTED

    window.stop_all_button.click()

    left_records = [r for r in session.command_manager.history if r.side == MotorSide.LEFT]
    assert left_records[-1].command_type.value == "stop"
    assert left_records[-1].outcome is CommandOutcome.ACCEPTED
