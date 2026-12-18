"""Tests for gui.motor_control.MotorControlPanel/View (Phase 4 extension).

Uses the simulated controller so no real hardware is involved.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timezone

import pytest
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from conveylinx_monitor.acquisition.data_processor import ControllerSnapshot, MotorMeasurement
from conveylinx_monitor.communication.modbus_client import ModbusClient
from conveylinx_monitor.communication.simulated_controller import SimulatedController
from conveylinx_monitor.control.command_manager import CommandManager, CommandOutcome
from conveylinx_monitor.control.motor_controller import BrakeMethod, MotorController, MotorSide, SpeedControlMethod
from conveylinx_monitor.gui.motor_control import MotorControlPanel

LEFT_CLICK = Qt.MouseButton.LeftButton


def _motor(running: bool = False) -> MotorMeasurement:
    return MotorMeasurement(
        current_amps=0.0,
        frequency_hz=300 if running else 0,
        temperature_calculated_c=0,
        temperature_sensor_c=0,
        running=running,
        rotation_status="running_cw" if running else "stopped_braking",
        digital_mode=False,
        faults=frozenset(),
        raw_status_word=0,
    )


def _snapshot(left_running: bool = False) -> ControllerSnapshot:
    return ControllerSnapshot(
        timestamp=datetime.now(timezone.utc),
        module_voltage_volts=24.0,
        convey_stop_active=False,
        convey_stop_reasons=frozenset(),
        left_motor=_motor(running=left_running),
        right_motor=_motor(),
        raw_registers=(0,) * 23,
    )


@pytest.fixture
def simulated_controller() -> Iterator[SimulatedController]:
    controller = SimulatedController()
    controller.start()
    try:
        yield controller
    finally:
        controller.stop()


@pytest.fixture
def client(simulated_controller: SimulatedController) -> Iterator[ModbusClient]:
    c = ModbusClient(simulated_controller.host, simulated_controller.port, timeout=2.0)
    assert c.connect()
    try:
        yield c
    finally:
        c.close()


@pytest.fixture
def manager(client: ModbusClient) -> CommandManager:
    left = MotorController(client, MotorSide.LEFT)
    right = MotorController(client, MotorSide.RIGHT)
    mgr = CommandManager("127.0.0.1", left, right, hardware_commands_enabled=True)
    mgr.set_connected(True)
    mgr.update_snapshot(_snapshot())
    return mgr


@pytest.fixture
def panel(qtbot: QtBot, manager: CommandManager) -> MotorControlPanel:
    widget = MotorControlPanel(manager, MotorSide.LEFT, "Test Motor")
    qtbot.addWidget(widget)
    return widget


def test_commands_disabled_until_connected_and_enabled(panel: MotorControlPanel) -> None:
    assert panel.start_button.isEnabled() is False
    assert panel.enable_checkbox.isEnabled() is False


def test_stop_button_not_gated_by_enable_checkbox(panel: MotorControlPanel) -> None:
    panel.set_connected(True)
    # Enable Control left unchecked.
    assert panel.stop_button.isEnabled() is True
    assert panel.start_button.isEnabled() is False


def test_start_button_issues_command_once_enabled(
    qtbot: QtBot, panel: MotorControlPanel, manager: CommandManager
) -> None:
    panel.set_connected(True)
    panel.enable_checkbox.setChecked(True)
    assert panel.start_button.isEnabled() is True

    qtbot.mouseClick(panel.start_button, LEFT_CLICK)

    assert len(manager.history) == 1
    assert manager.history[0].outcome is CommandOutcome.ACCEPTED
    assert "start -> accepted" in panel.last_command_label.text()


def test_apply_speed_sends_spinbox_value(qtbot: QtBot, panel: MotorControlPanel, manager: CommandManager) -> None:
    panel.set_connected(True)
    panel.enable_checkbox.setChecked(True)
    panel.speed_spinbox.setValue(400)

    qtbot.mouseClick(panel.apply_speed_button, LEFT_CLICK)

    record = manager.history[-1]
    assert record.command_type.value == "set_speed"
    assert record.requested_value == 400
    assert record.outcome is CommandOutcome.ACCEPTED


def test_apply_brake_method_sends_selected_value(
    qtbot: QtBot, panel: MotorControlPanel, manager: CommandManager
) -> None:
    panel.set_connected(True)
    panel.enable_checkbox.setChecked(True)
    index = panel.brake_combo.findData(BrakeMethod.FREE_COAST)
    panel.brake_combo.setCurrentIndex(index)

    qtbot.mouseClick(panel.apply_brake_button, LEFT_CLICK)

    record = manager.history[-1]
    assert record.command_type.value == "set_brake_method"
    assert record.requested_value == BrakeMethod.FREE_COAST.value
    assert record.outcome is CommandOutcome.ACCEPTED


def test_apply_speed_control_method_blocked_while_running(
    qtbot: QtBot, panel: MotorControlPanel, manager: CommandManager
) -> None:
    panel.set_connected(True)
    panel.enable_checkbox.setChecked(True)
    qtbot.mouseClick(panel.start_button, LEFT_CLICK)  # commanded running = True

    index = panel.speed_control_method_combo.findData(SpeedControlMethod.CLOSED_LOOP)
    panel.speed_control_method_combo.setCurrentIndex(index)
    qtbot.mouseClick(panel.apply_speed_control_method_button, LEFT_CLICK)

    record = manager.history[-1]
    assert record.command_type.value == "set_speed_control_method"
    assert record.outcome is CommandOutcome.BLOCKED


def test_apply_acceleration_and_deceleration(
    qtbot: QtBot, panel: MotorControlPanel, manager: CommandManager
) -> None:
    panel.set_connected(True)
    panel.enable_checkbox.setChecked(True)

    panel.acceleration_spinbox.setValue(900)
    qtbot.mouseClick(panel.apply_acceleration_button, LEFT_CLICK)
    assert manager.history[-1].command_type.value == "set_acceleration"
    assert manager.history[-1].outcome is CommandOutcome.ACCEPTED

    panel.deceleration_spinbox.setValue(500)
    qtbot.mouseClick(panel.apply_deceleration_button, LEFT_CLICK)
    assert manager.history[-1].command_type.value == "set_deceleration"
    assert manager.history[-1].outcome is CommandOutcome.ACCEPTED


def test_direction_reverts_when_blocked(qtbot: QtBot, panel: MotorControlPanel, manager: CommandManager) -> None:
    panel.set_connected(True)
    panel.enable_checkbox.setChecked(True)
    qtbot.mouseClick(panel.start_button, LEFT_CLICK)  # now running

    qtbot.mouseClick(panel.reverse_button, LEFT_CLICK)  # blocked: must stop first

    assert manager.history[-1].outcome is CommandOutcome.BLOCKED
    assert panel.forward_button.isChecked() is True
    assert panel.reverse_button.isChecked() is False


def test_update_measurement_shows_faults(panel: MotorControlPanel) -> None:
    measurement = MotorMeasurement(
        current_amps=1.0,
        frequency_hz=0,
        temperature_calculated_c=0,
        temperature_sensor_c=0,
        running=False,
        rotation_status="stopped_braking",
        digital_mode=False,
        faults=frozenset({"stalled"}),
        raw_status_word=0,
    )
    panel.update_measurement(measurement)
    assert "stalled" in panel.fault_label.text()
