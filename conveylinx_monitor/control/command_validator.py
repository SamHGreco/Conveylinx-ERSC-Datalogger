"""Pre-transmission command validation.

**Phase 4 scope.** Pure validation logic (no I/O): checks connection state,
controller operating mode, motor availability/digital-mode, active faults,
duplicate/no-op requests, and the documented "must stop before reversing"
rule, before any command reaches :mod:`control.motor_controller`. See
:mod:`control.command_manager` for how this is wired into the full command
pipeline, including the separate, independent simulation/hardware-enable
safety gate (which this validator does not know about).
"""

from __future__ import annotations

from dataclasses import dataclass

from conveylinx_monitor.acquisition.data_processor import ControllerSnapshot, MotorMeasurement
from conveylinx_monitor.communication.register_map import OperatingMode

from .motor_controller import (
    MAX_ACCELERATION_MS,
    MAX_DECELERATION_MS,
    MAX_SPEED_REFERENCE,
    MIN_ACCELERATION_MS,
    MIN_DECELERATION_MS,
    MIN_SPEED_REFERENCE,
    BrakeMethod,
    CommandedState,
    Direction,
    MotorSide,
    SpeedControlMethod,
)


@dataclass(frozen=True)
class ValidationResult:
    """The outcome of validating one command request."""

    allowed: bool
    reason: str = ""

    @classmethod
    def ok(cls) -> "ValidationResult":
        return cls(allowed=True)

    @classmethod
    def blocked(cls, reason: str) -> "ValidationResult":
        return cls(allowed=False, reason=reason)


@dataclass
class CommandContext:
    """Everything the validator needs to evaluate one command request.

    Attributes:
        connected: Whether the owning controller is currently connected
            (from communication.controller_manager / acquisition.polling_manager).
        operating_mode: The controller's configured operating mode (from
            utilities.configuration.ControllerConfig.operating_mode);
            commands are only supported in PLC I/O mode (see register_map).
        side: Which motor port this command targets.
        commanded: The application's current commanded state for that motor.
        snapshot: The most recent acquisition snapshot, if any.
        min_speed_reference / max_speed_reference: Configured speed limits,
            defaulting to the full documented hardware range.
    """

    connected: bool
    operating_mode: OperatingMode
    side: MotorSide
    commanded: CommandedState
    snapshot: ControllerSnapshot | None
    min_speed_reference: int = MIN_SPEED_REFERENCE
    max_speed_reference: int = MAX_SPEED_REFERENCE

    @property
    def motor_measurement(self) -> MotorMeasurement | None:
        if self.snapshot is None:
            return None
        return self.snapshot.left_motor if self.side == MotorSide.LEFT else self.snapshot.right_motor


class CommandValidator:
    """Validates motor commands before they are transmitted."""

    def _validate_common(self, context: CommandContext) -> ValidationResult | None:
        """Checks shared by every command type. Returns None if all pass."""
        if not context.connected:
            return ValidationResult.blocked("controller is not connected")
        if context.operating_mode is not OperatingMode.PLC_IO:
            return ValidationResult.blocked(
                f"controller operating mode '{context.operating_mode.value}' does not "
                "support external commands (requires PLC I/O mode)"
            )
        if context.motor_measurement is None:
            return ValidationResult.blocked("no motor status available yet (controller not yet polled)")
        if context.motor_measurement.digital_mode:
            return ValidationResult.blocked("motor port is configured for digital I/O, not motor control")
        return None

    def validate_start(self, context: CommandContext) -> ValidationResult:
        common = self._validate_common(context)
        if common is not None:
            return common
        if context.commanded.running:
            return ValidationResult.blocked("motor is already commanded running")
        if context.motor_measurement.has_fault:
            return ValidationResult.blocked(
                f"active fault(s): {', '.join(sorted(context.motor_measurement.faults))}"
            )
        return ValidationResult.ok()

    def validate_stop(self, context: CommandContext) -> ValidationResult:
        # Stop must remain reachable even with active faults, so it only
        # requires a connection — never blocked by motor/fault state.
        if not context.connected:
            return ValidationResult.blocked("controller is not connected")
        if not context.commanded.running:
            return ValidationResult.blocked("motor is already commanded stopped")
        return ValidationResult.ok()

    def validate_direction(self, context: CommandContext, requested: Direction) -> ValidationResult:
        common = self._validate_common(context)
        if common is not None:
            return common
        if requested == context.commanded.direction:
            return ValidationResult.blocked("requested direction matches the already-commanded direction")
        if context.commanded.running:
            return ValidationResult.blocked(
                "motor must be stopped before reversing direction "
                "(no manufacturer-documented support for reversal while running)"
            )
        return ValidationResult.ok()

    def validate_speed(self, context: CommandContext, requested_speed: int) -> ValidationResult:
        common = self._validate_common(context)
        if common is not None:
            return common
        if requested_speed == context.commanded.speed_reference:
            return ValidationResult.blocked("requested speed matches the already-commanded speed")
        if not context.min_speed_reference <= requested_speed <= context.max_speed_reference:
            return ValidationResult.blocked(
                f"requested speed {requested_speed} is outside the configured range "
                f"[{context.min_speed_reference}, {context.max_speed_reference}]"
            )
        if context.motor_measurement.has_fault:
            return ValidationResult.blocked(
                f"active fault(s): {', '.join(sorted(context.motor_measurement.faults))}"
            )
        return ValidationResult.ok()

    def validate_brake_method(self, context: CommandContext, requested: BrakeMethod) -> ValidationResult:
        common = self._validate_common(context)
        if common is not None:
            return common
        if requested == context.commanded.brake_method:
            return ValidationResult.blocked("requested brake method matches the already-commanded method")
        return ValidationResult.ok()

    def validate_speed_control_method(
        self, context: CommandContext, requested: SpeedControlMethod
    ) -> ValidationResult:
        common = self._validate_common(context)
        if common is not None:
            return common
        if requested == context.commanded.speed_control_method:
            return ValidationResult.blocked(
                "requested speed control method matches the already-commanded method"
            )
        if context.commanded.running:
            # Not a manufacturer-documented requirement — a conservative,
            # application-level choice, since the manual does not describe
            # what happens if the open/closed-loop control mode is changed
            # while the motor is actively running.
            return ValidationResult.blocked(
                "this application requires the motor to be stopped before changing speed "
                "control method (not manufacturer-documented; a conservative safety choice)"
            )
        return ValidationResult.ok()

    def validate_acceleration(self, context: CommandContext, requested_ms: int) -> ValidationResult:
        common = self._validate_common(context)
        if common is not None:
            return common
        if requested_ms == context.commanded.acceleration_ms:
            return ValidationResult.blocked("requested acceleration matches the already-commanded value")
        if not (requested_ms == 0 or MIN_ACCELERATION_MS <= requested_ms <= MAX_ACCELERATION_MS):
            return ValidationResult.blocked(
                f"requested acceleration {requested_ms} ms is outside the documented range "
                f"[{MIN_ACCELERATION_MS}, {MAX_ACCELERATION_MS}] (0 is reserved to mean 'no change')"
            )
        return ValidationResult.ok()

    def validate_deceleration(self, context: CommandContext, requested_ms: int) -> ValidationResult:
        common = self._validate_common(context)
        if common is not None:
            return common
        if requested_ms == context.commanded.deceleration_ms:
            return ValidationResult.blocked("requested deceleration matches the already-commanded value")
        if not MIN_DECELERATION_MS <= requested_ms <= MAX_DECELERATION_MS:
            return ValidationResult.blocked(
                f"requested deceleration {requested_ms} ms is outside the documented range "
                f"[{MIN_DECELERATION_MS}, {MAX_DECELERATION_MS}]"
            )
        return ValidationResult.ok()
