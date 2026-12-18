"""Tests for acquisition.data_processor (Phase 3)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from conveylinx_monitor.acquisition.data_processor import (
    DEPLOYED_MOTOR,
    MECHANICAL_SPEED_CONVERSION_VERIFIED,
    decode_convey_stop,
    decode_motor_measurement,
    decode_motor_status,
    estimate_mechanical_frequency_hz_senergy,
    process_input_assembly,
)
from conveylinx_monitor.communication.register_map import INPUT_ASSEMBLY


def test_decode_motor_status_stopped_braking() -> None:
    rotation_status, running, digital_mode, faults = decode_motor_status(0b000)
    assert rotation_status == "stopped_braking"
    assert running is False
    assert digital_mode is False
    assert faults == frozenset()


def test_decode_motor_status_running_ccw() -> None:
    rotation_status, running, digital_mode, faults = decode_motor_status(0b01)
    assert rotation_status == "running_ccw"
    assert running is True


def test_decode_motor_status_running_cw() -> None:
    rotation_status, running, _digital_mode, _faults = decode_motor_status(0b10)
    assert rotation_status == "running_cw"
    assert running is True


def test_decode_motor_status_stopped_free_brake() -> None:
    rotation_status, running, _digital_mode, _faults = decode_motor_status(0b11)
    assert rotation_status == "stopped_free_brake"
    assert running is False


def test_decode_motor_status_digital_mode_bit() -> None:
    _rotation_status, _running, digital_mode, _faults = decode_motor_status(1 << 2)
    assert digital_mode is True


@pytest.mark.parametrize(
    ("bit", "expected_fault"),
    [
        (5, "board_overheat"),
        (6, "over_voltage"),
        (7, "low_voltage"),
        (8, "motor_overheated"),
        (9, "over_current"),
        (10, "short_circuit"),
        (11, "motor_not_connected"),
        (12, "overloaded"),
        (13, "stalled"),
        (14, "sensor_error"),
        (15, "motor_not_used"),
    ],
)
def test_decode_motor_status_fault_bits(bit: int, expected_fault: str) -> None:
    _rotation_status, _running, _digital_mode, faults = decode_motor_status(1 << bit)
    assert faults == frozenset({expected_fault})


def test_decode_motor_status_multiple_simultaneous_faults() -> None:
    status_word = (1 << 9) | (1 << 13)  # over_current + stalled
    _rotation_status, _running, _digital_mode, faults = decode_motor_status(status_word)
    assert faults == frozenset({"over_current", "stalled"})


def test_decode_motor_measurement_scales_current_and_splits_temperature() -> None:
    measurement = decode_motor_measurement(
        current_raw=1900,
        frequency_raw=300,
        temperature_raw=(42 << 8) | 39,
        status_raw=0b10,  # running_cw
    )
    assert measurement.current_amps == pytest.approx(1.9)
    assert measurement.frequency_hz == 300
    assert measurement.temperature_calculated_c == 42
    assert measurement.temperature_sensor_c == 39
    assert measurement.running is True
    assert measurement.has_fault is False


def test_decode_motor_measurement_reports_has_fault() -> None:
    measurement = decode_motor_measurement(
        current_raw=0, frequency_raw=0, temperature_raw=0, status_raw=1 << 9
    )
    assert measurement.has_fault is True
    assert "over_current" in measurement.faults


def test_decode_convey_stop_no_reasons() -> None:
    active, reasons = decode_convey_stop(0)
    assert active is False
    assert reasons == frozenset()


def test_decode_convey_stop_reports_reasons() -> None:
    active, reasons = decode_convey_stop((1 << 6) | (1 << 10))
    assert active is True
    assert reasons == frozenset({"stop_lost_communication_connection", "stop_from_plc_command"})


def test_process_input_assembly_builds_snapshot() -> None:
    registers = [0] * INPUT_ASSEMBLY.length
    registers[INPUT_ASSEMBLY.register("module_voltage").offset] = 23500
    registers[INPUT_ASSEMBLY.register("left_motor_current").offset] = 1900
    registers[INPUT_ASSEMBLY.register("left_motor_status").offset] = 0b10  # running_cw
    registers[INPUT_ASSEMBLY.register("right_motor_current").offset] = 500
    timestamp = datetime(2026, 1, 1, tzinfo=timezone.utc)

    snapshot = process_input_assembly(registers, timestamp)

    assert snapshot.timestamp == timestamp
    assert snapshot.module_voltage_volts == pytest.approx(23.5)
    assert snapshot.convey_stop_active is False
    assert snapshot.left_motor.current_amps == pytest.approx(1.9)
    assert snapshot.left_motor.running is True
    assert snapshot.right_motor.current_amps == pytest.approx(0.5)
    assert snapshot.raw_registers == tuple(registers)


def test_process_input_assembly_rejects_wrong_length() -> None:
    with pytest.raises(ValueError):
        process_input_assembly([0] * (INPUT_ASSEMBLY.length - 1), datetime.now(timezone.utc))


def test_estimate_mechanical_frequency_hz_senergy() -> None:
    assert estimate_mechanical_frequency_hz_senergy(300) == pytest.approx(60.0)


def test_deployed_motor_is_itoh_denki_not_senergy() -> None:
    # Engineer-confirmed deployment: Itoh Denki PM486FP-55-797-D-024-P2.
    assert DEPLOYED_MOTOR.full_part_number == "PM486FP-55-797-D-024-P2"
    assert DEPLOYED_MOTOR.model == "PM486FP"
    assert DEPLOYED_MOTOR.supply_voltage_vdc == 24
    # No mechanical-speed conversion has been verified for this motor, so
    # estimate_mechanical_frequency_hz_senergy (Senergy-only) must not be
    # used for it.
    assert MECHANICAL_SPEED_CONVERSION_VERIFIED is False
