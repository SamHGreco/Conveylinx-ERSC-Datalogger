"""ConveyLinx-ERSC-E Modbus register map.

**Source**: PulseRoller "ConveyLinx ERSC Family Complete Guide 6.0_en"
(manufacturer-provided manual), Chapter 10 "ERSC PLC Developer's Guide" —
section 10.2 ("Understanding Assemblies" / "Modbus Assembly Instance
Structure", manual pp. 315-318) and section 10.4 ("PLC I/O Mode Control"),
specifically 10.4.6 "PLC Inputs for PLC I/O Mode" (pp. 391-406) and 10.4.7
"PLC Outputs for PLC I/O Mode" (pp. 407-412). Every address, bit
definition, and scaling note below is transcribed directly from that
manual; none is inferred or invented, per the project's critical
communication requirement.

Operating mode
--------------
The controllers in use are configured in **PLC I/O mode** (manual p.382):
the module's internal ZPA (zero-pressure-accumulation) logic is suspended
and an external controller is expected to explicitly read status registers
and write command registers to operate the motors. These register
definitions apply specifically to that mode. Per the manual (p.383):
"Once a given ERSC has been placed in PLC I/O mode, the ONLY way to return
it to ZPA mode is to perform an Auto-Configuration procedure or Restore
from a backup file... There is no 'undo' or 'reset' function for this
action" — this application must never attempt to change a controller's
operating mode.

Modbus addressing notes (manual pp. 317-318)
---------------------------------------------
- The manual uses 1-based "4:xxxx" Modbus holding-register notation
  (4:0001 is the first holding register; there is no 4:0000).
- pymodbus (and most PC Modbus TCP stacks) use 0-based addressing, so the
  pymodbus address for a given "4:xxxx" value is ``xxxx - 1``. Use
  :func:`modbus_address_to_offset` for this conversion rather than
  subtracting by hand elsewhere in the codebase.
- Assemblies are "virtual": a PLC/PC must always start its read/write at
  the FIRST register of the assembly (e.g. 4:1700 for the input assembly)
  and request enough registers to reach the one it actually needs. Reading
  or writing starting mid-assembly returns an error from the module.
- Supported Modbus TCP service (function) codes: 3 (Read Holding
  Registers), 6 (Write Single Register), 16 (Write Multiple Registers), 23
  (Read/Write Multiple Registers) — up to 45 registers per instruction.

Scope of this module
---------------------
Phase 2 scope is read-only communication, so only the **input** assembly
(status/monitoring data, PLC <- module) is used by :mod:`modbus_client` and
:mod:`controller_manager` today. The **output** assembly (motor commands,
PLC -> module) is fully documented here as well, since it comes from the
same verified source, but no code writes to it until Phase 5, and then
only behind the safety interlocks in the ``control`` package.

Known deployment firmware/hardware
------------------------------------
The controllers in use report firmware version 4.25 and hardware revision
8 (engineer-supplied, 2026-12-18). See ``KNOWN_FIRMWARE_VERSION``,
``KNOWN_HARDWARE_REVISION``, and ``SLAVE_MODE_SPEED_CONTROL_SUPPORTED``
below: firmware 4.25 is below the 4.27/5.07 threshold the manual requires
for the Speed Control Method registers' Slave Mode (high byte), so that
feature must be treated as unsupported on this deployment.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Sequence


class OperatingMode(str, Enum):
    """Known ConveyLinx-ERSC-E controller operating modes.

    Membership here only records that a mode name exists; the specific
    mode in use for a given controller is read from, or entered to match,
    the physical controller configuration and is never changed by this
    application.
    """

    PLC_IO = "PLC I/O"
    STAND_ALONE_NDC = "Stand-Alone (NDC)"
    UNKNOWN = "Unknown"


# ---------------------------------------------------------------------------
# Known deployment hardware/firmware (engineer-supplied, 2026-12-18).
# ---------------------------------------------------------------------------
KNOWN_FIRMWARE_VERSION = "4.25"
KNOWN_HARDWARE_REVISION = 8

# The manual (pp. 415-417) gates the Speed Control Method registers' high
# byte (Slave Mode: mirror / opposite-direction control between the left and
# right motor) behind "firmware 4.27/5.07 or later". The controllers in use
# report firmware 4.25, below that threshold, so Slave Mode must be treated
# as UNSUPPORTED on this deployment: only the low byte (0=remain at last
# value, 1=Open Loop, 2=Closed Loop) applies. Do not write a non-zero high
# byte to left_motor_speed_control_method / right_motor_speed_control_method
# unless this is re-verified against updated firmware.
SLAVE_MODE_SPEED_CONTROL_SUPPORTED = False

# Hardware Revision 8 is comfortably above the "Hardware Revisions 3 and
# above" baseline the manual's technical specifications apply to (p.45), and
# above the "Hardware Revision 2 and later" threshold for straight (not just
# crossover) shielded Ethernet cables (p.32). No code-relevant gating has
# been found in the manual tied to hardware revision beyond those two, lower
# thresholds, so nothing else in this module is conditioned on it.


def modbus_address_to_offset(address: str) -> int:
    """Convert manual "4:xxxx" notation to a 0-based pymodbus address.

    Args:
        address: Manual-style holding register address, e.g. ``"4:1700"``.

    Returns:
        The 0-based offset pymodbus expects, e.g. ``1699``.
    """
    if not address.startswith("4:"):
        raise ValueError(f"Expected '4:xxxx' holding register notation, got {address!r}")
    return int(address[2:]) - 1


@dataclass(frozen=True)
class RegisterDefinition:
    """A single named register within an :class:`Assembly`.

    Attributes:
        name: Stable identifier used elsewhere in the codebase.
        offset: Index within the assembly (matches the manual's
            ``I.Data[n]`` / ``O.Data[n]`` notation).
        description: Verbatim-derived description, bit definitions, or
            scaling notes from the manual.
        module_address: The "physical" module register address in manual
            notation (e.g. ``"4:0019"``), or ``None`` for reserved /
            assembly-only registers that have no standalone module address.
        source: Manual page citation for traceability.
    """

    name: str
    offset: int
    description: str
    module_address: str | None = None
    source: str = ""


@dataclass(frozen=True)
class Assembly:
    """A contiguous, manufacturer-defined block of holding registers.

    Must always be read (or written) starting at ``base_address`` with
    ``length`` registers; see the addressing notes in the module
    docstring.
    """

    name: str
    base_address: str
    length: int
    registers: tuple[RegisterDefinition, ...]

    def __post_init__(self) -> None:
        offsets = [r.offset for r in self.registers]
        if len(offsets) != len(set(offsets)):
            raise ValueError(f"Assembly '{self.name}' has duplicate register offsets")
        if offsets and max(offsets) >= self.length:
            raise ValueError(
                f"Assembly '{self.name}' has a register offset beyond its declared length"
            )

    @property
    def base_offset(self) -> int:
        """0-based pymodbus address of this assembly's first register."""
        return modbus_address_to_offset(self.base_address)

    def register(self, name: str) -> RegisterDefinition:
        """Look up a register definition by name within this assembly."""
        for reg in self.registers:
            if reg.name == name:
                return reg
        raise KeyError(f"No register named {name!r} in assembly '{self.name}'")

    def value_at(self, name: str, raw_registers: Sequence[int]) -> int:
        """Extract a named register's raw value from a full assembly read."""
        return raw_registers[self.register(name).offset]


# ---------------------------------------------------------------------------
# PLC Inputs for PLC I/O Mode (module -> PLC), manual pp. 391-406.
# Read starting at 4:1700, length 23 registers (I.Data[0] .. I.Data[22]).
# ---------------------------------------------------------------------------
INPUT_ASSEMBLY = Assembly(
    name="plc_io_mode_inputs",
    base_address="4:1700",
    length=23,
    registers=(
        RegisterDefinition(
            name="convey_stop_status_word",
            offset=0,
            module_address="4:0019",
            description=(
                "Bitwise, read-only. bit5=stop active on another module in Stop "
                "Group; bit6=stop due to lost communication connection; "
                "bit7=stop due to lost PLC connection; bit8=stop active on local "
                "module's Left Control Port; bit9=Right Control Port; "
                "bit10=stop due to Stop Command from PLC. bits 0-4, 11-15 reserved."
            ),
            source="p.391, p.396",
        ),
        RegisterDefinition(
            name="sensor_control_port_inputs",
            offset=1,
            module_address="4:0035",
            description=(
                "Bitwise, read-only. bit0=Left Sensor Port Pin3; bit1=Left "
                "Control Port Pin3; bit2=Right Sensor Port Pin3; bit3=Right "
                "Control Port Pin3; bit4=Left Sensor Port Pin4; bit5=Left "
                "Control Port Pin4; bit6=Right Sensor Port Pin4; bit7=Right "
                "Control Port Pin4; bit15=2s on/2s off heartbeat. Electrical "
                "signal state is XORed with the Sensor Port Input Signal "
                "Condition Mask output register before arriving here."
            ),
            source="p.391, p.397",
        ),
        RegisterDefinition(
            name="sensor_detect",
            offset=2,
            module_address="4:0036",
            description=(
                "Bitwise, read-only. bit0=device connected to Right Sensor Port; "
                "bit1=device connected to Left Sensor Port."
            ),
            source="p.391, p.397",
        ),
        RegisterDefinition(
            name="module_voltage",
            offset=3,
            module_address="4:0024",
            description="Module power supply voltage in mV. Range 0-35000 (e.g. 23500 = 23.5 V).",
            source="p.391, p.397",
        ),
        RegisterDefinition(
            name="left_motor_current",
            offset=4,
            module_address="4:0055",
            description="Left motor current draw in mA (e.g. 1900 = 1.9 A).",
            source="p.392, p.399",
        ),
        RegisterDefinition(
            name="left_motor_frequency",
            offset=5,
            module_address="4:0056",
            description=(
                "Left motor electrical frequency in Hz while running. For "
                "Senergy motors, mechanical frequency (rotations/sec) = "
                "electrical frequency / 5; combine with gearbox ratio for RPM. "
                "Electrical frequency and mechanical speed are not interchangeable."
            ),
            source="p.392, p.399-400",
        ),
        RegisterDefinition(
            name="left_motor_temperature",
            offset=6,
            module_address="4:0057",
            description=(
                "High byte = calculated motor temperature (°C); low byte = "
                "on-board sensor temperature reading (°C)."
            ),
            source="p.392, p.399",
        ),
        RegisterDefinition(
            name="left_motor_status",
            offset=7,
            module_address="4:0058",
            description=(
                "Bitwise, read-only fault/status word. bits0-1=Motor Rotation "
                "Status (00=stopped/braking, 01=running CCW, 10=running CW, "
                "11=stopped/free-brake); bit2=Port in Digital Mode; "
                "bit5=Board Overheat; bit6=Over-voltage; bit7=Low Voltage; "
                "bit8=Over-heated (motor); bit9=Over-current; bit10=Short "
                "Circuit; bit11=Motor Not Connected; bit12=Overloaded; "
                "bit13=Stalled; bit14=Sensor Error; bit15=Motor Not Used."
            ),
            source="p.392, pp.399-400",
        ),
        RegisterDefinition(
            name="right_motor_current",
            offset=8,
            module_address="4:0079",
            description="Right motor current draw in mA (e.g. 1900 = 1.9 A).",
            source="p.392, p.401",
        ),
        RegisterDefinition(
            name="right_motor_frequency",
            offset=9,
            module_address="4:0080",
            description="Right motor electrical frequency in Hz while running (see left_motor_frequency notes).",
            source="p.392, p.401",
        ),
        RegisterDefinition(
            name="right_motor_temperature",
            offset=10,
            module_address="4:0081",
            description="High byte = calculated motor temperature (°C); low byte = on-board sensor temperature (°C).",
            source="p.393, p.401",
        ),
        RegisterDefinition(
            name="right_motor_status",
            offset=11,
            module_address="4:0082",
            description="Same bit layout as left_motor_status, for the right motor.",
            source="p.393, pp.401-402",
        ),
        RegisterDefinition(
            name="left_motor_port_digital_io_status",
            offset=12,
            module_address="4:0060",
            description=(
                "Bitwise, read-only. bit12=Short Circuit Error on one or more "
                "digital outputs; bit14=Over Current (>1A) on one or more "
                "digital outputs. Only meaningful when the port is in Digital "
                "Output mode."
            ),
            source="p.393, p.403",
        ),
        RegisterDefinition(
            name="right_motor_port_digital_io_status",
            offset=13,
            module_address="4:0084",
            description="Same bit layout as left_motor_port_digital_io_status, for the right port.",
            source="p.393, p.403",
        ),
        RegisterDefinition(
            name="upstream_module_status",
            offset=14,
            module_address="4:0134",
            description=(
                "0x01=zone sensor clear, motor stopped; 0x02=zone sensor clear, "
                "motor running, accepting from upstream; 0x04=zone sensor "
                "blocked, motor running, discharging downstream; 0x05=zone "
                "sensor blocked, motor stopped; 0x06=busy (ConveyStop active). "
                "Only meaningful if ConveyLinx connections to the adjacent "
                "module were preserved when entering PLC I/O mode."
            ),
            source="p.393, p.404",
        ),
        RegisterDefinition(
            name="downstream_module_status",
            offset=15,
            module_address="4:0232",
            description="Same value meanings as upstream_module_status, for the downstream neighbor.",
            source="p.393, p.404",
        ),
        RegisterDefinition(
            name="tracking_word_1_upstream",
            offset=16,
            module_address="4:0139",
            description="Tracking data word #1 for the carton/item just discharged from the adjacent upstream module.",
            source="p.394, p.404",
        ),
        RegisterDefinition(
            name="tracking_word_2_upstream",
            offset=17,
            module_address="4:0140",
            description="Tracking data word #2 for the carton/item just discharged from the adjacent upstream module.",
            source="p.394, p.405",
        ),
        RegisterDefinition(
            name="module_reset_counter",
            offset=18,
            module_address=None,
            description="Reserved; used for Reset Protection connections. No standalone module address.",
            source="p.394, p.405",
        ),
        RegisterDefinition(
            name="left_motor_servo_position",
            offset=19,
            module_address="4:0062",
            description="Signed integer position of the Left Motor relative to its '0' position (servo control).",
            source="p.394, p.406",
        ),
        RegisterDefinition(
            name="right_motor_servo_position",
            offset=20,
            module_address="4:0086",
            description="Signed integer position of the Right Motor relative to its '0' position (servo control).",
            source="p.394, p.406",
        ),
        RegisterDefinition(
            name="left_motor_servo_status",
            offset=21,
            module_address="4:0011",
            description=(
                "bit0=Servo Command Status (1=last run command complete, "
                "0=in process); bit1/bit2 echo Motor Servo Command bits 0/1."
            ),
            source="p.395, p.406",
        ),
        RegisterDefinition(
            name="right_motor_servo_status",
            offset=22,
            module_address="4:0016",
            description="Same bit layout as left_motor_servo_status, for the right motor.",
            source="p.395, p.406",
        ),
    ),
)


# ---------------------------------------------------------------------------
# PLC Outputs for PLC I/O Mode (PLC -> module), manual pp. 407-412.
# Write starting at 4:1800, length 27 registers (O.Data[0] .. O.Data[26]).
# Documented for completeness/traceability; NOT used for writes until Phase 5.
# ---------------------------------------------------------------------------
OUTPUT_ASSEMBLY = Assembly(
    name="plc_io_mode_outputs",
    base_address="4:1800",
    length=27,
    registers=(
        RegisterDefinition(
            name="convey_stop_command_word",
            offset=0,
            module_address="4:0020",
            description="Integer: 0=no command; 1=command Stop Group to Stopped State; 2=command Stop Group to clear Stopped State.",
            source="p.407, p.413",
        ),
        RegisterDefinition(
            name="set_left_motor_port_digital_control",
            offset=1,
            module_address="4:0060",
            description=(
                "Bitwise, '1' energizes output. bit0=Pin3; bit1=Pin4; bit2=Pin5; "
                "bit6=Brake Output Pin9; bit7=Enable Brake Pin9 (when port not "
                "in Digital mode); bit8=clear over-current error; "
                "bit15=Digital Output Enable (0=motor control, 1=digital outputs)."
            ),
            source="p.407, p.414",
        ),
        RegisterDefinition(
            name="set_right_motor_port_digital_control",
            offset=2,
            module_address="4:0084",
            description="Same bit layout as set_left_motor_port_digital_control, for the right port.",
            source="p.407, p.414",
        ),
        RegisterDefinition(
            name="control_port_digital_output_control",
            offset=3,
            module_address="4:0037",
            description="Bitwise, '1' energizes output. bit1=Left Control Port; bit3=Right Control Port; others reserved.",
            source="p.408, p.414",
        ),
        RegisterDefinition(
            name="left_motor_run_reverse",
            offset=4,
            module_address="4:0260",
            description="bit0: 1=Run Command, 0=Stop Command. bit8: 0=run configured direction, 1=run opposite of configured direction.",
            source="p.408, p.415",
        ),
        RegisterDefinition(
            name="left_motor_brake_method",
            offset=5,
            module_address="4:0261",
            description="Integer: 0=remain at last value; 1=Standard Brake; 2=Free Coast Brake; 3=Servo 1 Brake; 4=Servo 2 Brake.",
            source="p.408, p.415",
        ),
        RegisterDefinition(
            name="left_motor_speed_control_method",
            offset=6,
            module_address="4:0262",
            description=(
                "Low byte: 0=remain at last value; 1=Open Loop; 2=Closed Loop. "
                "High byte (firmware 4.27/5.07+): 0=ignore; 1=Independent "
                "Control; 2=Slave Mode ON, mirrors right motor; 3=Slave Mode "
                "ON, opposite direction of right motor. NOT SUPPORTED on this "
                "deployment's firmware (4.25); see "
                "SLAVE_MODE_SPEED_CONTROL_SUPPORTED. Only write the low byte."
            ),
            source="p.408, pp.415-416",
        ),
        RegisterDefinition(
            name="right_motor_run_reverse",
            offset=7,
            module_address="4:0270",
            description="bit0: 1=Run Command, 0=Stop Command. bit8: 0=run configured direction, 1=run opposite of configured direction.",
            source="p.408, p.417",
        ),
        RegisterDefinition(
            name="right_motor_brake_method",
            offset=8,
            module_address="4:0271",
            description="Integer: 0=remain at last value; 1=Standard Brake; 2=Free Coast Brake; 3=Servo 1 Brake; 4=Servo 2 Brake.",
            source="p.408, p.417",
        ),
        RegisterDefinition(
            name="right_motor_speed_control_method",
            offset=9,
            module_address="4:0272",
            description=(
                "Low byte: 0=remain at last value; 1=Open Loop; 2=Closed Loop. "
                "High byte (firmware 4.27/5.07+): 0=ignore; 1=Independent "
                "Control; 2=Slave Mode ON, mirrors left motor; 3=Slave Mode ON, "
                "opposite direction of left motor. NOT SUPPORTED on this "
                "deployment's firmware (4.25); see "
                "SLAVE_MODE_SPEED_CONTROL_SUPPORTED. Only write the low byte."
            ),
            source="p.409, p.417",
        ),
        RegisterDefinition(
            name="left_motor_speed_reference",
            offset=10,
            module_address="4:0040",
            description="Value in %PWM x10. Range 0-1000 (e.g. 400 = 40.0%). 0=remain at last non-zero value entered.",
            source="p.409, p.416",
        ),
        RegisterDefinition(
            name="right_motor_speed_reference",
            offset=11,
            module_address="4:0064",
            description="Value in %PWM x10. Range 0-1000 (e.g. 400 = 40.0%). 0=remain at last non-zero value entered.",
            source="p.409, p.418",
        ),
        RegisterDefinition(
            name="left_motor_acceleration_ramp",
            offset=12,
            module_address="4:0043",
            description=(
                "Open Loop: value in ms (range 30-10000). Closed Loop: value "
                "in motor pulses (range 30-10000). 0=remain at last non-zero "
                "value entered."
            ),
            source="p.409, p.416",
        ),
        RegisterDefinition(
            name="left_motor_deceleration_ramp",
            offset=13,
            module_address="4:0044",
            description=(
                "Open Loop: value in ms (range 0-10000). Closed Loop: value in "
                "motor pulses (range 0-10000). 0=remain at last non-zero value "
                "entered."
            ),
            source="p.409, p.416",
        ),
        RegisterDefinition(
            name="right_motor_acceleration_ramp",
            offset=14,
            module_address="4:0067",
            description="Same semantics as left_motor_acceleration_ramp, for the right motor.",
            source="p.409, p.418",
        ),
        RegisterDefinition(
            name="right_motor_deceleration_ramp",
            offset=15,
            module_address="4:0068",
            description="Same semantics as left_motor_deceleration_ramp, for the right motor.",
            source="p.410, p.418",
        ),
        RegisterDefinition(
            name="clear_motor_error",
            offset=16,
            module_address="4:0022",
            description="Logical 1=send reset command, 0=clear reset command.",
            source="p.410, p.413",
        ),
        RegisterDefinition(
            name="set_status_to_downstream_module",
            offset=17,
            module_address="4:0196",
            description="Set Status & Tracking output to the downstream adjacent module.",
            source="p.410",
        ),
        RegisterDefinition(
            name="set_status_to_upstream_module",
            offset=18,
            module_address="4:0116",
            description="Set Status & Tracking output to the upstream adjacent module.",
            source="pp.410-411",
        ),
        RegisterDefinition(
            name="sensor_port_input_signal_condition_mask",
            offset=19,
            module_address="4:0034",
            description="XOR mask applied to Sensor/Control Port electrical state before it appears in sensor_control_port_inputs.",
            source="p.411",
        ),
        RegisterDefinition(
            name="set_discharge_tracking_word_1",
            offset=20,
            module_address="4:0201",
            description="Set Status & Tracking: discharge tracking data word #1.",
            source="p.411",
        ),
        RegisterDefinition(
            name="set_discharge_tracking_word_2",
            offset=21,
            module_address="4:0202",
            description="Set Status & Tracking: discharge tracking data word #2.",
            source="p.411",
        ),
        RegisterDefinition(
            name="set_module_reset_count",
            offset=22,
            module_address=None,
            description="Reserved; used for Reset Protection connections. No standalone module address.",
            source="p.411",
        ),
        RegisterDefinition(
            name="left_motor_servo_command_pulses",
            offset=23,
            module_address="4:0008",
            description="Servo control: commanded pulse count for the Left Motor.",
            source="p.411",
        ),
        RegisterDefinition(
            name="left_motor_servo_command_word",
            offset=24,
            module_address="4:0009",
            description="Servo control: command word for the Left Motor.",
            source="p.411",
        ),
        RegisterDefinition(
            name="right_motor_servo_command_pulses",
            offset=25,
            module_address="4:0013",
            description="Servo control: commanded pulse count for the Right Motor.",
            source="p.411",
        ),
        RegisterDefinition(
            name="right_motor_servo_command_word",
            offset=26,
            module_address="4:0014",
            description="Servo control: command word for the Right Motor.",
            source="p.412",
        ),
    ),
)


# Motor Status (left_motor_status / right_motor_status) fault bits, manual pp. 399-402.
MOTOR_STATUS_FAULT_BITS: dict[int, str] = {
    5: "board_overheat",
    6: "over_voltage",
    7: "low_voltage",
    8: "motor_overheated",
    9: "over_current",
    10: "short_circuit",
    11: "motor_not_connected",
    12: "overloaded",
    13: "stalled",
    14: "sensor_error",
    15: "motor_not_used",
}

# Motor Rotation Status, bits (1, 0) of left_motor_status / right_motor_status, manual p.400.
MOTOR_ROTATION_STATUS: dict[tuple[int, int], str] = {
    (0, 0): "stopped_braking",
    (0, 1): "running_ccw",
    (1, 0): "running_cw",
    (1, 1): "stopped_free_brake",
}

# ConveyStop Status Word bits, manual p.396.
CONVEYSTOP_STATUS_BITS: dict[int, str] = {
    5: "stop_from_other_group_member",
    6: "stop_lost_communication_connection",
    7: "stop_lost_plc_connection",
    8: "stop_local_left_control_port",
    9: "stop_local_right_control_port",
    10: "stop_from_plc_command",
}
