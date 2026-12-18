"""Tests for control.command_manager (Phase 4).

Uses the simulated controller so no real hardware is involved.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pytest

from conveylinx_monitor.acquisition.data_processor import ControllerSnapshot, MotorMeasurement
from conveylinx_monitor.communication.modbus_client import ModbusClient
from conveylinx_monitor.communication.simulated_controller import SimulatedController
from conveylinx_monitor.control.command_manager import CommandManager, CommandOutcome, CommandType
from conveylinx_monitor.control.motor_controller import BrakeMethod, Direction, MotorController, MotorSide, SpeedControlMethod


def _motor(running: bool = False, faults: frozenset[str] = frozenset()) -> MotorMeasurement:
    return MotorMeasurement(
        current_amps=0.0,
        frequency_hz=300 if running else 0,
        temperature_calculated_c=0,
        temperature_sensor_c=0,
        running=running,
        rotation_status="running_cw" if running else "stopped_braking",
        digital_mode=False,
        faults=faults,
        raw_status_word=0,
    )


def _snapshot(left_running: bool = False, timestamp: datetime | None = None) -> ControllerSnapshot:
    return ControllerSnapshot(
        timestamp=timestamp or datetime.now(timezone.utc),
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
    # hardware_commands_enabled=True is safe here: this always targets the
    # simulated controller fixture, never real hardware.
    mgr = CommandManager("127.0.0.1", left, right, hardware_commands_enabled=True)
    mgr.set_connected(True)
    mgr.update_snapshot(_snapshot())
    return mgr


def test_start_is_accepted_and_written(manager: CommandManager) -> None:
    record = manager.request_start(MotorSide.LEFT)
    assert record.outcome is CommandOutcome.ACCEPTED
    assert record.command_type is CommandType.START
    assert manager.history == [record]


def test_start_becomes_achieved_once_snapshot_confirms_running(manager: CommandManager) -> None:
    manager.request_start(MotorSide.LEFT)
    manager.update_snapshot(_snapshot(left_running=True))
    record = manager.history[-1]
    assert record.command_type is CommandType.START
    assert record.outcome is CommandOutcome.ACHIEVED


def test_start_times_out_if_never_confirmed(manager: CommandManager) -> None:
    manager.achievement_timeout = timedelta(seconds=1)
    manager.request_start(MotorSide.LEFT)
    late = datetime.now(timezone.utc) + timedelta(seconds=5)
    manager.update_snapshot(_snapshot(left_running=False, timestamp=late))
    record = manager.history[-1]
    assert record.outcome is CommandOutcome.TIMED_OUT


def test_duplicate_start_is_blocked(manager: CommandManager) -> None:
    manager.request_start(MotorSide.LEFT)
    second = manager.request_start(MotorSide.LEFT)
    assert second.outcome is CommandOutcome.BLOCKED
    assert "already commanded running" in second.details


def test_start_blocked_when_not_connected(manager: CommandManager) -> None:
    manager.set_connected(False)
    record = manager.request_start(MotorSide.LEFT)
    assert record.outcome is CommandOutcome.BLOCKED


def test_hardware_commands_blocked_by_default(client: ModbusClient) -> None:
    left = MotorController(client, MotorSide.LEFT)
    right = MotorController(client, MotorSide.RIGHT)
    mgr = CommandManager("127.0.0.1", left, right, hardware_commands_enabled=False)
    mgr.set_connected(True)
    mgr.update_snapshot(_snapshot())

    record = mgr.request_start(MotorSide.LEFT)
    assert record.outcome is CommandOutcome.BLOCKED
    assert "hardware command transmission is disabled" in record.details
    # Nothing should have been written to the controller.
    assert left.commanded.running is False


def test_simulation_mode_can_no_longer_be_passed_to_command_manager(client: ModbusClient) -> None:
    # Regression guard for the fixed safety-gate bug: simulation_mode used
    # to bypass hardware_commands_enabled entirely (and defaulted to True,
    # so it was an accidental default-on bypass). The parameter is removed
    # outright so any remaining caller still trying to use it fails loudly
    # at the call site instead of silently permitting writes.
    left = MotorController(client, MotorSide.LEFT)
    right = MotorController(client, MotorSide.RIGHT)
    with pytest.raises(TypeError):
        CommandManager("127.0.0.1", left, right, simulation_mode=True)  # type: ignore[call-arg]


def test_hardware_commands_allowed_when_explicitly_enabled(client: ModbusClient) -> None:
    left = MotorController(client, MotorSide.LEFT)
    right = MotorController(client, MotorSide.RIGHT)
    mgr = CommandManager("127.0.0.1", left, right, hardware_commands_enabled=True)
    mgr.set_connected(True)
    mgr.update_snapshot(_snapshot())

    record = mgr.request_start(MotorSide.LEFT)
    assert record.outcome is CommandOutcome.ACCEPTED


def test_direction_and_speed_commands_stay_accepted_not_auto_achieved(manager: CommandManager) -> None:
    direction_record = manager.request_direction(MotorSide.LEFT, Direction.REVERSE)
    assert direction_record.outcome is CommandOutcome.ACCEPTED

    speed_record = manager.request_speed(MotorSide.LEFT, 500)
    assert speed_record.outcome is CommandOutcome.ACCEPTED

    # Further snapshots must not retroactively escalate these.
    manager.update_snapshot(_snapshot(left_running=False))
    assert direction_record.outcome is CommandOutcome.ACCEPTED
    assert speed_record.outcome is CommandOutcome.ACCEPTED


def test_brake_method_command_is_accepted(manager: CommandManager) -> None:
    record = manager.request_brake_method(MotorSide.LEFT, BrakeMethod.FREE_COAST)
    assert record.outcome is CommandOutcome.ACCEPTED
    assert record.command_type is CommandType.SET_BRAKE_METHOD


def test_duplicate_brake_method_is_blocked(manager: CommandManager) -> None:
    manager.request_brake_method(MotorSide.LEFT, BrakeMethod.STANDARD)
    second = manager.request_brake_method(MotorSide.LEFT, BrakeMethod.STANDARD)
    assert second.outcome is CommandOutcome.BLOCKED


def test_speed_control_method_command_is_accepted_when_stopped(manager: CommandManager) -> None:
    record = manager.request_speed_control_method(MotorSide.LEFT, SpeedControlMethod.CLOSED_LOOP)
    assert record.outcome is CommandOutcome.ACCEPTED


def test_speed_control_method_blocked_while_running(manager: CommandManager) -> None:
    manager.request_start(MotorSide.LEFT)
    record = manager.request_speed_control_method(MotorSide.LEFT, SpeedControlMethod.CLOSED_LOOP)
    assert record.outcome is CommandOutcome.BLOCKED


def test_acceleration_and_deceleration_commands_are_accepted(manager: CommandManager) -> None:
    accel_record = manager.request_acceleration(MotorSide.LEFT, 900)
    assert accel_record.outcome is CommandOutcome.ACCEPTED

    decel_record = manager.request_deceleration(MotorSide.LEFT, 500)
    assert decel_record.outcome is CommandOutcome.ACCEPTED


def test_acceleration_rejects_out_of_range(manager: CommandManager) -> None:
    record = manager.request_acceleration(MotorSide.LEFT, 10)
    assert record.outcome is CommandOutcome.BLOCKED


def test_failed_write_is_recorded() -> None:
    # Point at a port nothing is listening on so the write fails at the
    # transport level, independent of any other test's simulated server.
    unreachable_client = ModbusClient("127.0.0.1", port=1, timeout=0.5)
    left = MotorController(unreachable_client, MotorSide.LEFT)
    right = MotorController(unreachable_client, MotorSide.RIGHT)
    mgr = CommandManager("127.0.0.1", left, right, hardware_commands_enabled=True)
    mgr.set_connected(True)
    mgr.update_snapshot(_snapshot())

    record = mgr.request_start(MotorSide.LEFT)
    assert record.outcome is CommandOutcome.FAILED


def test_blocked_and_failed_commands_are_still_logged(manager: CommandManager) -> None:
    manager.set_connected(False)
    manager.request_start(MotorSide.LEFT)
    assert len(manager.history) == 1
    assert manager.history[0].outcome is CommandOutcome.BLOCKED
