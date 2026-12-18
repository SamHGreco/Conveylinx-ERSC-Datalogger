"""Converts raw ConveyLinx-ERSC-E Modbus register values into engineering units.

**Phase 3 scope**: snapshot-level conversion of a single Input Assembly read
(see :mod:`communication.register_map`) into engineering-unit measurements
plus decoded motor/ConveyStop status. All scaling factors and bit meanings
come directly from the manufacturer's manual; see
:mod:`communication.register_map` for page citations.

Stateful behavior such as fault activation/recovery history and event
logging across multiple snapshots is out of scope here and is added in
Phase 9 (:mod:`acquisition.fault_decoder`), built on top of the
:class:`MotorMeasurement` objects produced by this module.

Deployed motor (engineer-supplied, 2026-12-18)
------------------------------------------------
The motors in use are **Itoh Denki PM486FP-55-797-D-024-P2** — NOT
Senergy. See :data:`DEPLOYED_MOTOR` for the confirmed part-number
breakdown (source: Itoh Denki USA's public product page and catalog,
itohdenki.com/pm486fp, "2024 Catalog" PDF pp. 2, 10-11, fetched
2026-12-18). No electrical-frequency-to-mechanical-speed (FPM/RPM)
conversion factor has been verified for this motor — see
:data:`MECHANICAL_SPEED_CONVERSION_VERIFIED` — so the ``frequency_hz``
field of :class:`MotorMeasurement` remains the only verified "speed" proxy
this application displays.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from conveylinx_monitor.communication.register_map import (
    CONVEYSTOP_STATUS_BITS,
    INPUT_ASSEMBLY,
    MOTOR_ROTATION_STATUS,
    MOTOR_STATUS_FAULT_BITS,
)


@dataclass(frozen=True)
class MotorModelInfo:
    """Confirmed Itoh Denki PM486FP part-number breakdown for the deployed motors.

    Source: Itoh Denki USA's public product page (itohdenki.com/pm486fp)
    and "2024 Catalog" PDF (pp. 2, 10-11), fetched 2026-12-18. Descriptive
    only; no scaling/conversion factor is derived from this.
    """

    full_part_number: str
    model: str
    speed_code: str
    tube_length_mm: int
    voltage_code: str
    supply_voltage_vdc: int
    option_code: str
    option_description: str


# Itoh Denki PM486FP-55-797-D-024-P2 (engineer-confirmed, 2026-12-18).
DEPLOYED_MOTOR = MotorModelInfo(
    full_part_number="PM486FP-55-797-D-024-P2",
    model="PM486FP",
    speed_code="55",
    tube_length_mm=797,
    voltage_code="D",
    supply_voltage_vdc=24,
    option_code="P2",
    option_description="Double-grooved tube (50 mm / 32 mm), for O-ring/round-belt drive",
)

# No electrical-frequency-to-mechanical-speed (FPM/RPM) conversion factor
# has been verified for Itoh Denki PM486FP motors. Itoh Denki's public
# catalog documents a "No-Load Speed (FPM)" per gear-stage/speed-code
# combination, but reliably confirming the exact Hz<->FPM relationship for
# this specific motor+gear-stage combination needs either the driver
# card's detailed technical manual or empirical calibration (command a
# known speed reference and measure actual roller surface speed). Until
# one of those is done, DO NOT add or use a conversion factor here.
MECHANICAL_SPEED_CONVERSION_VERIFIED = False


@dataclass(frozen=True)
class MotorMeasurement:
    """Engineering-unit measurement and decoded status for one motor port."""

    current_amps: float
    frequency_hz: int
    temperature_calculated_c: int
    temperature_sensor_c: int
    running: bool
    rotation_status: str
    digital_mode: bool
    faults: frozenset[str]
    raw_status_word: int

    @property
    def has_fault(self) -> bool:
        return bool(self.faults)


@dataclass(frozen=True)
class ControllerSnapshot:
    """A single point-in-time, engineering-unit snapshot of one controller."""

    timestamp: datetime
    module_voltage_volts: float
    convey_stop_active: bool
    convey_stop_reasons: frozenset[str]
    left_motor: MotorMeasurement
    right_motor: MotorMeasurement
    raw_registers: tuple[int, ...]


def decode_motor_status(status_word: int) -> tuple[str, bool, bool, frozenset[str]]:
    """Decode a left/right Motor Status word (manual pp. 399-402).

    Args:
        status_word: Raw 16-bit left_motor_status / right_motor_status value.

    Returns:
        A tuple of (rotation_status, running, digital_mode, faults), where
        rotation_status is one of the values in
        :data:`register_map.MOTOR_ROTATION_STATUS`, running is True only for
        the two "running" rotation states, and faults is the set of active
        fault names from :data:`register_map.MOTOR_STATUS_FAULT_BITS`.
    """
    bit0 = status_word & 0b1
    bit1 = (status_word >> 1) & 0b1
    rotation_status = MOTOR_ROTATION_STATUS[(bit1, bit0)]
    running = rotation_status in ("running_cw", "running_ccw")
    digital_mode = bool(status_word & (1 << 2))
    faults = frozenset(name for bit, name in MOTOR_STATUS_FAULT_BITS.items() if status_word & (1 << bit))
    return rotation_status, running, digital_mode, faults


def decode_motor_measurement(
    current_raw: int,
    frequency_raw: int,
    temperature_raw: int,
    status_raw: int,
) -> MotorMeasurement:
    """Build a :class:`MotorMeasurement` from one motor port's four raw registers.

    Scaling (manual pp. 399-401): current is mA (/1000 for Amps); frequency
    is already in Hz; temperature's high byte is the calculated motor
    temperature in °C and the low byte is the on-board sensor reading in °C
    (the manual does not document a signed representation for either byte).
    """
    rotation_status, running, digital_mode, faults = decode_motor_status(status_raw)
    return MotorMeasurement(
        current_amps=current_raw / 1000.0,
        frequency_hz=frequency_raw,
        temperature_calculated_c=(temperature_raw >> 8) & 0xFF,
        temperature_sensor_c=temperature_raw & 0xFF,
        running=running,
        rotation_status=rotation_status,
        digital_mode=digital_mode,
        faults=faults,
        raw_status_word=status_raw,
    )


def decode_convey_stop(status_word: int) -> tuple[bool, frozenset[str]]:
    """Decode the ConveyStop Status Word (manual p. 396).

    Returns:
        (active, reasons) where active is True if any Stop reason bit is
        set, and reasons is the set of active reason names from
        :data:`register_map.CONVEYSTOP_STATUS_BITS`.
    """
    reasons = frozenset(name for bit, name in CONVEYSTOP_STATUS_BITS.items() if status_word & (1 << bit))
    return bool(reasons), reasons


def process_input_assembly(registers: list[int], timestamp: datetime) -> ControllerSnapshot:
    """Convert one full Input Assembly raw read into a :class:`ControllerSnapshot`.

    Args:
        registers: The raw register list as returned by
            ``ModbusClient.read_assembly(INPUT_ASSEMBLY)`` — must have
            exactly ``INPUT_ASSEMBLY.length`` elements.
        timestamp: When the read was acquired.

    Raises:
        ValueError: If ``registers`` is not the expected length.
    """
    if len(registers) != INPUT_ASSEMBLY.length:
        raise ValueError(
            f"Expected {INPUT_ASSEMBLY.length} registers for the input assembly, got {len(registers)}"
        )

    def value(name: str) -> int:
        return INPUT_ASSEMBLY.value_at(name, registers)

    convey_stop_active, convey_stop_reasons = decode_convey_stop(value("convey_stop_status_word"))

    left_motor = decode_motor_measurement(
        current_raw=value("left_motor_current"),
        frequency_raw=value("left_motor_frequency"),
        temperature_raw=value("left_motor_temperature"),
        status_raw=value("left_motor_status"),
    )
    right_motor = decode_motor_measurement(
        current_raw=value("right_motor_current"),
        frequency_raw=value("right_motor_frequency"),
        temperature_raw=value("right_motor_temperature"),
        status_raw=value("right_motor_status"),
    )

    return ControllerSnapshot(
        timestamp=timestamp,
        module_voltage_volts=value("module_voltage") / 1000.0,
        convey_stop_active=convey_stop_active,
        convey_stop_reasons=convey_stop_reasons,
        left_motor=left_motor,
        right_motor=right_motor,
        raw_registers=tuple(registers),
    )


def estimate_mechanical_frequency_hz_senergy(electrical_frequency_hz: float) -> float:
    """Estimate mechanical rotation rate (rotations/sec) from electrical frequency.

    **Only documented as valid for Senergy motors** (manual p. 400):
    "electrical frequency divided by 5 = mechanical frequency". Do not
    apply this to other motor types without separately verifying their
    conversion factor against the manufacturer documentation for that
    motor. This does **not** produce RPM — the manual notes that requires
    combining this value with the gearbox ratio, which is not currently
    configured anywhere in this application (see
    :mod:`utilities.configuration`).

    **Do not call this for the motors in this deployment** — they are
    Itoh Denki PM486FP (see :data:`DEPLOYED_MOTOR`), not Senergy, and no
    equivalent conversion factor for that motor has been verified (see
    :data:`MECHANICAL_SPEED_CONVERSION_VERIFIED`). This function is kept
    only in case Senergy rollers are ever mixed into the same system, and
    is intentionally not called anywhere else in this module; callers must
    opt in once the motor type for a given measurement has been confirmed.
    """
    return electrical_frequency_hz / 5.0
