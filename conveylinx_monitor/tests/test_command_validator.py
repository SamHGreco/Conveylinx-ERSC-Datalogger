"""Tests for control.command_validator (Phase 4). Pure logic, no I/O."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from conveylinx_monitor.acquisition.data_processor import ControllerSnapshot, MotorMeasurement
from conveylinx_monitor.communication.register_map import OperatingMode
from conveylinx_monitor.control.command_validator import CommandContext, CommandValidator
from conveylinx_monitor.control.motor_controller import BrakeMethod, CommandedState, Direction, MotorSide, SpeedControlMethod


def _motor(
    running: bool = False,
    digital_mode: bool = False,
    faults: frozenset[str] = frozenset(),
) -> MotorMeasurement:
    return MotorMeasurement(
        current_amps=0.0,
        frequency_hz=0,
        temperature_calculated_c=0,
        temperature_sensor_c=0,
        running=running,
        rotation_status="running_cw" if running else "stopped_braking",
        digital_mode=digital_mode,
        faults=faults,
        raw_status_word=0,
    )


def _snapshot(left: MotorMeasurement, right: MotorMeasurement | None = None) -> ControllerSnapshot:
    return ControllerSnapshot(
        timestamp=datetime.now(timezone.utc),
        module_voltage_volts=24.0,
        convey_stop_active=False,
        convey_stop_reasons=frozenset(),
        left_motor=left,
        right_motor=right or _motor(),
        raw_registers=(0,) * 23,
    )


_UNSET = object()


def _context(
    connected: bool = True,
    operating_mode: OperatingMode = OperatingMode.PLC_IO,
    commanded: CommandedState | None = None,
    snapshot: ControllerSnapshot | None = _UNSET,  # type: ignore[assignment]
) -> CommandContext:
    return CommandContext(
        connected=connected,
        operating_mode=operating_mode,
        side=MotorSide.LEFT,
        commanded=commanded or CommandedState(),
        snapshot=_snapshot(_motor()) if snapshot is _UNSET else snapshot,
    )


@pytest.fixture
def validator() -> CommandValidator:
    return CommandValidator()


def test_start_blocked_when_not_connected(validator: CommandValidator) -> None:
    result = validator.validate_start(_context(connected=False))
    assert result.allowed is False
    assert "not connected" in result.reason


def test_start_blocked_when_not_plc_io_mode(validator: CommandValidator) -> None:
    result = validator.validate_start(_context(operating_mode=OperatingMode.STAND_ALONE_NDC))
    assert result.allowed is False
    assert "PLC I/O" in result.reason


def test_start_blocked_without_snapshot(validator: CommandValidator) -> None:
    result = validator.validate_start(_context(snapshot=None))
    assert result.allowed is False
    assert "no motor status" in result.reason


def test_start_blocked_in_digital_mode(validator: CommandValidator) -> None:
    result = validator.validate_start(_context(snapshot=_snapshot(_motor(digital_mode=True))))
    assert result.allowed is False
    assert "digital I/O" in result.reason


def test_start_blocked_when_already_commanded_running(validator: CommandValidator) -> None:
    result = validator.validate_start(_context(commanded=CommandedState(running=True)))
    assert result.allowed is False
    assert "already commanded running" in result.reason


def test_start_blocked_with_active_fault(validator: CommandValidator) -> None:
    snapshot = _snapshot(_motor(faults=frozenset({"over_current"})))
    result = validator.validate_start(_context(snapshot=snapshot))
    assert result.allowed is False
    assert "over_current" in result.reason


def test_start_allowed_when_clear(validator: CommandValidator) -> None:
    result = validator.validate_start(_context())
    assert result.allowed is True


def test_stop_allowed_even_with_fault_if_running(validator: CommandValidator) -> None:
    snapshot = _snapshot(_motor(running=True, faults=frozenset({"stalled"})))
    commanded = CommandedState(running=True)
    result = validator.validate_stop(_context(commanded=commanded, snapshot=snapshot))
    assert result.allowed is True


def test_stop_blocked_when_not_connected(validator: CommandValidator) -> None:
    result = validator.validate_stop(_context(connected=False, commanded=CommandedState(running=True)))
    assert result.allowed is False


def test_stop_blocked_when_already_stopped(validator: CommandValidator) -> None:
    result = validator.validate_stop(_context(commanded=CommandedState(running=False)))
    assert result.allowed is False
    assert "already commanded stopped" in result.reason


def test_direction_blocked_while_running(validator: CommandValidator) -> None:
    commanded = CommandedState(running=True, direction=Direction.FORWARD)
    result = validator.validate_direction(_context(commanded=commanded), Direction.REVERSE)
    assert result.allowed is False
    assert "stopped before reversing" in result.reason


def test_direction_blocked_when_same_as_commanded(validator: CommandValidator) -> None:
    commanded = CommandedState(running=False, direction=Direction.FORWARD)
    result = validator.validate_direction(_context(commanded=commanded), Direction.FORWARD)
    assert result.allowed is False
    assert "matches the already-commanded" in result.reason


def test_direction_allowed_when_stopped_and_different(validator: CommandValidator) -> None:
    commanded = CommandedState(running=False, direction=Direction.FORWARD)
    result = validator.validate_direction(_context(commanded=commanded), Direction.REVERSE)
    assert result.allowed is True


def test_speed_blocked_when_same_as_commanded(validator: CommandValidator) -> None:
    commanded = CommandedState(speed_reference=400)
    result = validator.validate_speed(_context(commanded=commanded), 400)
    assert result.allowed is False


def test_speed_blocked_outside_range(validator: CommandValidator) -> None:
    result = validator.validate_speed(_context(), 1500)
    assert result.allowed is False
    assert "outside the configured range" in result.reason


def test_speed_blocked_with_active_fault(validator: CommandValidator) -> None:
    snapshot = _snapshot(_motor(faults=frozenset({"overloaded"})))
    result = validator.validate_speed(_context(snapshot=snapshot), 500)
    assert result.allowed is False


def test_speed_allowed_when_valid(validator: CommandValidator) -> None:
    result = validator.validate_speed(_context(), 500)
    assert result.allowed is True


def test_speed_respects_custom_limits(validator: CommandValidator) -> None:
    context = _context()
    context.max_speed_reference = 600
    result = validator.validate_speed(context, 700)
    assert result.allowed is False


def test_brake_method_blocked_when_same_as_commanded(validator: CommandValidator) -> None:
    commanded = CommandedState(brake_method=BrakeMethod.STANDARD)
    result = validator.validate_brake_method(_context(commanded=commanded), BrakeMethod.STANDARD)
    assert result.allowed is False


def test_brake_method_allowed_when_different(validator: CommandValidator) -> None:
    commanded = CommandedState(brake_method=BrakeMethod.STANDARD)
    result = validator.validate_brake_method(_context(commanded=commanded), BrakeMethod.FREE_COAST)
    assert result.allowed is True


def test_speed_control_method_blocked_when_same_as_commanded(validator: CommandValidator) -> None:
    commanded = CommandedState(speed_control_method=SpeedControlMethod.OPEN_LOOP)
    result = validator.validate_speed_control_method(_context(commanded=commanded), SpeedControlMethod.OPEN_LOOP)
    assert result.allowed is False


def test_speed_control_method_blocked_while_running(validator: CommandValidator) -> None:
    commanded = CommandedState(running=True, speed_control_method=SpeedControlMethod.OPEN_LOOP)
    result = validator.validate_speed_control_method(
        _context(commanded=commanded), SpeedControlMethod.CLOSED_LOOP
    )
    assert result.allowed is False
    assert "stopped before changing speed control method" in result.reason


def test_speed_control_method_allowed_when_stopped_and_different(validator: CommandValidator) -> None:
    commanded = CommandedState(running=False, speed_control_method=SpeedControlMethod.OPEN_LOOP)
    result = validator.validate_speed_control_method(
        _context(commanded=commanded), SpeedControlMethod.CLOSED_LOOP
    )
    assert result.allowed is True


def test_acceleration_blocked_outside_documented_range(validator: CommandValidator) -> None:
    result = validator.validate_acceleration(_context(), 10)
    assert result.allowed is False
    assert "outside the documented range" in result.reason


def test_acceleration_allows_zero_sentinel(validator: CommandValidator) -> None:
    commanded = CommandedState(acceleration_ms=900)  # non-zero, so 0 isn't a no-op duplicate
    result = validator.validate_acceleration(_context(commanded=commanded), 0)
    assert result.allowed is True


def test_acceleration_allowed_within_range(validator: CommandValidator) -> None:
    result = validator.validate_acceleration(_context(), 900)
    assert result.allowed is True


def test_acceleration_blocked_when_same_as_commanded(validator: CommandValidator) -> None:
    commanded = CommandedState(acceleration_ms=900)
    result = validator.validate_acceleration(_context(commanded=commanded), 900)
    assert result.allowed is False


def test_deceleration_blocked_outside_documented_range(validator: CommandValidator) -> None:
    result = validator.validate_deceleration(_context(), 10001)
    assert result.allowed is False


def test_deceleration_allowed_within_range(validator: CommandValidator) -> None:
    result = validator.validate_deceleration(_context(), 500)
    assert result.allowed is True
