"""Motor command issuance and commanded/actual state tracking.

**Phase 4 scope.** Issues start/stop, direction, speed, brake method, speed
control method, and acceleration/deceleration commands for a single motor
port by writing directly to each register's individual "module address"
(e.g. ``4:0260`` for ``left_motor_run_reverse``) rather than through the
Output Assembly's virtual base address (``4:1800``) — see the addressing
notes in :mod:`communication.register_map`: the "must start at the first
assembly register" rule applies only to the 4:1700+/4:1800+ virtual
assembly ranges, not to individually addressable module registers. Writing
a single module register this way cannot unintentionally clobber unrelated
registers (e.g. the ConveyStop command or digital-output control
registers) that happen to share the same Output Assembly block.

This class performs no safety gating or validation itself — see
:mod:`control.command_validator` and :mod:`control.command_manager`, both
of which must be satisfied before any method here is called.

Deployment configuration (engineer-confirmed, 2026-12-18): brake method is
**Standard** and speed control method is **Open Loop** — see
:data:`DEFAULT_BRAKE_METHOD` / :data:`DEFAULT_SPEED_CONTROL_METHOD`. This
matters for acceleration/deceleration: the manual documents those ramp
registers as milliseconds under Open Loop but motor *pulses* under Closed
Loop (manual p.416, p.418). :meth:`MotorController.set_acceleration_ms` /
:meth:`set_deceleration_ms` assume Open Loop is in effect and are not valid
if speed control method is ever changed to Closed Loop. None of these
values are written automatically on connect — if they are already
configured as stated via EasyRoll, nothing needs to change; these methods
exist so they can be set explicitly (e.g. from the GUI, Phase 7) if needed.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from conveylinx_monitor.communication.modbus_client import ModbusClient
from conveylinx_monitor.communication.register_map import OUTPUT_ASSEMBLY, modbus_address_to_offset

# Bit positions within left/right_motor_run_reverse (manual p.415, p.417).
_RUN_BIT = 0
_DIRECTION_BIT = 8

# Documented range for left/right_motor_speed_reference (manual p.416, p.418):
# value in %PWM x10 (e.g. 400 = 40.0%).
MIN_SPEED_REFERENCE = 0
MAX_SPEED_REFERENCE = 1000

# Documented ranges for left/right_motor_acceleration_ramp /
# *_deceleration_ramp under Open Loop (manual p.416, p.418): milliseconds.
# 0 is reserved by the manual to mean "remain at last non-zero value
# entered" for both registers, so it is not a usable "instant ramp" value
# despite being in deceleration's documented numeric range.
MIN_ACCELERATION_MS = 30
MAX_ACCELERATION_MS = 10000
MIN_DECELERATION_MS = 0
MAX_DECELERATION_MS = 10000


class MotorSide(str, Enum):
    LEFT = "left"
    RIGHT = "right"


class Direction(str, Enum):
    """Logical direction as presented to the engineer.

    Defined relative to the configured motor installation (spec 3.B:
    "Define forward and reverse relative to the configured motor
    installation so engineers understand the physical movement associated
    with each command"), via :attr:`MotorController.installed_reversed`.
    """

    FORWARD = "forward"
    REVERSE = "reverse"


class BrakeMethod(int, Enum):
    """Values for left/right_motor_brake_method (manual p.415, p.417)."""

    STANDARD = 1
    FREE_COAST = 2
    SERVO_1 = 3
    SERVO_2 = 4


class SpeedControlMethod(int, Enum):
    """Low byte of left/right_motor_speed_control_method (manual p.415, p.417).

    The register's high byte (Slave Mode: motor-mirroring) is intentionally
    not exposed here and is always written as 0 ("ignore") — see
    :data:`communication.register_map.SLAVE_MODE_SPEED_CONTROL_SUPPORTED`:
    this deployment's firmware (4.25) is below the 4.27/5.07 threshold the
    manual requires for that feature.
    """

    OPEN_LOOP = 1
    CLOSED_LOOP = 2


# Engineer-confirmed deployment configuration (2026-12-18). Not written
# automatically; see module docstring.
DEFAULT_BRAKE_METHOD = BrakeMethod.STANDARD
DEFAULT_SPEED_CONTROL_METHOD = SpeedControlMethod.OPEN_LOOP


@dataclass
class CommandedState:
    """The application's last-requested motor state (not necessarily yet achieved)."""

    running: bool = False
    direction: Direction = Direction.FORWARD
    speed_reference: int = 0  # 0-1000, %PWM x10 (register_map: *_motor_speed_reference)
    brake_method: BrakeMethod = DEFAULT_BRAKE_METHOD
    speed_control_method: SpeedControlMethod = DEFAULT_SPEED_CONTROL_METHOD
    acceleration_ms: int = 0
    deceleration_ms: int = 0


_RUN_REVERSE_REGISTER = {
    MotorSide.LEFT: "left_motor_run_reverse",
    MotorSide.RIGHT: "right_motor_run_reverse",
}
_SPEED_REFERENCE_REGISTER = {
    MotorSide.LEFT: "left_motor_speed_reference",
    MotorSide.RIGHT: "right_motor_speed_reference",
}
_BRAKE_METHOD_REGISTER = {
    MotorSide.LEFT: "left_motor_brake_method",
    MotorSide.RIGHT: "right_motor_brake_method",
}
_SPEED_CONTROL_METHOD_REGISTER = {
    MotorSide.LEFT: "left_motor_speed_control_method",
    MotorSide.RIGHT: "right_motor_speed_control_method",
}
_ACCELERATION_REGISTER = {
    MotorSide.LEFT: "left_motor_acceleration_ramp",
    MotorSide.RIGHT: "right_motor_acceleration_ramp",
}
_DECELERATION_REGISTER = {
    MotorSide.LEFT: "left_motor_deceleration_ramp",
    MotorSide.RIGHT: "right_motor_deceleration_ramp",
}


class MotorController:
    """Issues motor commands for one motor port.

    Args:
        client: An already-connectable :class:`ModbusClient` for the owning
            controller. This must be a *separate* connection from the one
            used for polling reads (see
            :class:`communication.controller_manager.ControllerManager`),
            since pymodbus's synchronous client is not safe to share across
            threads.
        side: Which motor port (left/right) this instance controls.
        installed_reversed: Whether this motor is physically installed such
            that the controller's "configured direction" (register bit8=0)
            corresponds to the engineer's logical REVERSE rather than
            FORWARD. Defaults to False (configured direction == FORWARD).
            This must be set per the physical conveyor, not guessed.
    """

    def __init__(self, client: ModbusClient, side: MotorSide, installed_reversed: bool = False) -> None:
        self.client = client
        self.side = side
        self.installed_reversed = installed_reversed
        self.commanded = CommandedState()

    def _direction_bit(self, direction: Direction) -> int:
        """Translate a logical Direction into the run/reverse register's bit8 value."""
        is_reverse = direction == Direction.REVERSE
        opposite_of_configured = is_reverse != self.installed_reversed
        return 1 if opposite_of_configured else 0

    def _write_run_reverse(self, running: bool, direction: Direction) -> None:
        # bit0 (run/stop) and bit8 (direction) live in the same 16-bit
        # register, so every write must include both, not just the one
        # being changed.
        value = (1 if running else 0) << _RUN_BIT | self._direction_bit(direction) << _DIRECTION_BIT
        register = OUTPUT_ASSEMBLY.register(_RUN_REVERSE_REGISTER[self.side])
        address = modbus_address_to_offset(register.module_address)
        self.client.write_register(address, value)

    def start(self) -> None:
        """Write the Run command, preserving the currently commanded direction."""
        self._write_run_reverse(running=True, direction=self.commanded.direction)
        self.commanded.running = True

    def stop(self) -> None:
        """Write the Stop command, preserving the currently commanded direction."""
        self._write_run_reverse(running=False, direction=self.commanded.direction)
        self.commanded.running = False

    def set_direction(self, direction: Direction) -> None:
        """Write the new direction, preserving the currently commanded run/stop state."""
        self._write_run_reverse(running=self.commanded.running, direction=direction)
        self.commanded.direction = direction

    def set_speed(self, speed_reference: int) -> None:
        """Write a new speed reference (0-1000, %PWM x10).

        Raises:
            ValueError: If ``speed_reference`` is outside the documented
                hardware range.
        """
        if not MIN_SPEED_REFERENCE <= speed_reference <= MAX_SPEED_REFERENCE:
            raise ValueError(
                f"speed_reference {speed_reference} outside documented range "
                f"[{MIN_SPEED_REFERENCE}, {MAX_SPEED_REFERENCE}]"
            )
        register = OUTPUT_ASSEMBLY.register(_SPEED_REFERENCE_REGISTER[self.side])
        address = modbus_address_to_offset(register.module_address)
        self.client.write_register(address, speed_reference)
        self.commanded.speed_reference = speed_reference

    def set_brake_method(self, method: BrakeMethod) -> None:
        """Write a new brake method."""
        register = OUTPUT_ASSEMBLY.register(_BRAKE_METHOD_REGISTER[self.side])
        address = modbus_address_to_offset(register.module_address)
        self.client.write_register(address, int(method))
        self.commanded.brake_method = method

    def set_speed_control_method(self, method: SpeedControlMethod) -> None:
        """Write a new speed control method (Open Loop / Closed Loop).

        Always writes the register's high byte (Slave Mode) as 0; see the
        class docstring note on ``SLAVE_MODE_SPEED_CONTROL_SUPPORTED``.
        """
        register = OUTPUT_ASSEMBLY.register(_SPEED_CONTROL_METHOD_REGISTER[self.side])
        address = modbus_address_to_offset(register.module_address)
        self.client.write_register(address, int(method))
        self.commanded.speed_control_method = method

    def set_acceleration_ms(self, value_ms: int) -> None:
        """Write a new acceleration ramp, in milliseconds (assumes Open Loop).

        Raises:
            ValueError: If ``value_ms`` is outside the documented range.
        """
        if not (value_ms == 0 or MIN_ACCELERATION_MS <= value_ms <= MAX_ACCELERATION_MS):
            raise ValueError(
                f"acceleration {value_ms} ms outside documented range "
                f"[{MIN_ACCELERATION_MS}, {MAX_ACCELERATION_MS}] (0 is reserved for 'no change')"
            )
        register = OUTPUT_ASSEMBLY.register(_ACCELERATION_REGISTER[self.side])
        address = modbus_address_to_offset(register.module_address)
        self.client.write_register(address, value_ms)
        self.commanded.acceleration_ms = value_ms

    def set_deceleration_ms(self, value_ms: int) -> None:
        """Write a new deceleration ramp, in milliseconds (assumes Open Loop).

        Raises:
            ValueError: If ``value_ms`` is outside the documented range.
        """
        if not MIN_DECELERATION_MS <= value_ms <= MAX_DECELERATION_MS:
            raise ValueError(
                f"deceleration {value_ms} ms outside documented range "
                f"[{MIN_DECELERATION_MS}, {MAX_DECELERATION_MS}]"
            )
        register = OUTPUT_ASSEMBLY.register(_DECELERATION_REGISTER[self.side])
        address = modbus_address_to_offset(register.module_address)
        self.client.write_register(address, value_ms)
        self.commanded.deceleration_ms = value_ms

