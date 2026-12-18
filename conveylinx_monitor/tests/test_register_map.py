"""Tests for communication.register_map (Phase 2)."""

from __future__ import annotations

import pytest

from conveylinx_monitor.communication.register_map import (
    INPUT_ASSEMBLY,
    KNOWN_FIRMWARE_VERSION,
    KNOWN_HARDWARE_REVISION,
    OUTPUT_ASSEMBLY,
    SLAVE_MODE_SPEED_CONTROL_SUPPORTED,
    Assembly,
    RegisterDefinition,
    modbus_address_to_offset,
)


def test_modbus_address_to_offset_converts_1_based_to_0_based() -> None:
    assert modbus_address_to_offset("4:0001") == 0
    assert modbus_address_to_offset("4:1700") == 1699
    assert modbus_address_to_offset("4:1800") == 1799


def test_modbus_address_to_offset_rejects_non_holding_register_notation() -> None:
    with pytest.raises(ValueError):
        modbus_address_to_offset("3:1700")


def test_input_assembly_base_offset_matches_manual() -> None:
    # Manual p.391: input assembly starts at 4:1700.
    assert INPUT_ASSEMBLY.base_offset == 1699


def test_output_assembly_base_offset_matches_manual() -> None:
    # Manual p.407: output assembly starts at 4:1800.
    assert OUTPUT_ASSEMBLY.base_offset == 1799


@pytest.mark.parametrize("assembly", [INPUT_ASSEMBLY, OUTPUT_ASSEMBLY])
def test_assembly_offsets_are_contiguous_and_unique(assembly: Assembly) -> None:
    offsets = sorted(reg.offset for reg in assembly.registers)
    assert offsets == list(range(assembly.length))


def test_assembly_rejects_duplicate_offsets() -> None:
    with pytest.raises(ValueError):
        Assembly(
            name="broken",
            base_address="4:0001",
            length=2,
            registers=(
                RegisterDefinition(name="a", offset=0, description=""),
                RegisterDefinition(name="b", offset=0, description=""),
            ),
        )


def test_assembly_rejects_offset_beyond_length() -> None:
    with pytest.raises(ValueError):
        Assembly(
            name="broken",
            base_address="4:0001",
            length=1,
            registers=(RegisterDefinition(name="a", offset=5, description=""),),
        )


def test_known_input_registers_match_manual_addresses() -> None:
    # Spot-check a handful of registers against the manual (pp. 391-401).
    assert INPUT_ASSEMBLY.register("left_motor_current").module_address == "4:0055"
    assert INPUT_ASSEMBLY.register("left_motor_current").offset == 4
    assert INPUT_ASSEMBLY.register("right_motor_status").module_address == "4:0082"
    assert INPUT_ASSEMBLY.register("right_motor_status").offset == 11
    assert INPUT_ASSEMBLY.register("module_voltage").module_address == "4:0024"


def test_known_output_registers_match_manual_addresses() -> None:
    # Spot-check a handful of registers against the manual (pp. 407-418).
    assert OUTPUT_ASSEMBLY.register("left_motor_run_reverse").module_address == "4:0260"
    assert OUTPUT_ASSEMBLY.register("left_motor_speed_reference").module_address == "4:0040"
    assert OUTPUT_ASSEMBLY.register("right_motor_speed_reference").module_address == "4:0064"


def test_value_at_extracts_named_register_from_raw_read() -> None:
    raw = list(range(INPUT_ASSEMBLY.length))
    assert INPUT_ASSEMBLY.value_at("left_motor_current", raw) == 4
    assert INPUT_ASSEMBLY.value_at("right_motor_status", raw) == 11


def test_register_lookup_raises_for_unknown_name() -> None:
    with pytest.raises(KeyError):
        INPUT_ASSEMBLY.register("does_not_exist")


def test_known_deployment_firmware_below_slave_mode_threshold() -> None:
    # Engineer-confirmed deployment: firmware 4.25, hardware revision 8.
    # The manual gates Slave Mode speed control behind firmware 4.27/5.07+,
    # which this deployment's firmware does not meet.
    assert KNOWN_FIRMWARE_VERSION == "4.25"
    assert KNOWN_HARDWARE_REVISION == 8
    assert SLAVE_MODE_SPEED_CONTROL_SUPPORTED is False
