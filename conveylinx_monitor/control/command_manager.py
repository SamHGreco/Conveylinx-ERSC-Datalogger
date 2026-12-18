"""Command sequencing, acknowledgement tracking, and result classification.

**Phase 4 scope, safety gate corrected for Phase 5.** Ties together
:class:`~control.command_validator.CommandValidator` (pre-transmission
checks) and :class:`~control.motor_controller.MotorController` (register
writes), classifying each attempt as
requested/blocked/accepted/achieved/failed/timed-out, and recording every
attempt — including blocked and failed ones — for the eventual motor
command history (:mod:`database.models`, Phase 6).

**Safety gate**: no command is ever transmitted unless
``hardware_commands_enabled`` is explicitly True (confirmed safe after
controlled testing on an isolated conveyor, per spec section 17). This is
the *only* gate. Earlier revisions also treated
:attr:`utilities.configuration.ApplicationConfig.simulation_mode` as an
alternate bypass — that was a bug: since ``simulation_mode`` defaults to
True, it meant commands would be transmitted to whatever the controller IP
actually pointed at, real hardware included, with no indication anything
was unsafe. ``simulation_mode`` is now purely informational (e.g. GUI
banner text) and has no bearing on whether writes are transmitted.

**Achievement confirmation limits**: only START and STOP are escalated from
ACCEPTED to ACHIEVED/TIMED_OUT, using the motor's decoded running state
(:attr:`acquisition.data_processor.MotorMeasurement.running`), since that is
the only command outcome unambiguously confirmable from the Input
Assembly. SET_DIRECTION and SET_SPEED remain at ACCEPTED once the Modbus
write succeeds: the manual does not document which physical rotation
(CW/CCW) corresponds to the "configured direction" bit independent of
wiring, and there is no "actual commanded speed" feedback register (only
current/frequency), so neither can be automatically confirmed without
inventing an assumption. The decoded rotation status and frequency are
surfaced to the engineer instead (Dashboard, Phase 7) for visual
confirmation.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal

from conveylinx_monitor.acquisition.data_processor import ControllerSnapshot, MotorMeasurement
from conveylinx_monitor.communication.modbus_client import ModbusWriteError
from conveylinx_monitor.communication.register_map import OperatingMode

from .command_validator import CommandContext, CommandValidator, ValidationResult
from .motor_controller import BrakeMethod, Direction, MotorController, MotorSide, SpeedControlMethod

logger = logging.getLogger("conveylinx_monitor.control.command_manager")

DEFAULT_ACHIEVEMENT_TIMEOUT = timedelta(seconds=5)


class CommandType(str, Enum):
    START = "start"
    STOP = "stop"
    SET_DIRECTION = "set_direction"
    SET_SPEED = "set_speed"
    SET_BRAKE_METHOD = "set_brake_method"
    SET_SPEED_CONTROL_METHOD = "set_speed_control_method"
    SET_ACCELERATION = "set_acceleration"
    SET_DECELERATION = "set_deceleration"


class CommandOutcome(str, Enum):
    BLOCKED = "blocked"
    ACCEPTED = "accepted"
    ACHIEVED = "achieved"
    FAILED = "failed"
    TIMED_OUT = "timed_out"


# Command types for which ACCEPTED can be escalated to ACHIEVED/TIMED_OUT
# by comparing against subsequent acquisition snapshots (see module docstring).
_CONFIRMABLE_COMMANDS = frozenset({CommandType.START, CommandType.STOP})


@dataclass
class CommandRecord:
    """One motor command attempt, logged even when blocked or failed."""

    timestamp: datetime
    controller_ip: str
    side: MotorSide
    command_type: CommandType
    requested_value: Any
    previous_value: Any
    outcome: CommandOutcome
    details: str = ""
    updated_at: datetime | None = None


class CommandManager(QObject):
    """Validates, transmits, and tracks the outcome of motor commands for one controller."""

    command_recorded = Signal(object)  # CommandRecord

    def __init__(
        self,
        controller_ip: str,
        left_motor: MotorController,
        right_motor: MotorController,
        hardware_commands_enabled: bool = False,
        operating_mode: OperatingMode = OperatingMode.PLC_IO,
        achievement_timeout: timedelta = DEFAULT_ACHIEVEMENT_TIMEOUT,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller_ip = controller_ip
        self._motors = {MotorSide.LEFT: left_motor, MotorSide.RIGHT: right_motor}
        self.hardware_commands_enabled = hardware_commands_enabled
        self.operating_mode = operating_mode
        self.achievement_timeout = achievement_timeout
        self.validator = CommandValidator()
        self.history: list[CommandRecord] = []
        self._pending: list[CommandRecord] = []
        self._connected = False
        self._latest_snapshot: ControllerSnapshot | None = None

    def set_connected(self, connected: bool) -> None:
        """Update whether the owning controller is currently connected."""
        self._connected = connected

    def update_snapshot(self, snapshot: ControllerSnapshot) -> None:
        """Feed a new acquisition snapshot for this controller.

        Updates the context used for validation and checks any pending
        START/STOP commands for achievement or timeout.
        """
        self._latest_snapshot = snapshot
        self._check_pending(snapshot, snapshot.timestamp)

    def request_start(self, side: MotorSide) -> CommandRecord:
        motor = self._motors[side]
        return self._issue(
            side,
            CommandType.START,
            requested_value=True,
            previous_value=motor.commanded.running,
            validate=lambda ctx: self.validator.validate_start(ctx),
            transmit=motor.start,
        )

    def request_stop(self, side: MotorSide) -> CommandRecord:
        motor = self._motors[side]
        return self._issue(
            side,
            CommandType.STOP,
            requested_value=False,
            previous_value=motor.commanded.running,
            validate=lambda ctx: self.validator.validate_stop(ctx),
            transmit=motor.stop,
        )

    def request_direction(self, side: MotorSide, direction: Direction) -> CommandRecord:
        motor = self._motors[side]
        return self._issue(
            side,
            CommandType.SET_DIRECTION,
            requested_value=direction.value,
            previous_value=motor.commanded.direction.value,
            validate=lambda ctx: self.validator.validate_direction(ctx, direction),
            transmit=lambda: motor.set_direction(direction),
        )

    def request_speed(self, side: MotorSide, speed_reference: int) -> CommandRecord:
        motor = self._motors[side]
        return self._issue(
            side,
            CommandType.SET_SPEED,
            requested_value=speed_reference,
            previous_value=motor.commanded.speed_reference,
            validate=lambda ctx: self.validator.validate_speed(ctx, speed_reference),
            transmit=lambda: motor.set_speed(speed_reference),
        )

    def request_brake_method(self, side: MotorSide, method: BrakeMethod) -> CommandRecord:
        motor = self._motors[side]
        return self._issue(
            side,
            CommandType.SET_BRAKE_METHOD,
            requested_value=method.value,
            previous_value=motor.commanded.brake_method.value,
            validate=lambda ctx: self.validator.validate_brake_method(ctx, method),
            transmit=lambda: motor.set_brake_method(method),
        )

    def request_speed_control_method(self, side: MotorSide, method: SpeedControlMethod) -> CommandRecord:
        motor = self._motors[side]
        return self._issue(
            side,
            CommandType.SET_SPEED_CONTROL_METHOD,
            requested_value=method.value,
            previous_value=motor.commanded.speed_control_method.value,
            validate=lambda ctx: self.validator.validate_speed_control_method(ctx, method),
            transmit=lambda: motor.set_speed_control_method(method),
        )

    def request_acceleration(self, side: MotorSide, value_ms: int) -> CommandRecord:
        motor = self._motors[side]
        return self._issue(
            side,
            CommandType.SET_ACCELERATION,
            requested_value=value_ms,
            previous_value=motor.commanded.acceleration_ms,
            validate=lambda ctx: self.validator.validate_acceleration(ctx, value_ms),
            transmit=lambda: motor.set_acceleration_ms(value_ms),
        )

    def request_deceleration(self, side: MotorSide, value_ms: int) -> CommandRecord:
        motor = self._motors[side]
        return self._issue(
            side,
            CommandType.SET_DECELERATION,
            requested_value=value_ms,
            previous_value=motor.commanded.deceleration_ms,
            validate=lambda ctx: self.validator.validate_deceleration(ctx, value_ms),
            transmit=lambda: motor.set_deceleration_ms(value_ms),
        )

    def _record(self, record: CommandRecord) -> CommandRecord:
        self.history.append(record)
        self.command_recorded.emit(record)
        return record

    def _safety_gate_reason(self) -> str | None:
        """Returns a block reason if hardware command transmission is disabled, else None.

        ``hardware_commands_enabled`` is the sole safety gate: it must be
        explicitly True for any command to be transmitted. ``simulation_mode``
        does NOT affect this gate — it is informational only (e.g. for GUI
        banner text) and must never be treated as implying the connected
        endpoint is safe to write to. (This previously was not the case — a
        bug where ``simulation_mode=True``, the default, bypassed this gate
        entirely regardless of what the controller IP actually pointed at.
        Fixed before any real-hardware testing began.)
        """
        if self.hardware_commands_enabled:
            return None
        return "hardware command transmission is disabled (hardware_commands_enabled=False)"

    def _context(self, side: MotorSide) -> CommandContext:
        return CommandContext(
            connected=self._connected,
            operating_mode=self.operating_mode,
            side=side,
            commanded=self._motors[side].commanded,
            snapshot=self._latest_snapshot,
        )

    def _issue(
        self,
        side: MotorSide,
        command_type: CommandType,
        requested_value: Any,
        previous_value: Any,
        validate: Callable[[CommandContext], ValidationResult],
        transmit: Callable[[], None],
    ) -> CommandRecord:
        now = datetime.now(timezone.utc)

        gate_reason = self._safety_gate_reason()
        if gate_reason is not None:
            return self._record(
                CommandRecord(now, self.controller_ip, side, command_type, requested_value, previous_value, CommandOutcome.BLOCKED, gate_reason)
            )

        result = validate(self._context(side))
        if not result.allowed:
            return self._record(
                CommandRecord(now, self.controller_ip, side, command_type, requested_value, previous_value, CommandOutcome.BLOCKED, result.reason)
            )

        try:
            transmit()
        except ModbusWriteError as exc:
            return self._record(
                CommandRecord(now, self.controller_ip, side, command_type, requested_value, previous_value, CommandOutcome.FAILED, str(exc))
            )

        record = self._record(
            CommandRecord(
                now, self.controller_ip, side, command_type, requested_value, previous_value, CommandOutcome.ACCEPTED, updated_at=now
            )
        )
        if command_type in _CONFIRMABLE_COMMANDS:
            self._pending.append(record)
        return record

    def _check_pending(self, snapshot: ControllerSnapshot, now: datetime) -> None:
        still_pending = []
        for record in self._pending:
            motor_measurement = snapshot.left_motor if record.side == MotorSide.LEFT else snapshot.right_motor
            if self._is_achieved(record, motor_measurement):
                record.outcome = CommandOutcome.ACHIEVED
                record.updated_at = now
                self.command_recorded.emit(record)
            elif now - record.timestamp > self.achievement_timeout:
                record.outcome = CommandOutcome.TIMED_OUT
                record.updated_at = now
                self.command_recorded.emit(record)
            else:
                still_pending.append(record)
        self._pending = still_pending

    @staticmethod
    def _is_achieved(record: CommandRecord, motor_measurement: MotorMeasurement) -> bool:
        if record.command_type is CommandType.START:
            return motor_measurement.running is True
        if record.command_type is CommandType.STOP:
            return motor_measurement.running is False
        return False
