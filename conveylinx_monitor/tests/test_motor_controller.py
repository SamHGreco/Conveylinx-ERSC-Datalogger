"""Tests for control.motor_controller (Phase 4).

Uses the simulated controller so no real hardware is involved.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from conveylinx_monitor.communication.modbus_client import ModbusClient
from conveylinx_monitor.communication.register_map import OUTPUT_ASSEMBLY, modbus_address_to_offset
from conveylinx_monitor.communication.simulated_controller import SimulatedController
from conveylinx_monitor.control.motor_controller import (
    BrakeMethod,
    Direction,
    MotorController,
    MotorSide,
    SpeedControlMethod,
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


def _run_reverse_address(side: MotorSide) -> int:
    name = "left_motor_run_reverse" if side is MotorSide.LEFT else "right_motor_run_reverse"
    return modbus_address_to_offset(OUTPUT_ASSEMBLY.register(name).module_address)


def _speed_reference_address(side: MotorSide) -> int:
    name = "left_motor_speed_reference" if side is MotorSide.LEFT else "right_motor_speed_reference"
    return modbus_address_to_offset(OUTPUT_ASSEMBLY.register(name).module_address)


def _brake_method_address(side: MotorSide) -> int:
    name = "left_motor_brake_method" if side is MotorSide.LEFT else "right_motor_brake_method"
    return modbus_address_to_offset(OUTPUT_ASSEMBLY.register(name).module_address)


def _speed_control_method_address(side: MotorSide) -> int:
    name = "left_motor_speed_control_method" if side is MotorSide.LEFT else "right_motor_speed_control_method"
    return modbus_address_to_offset(OUTPUT_ASSEMBLY.register(name).module_address)


def _acceleration_address(side: MotorSide) -> int:
    name = "left_motor_acceleration_ramp" if side is MotorSide.LEFT else "right_motor_acceleration_ramp"
    return modbus_address_to_offset(OUTPUT_ASSEMBLY.register(name).module_address)


def _deceleration_address(side: MotorSide) -> int:
    name = "left_motor_deceleration_ramp" if side is MotorSide.LEFT else "right_motor_deceleration_ramp"
    return modbus_address_to_offset(OUTPUT_ASSEMBLY.register(name).module_address)


def test_start_writes_run_bit(client: ModbusClient) -> None:
    motor = MotorController(client, MotorSide.LEFT)
    motor.start()
    assert motor.commanded.running is True
    assert client.read_register(_run_reverse_address(MotorSide.LEFT)) == 0b1


def test_stop_writes_zero(client: ModbusClient) -> None:
    motor = MotorController(client, MotorSide.LEFT)
    motor.start()
    motor.stop()
    assert motor.commanded.running is False
    assert client.read_register(_run_reverse_address(MotorSide.LEFT)) == 0


def test_set_direction_sets_bit8_when_not_installed_reversed(client: ModbusClient) -> None:
    motor = MotorController(client, MotorSide.RIGHT, installed_reversed=False)
    motor.set_direction(Direction.REVERSE)
    assert motor.commanded.direction is Direction.REVERSE
    assert client.read_register(_run_reverse_address(MotorSide.RIGHT)) == (1 << 8)


def test_set_direction_forward_is_configured_direction_bit_zero(client: ModbusClient) -> None:
    motor = MotorController(client, MotorSide.RIGHT, installed_reversed=False)
    motor.set_direction(Direction.FORWARD)
    assert client.read_register(_run_reverse_address(MotorSide.RIGHT)) == 0


def test_installed_reversed_flips_the_direction_bit(client: ModbusClient) -> None:
    motor = MotorController(client, MotorSide.LEFT, installed_reversed=True)
    motor.set_direction(Direction.FORWARD)
    # Installed reversed: logical FORWARD now needs the "opposite of
    # configured direction" bit set.
    assert client.read_register(_run_reverse_address(MotorSide.LEFT)) == (1 << 8)

    motor.set_direction(Direction.REVERSE)
    assert client.read_register(_run_reverse_address(MotorSide.LEFT)) == 0


def test_run_and_direction_bits_combine_in_one_register(client: ModbusClient) -> None:
    motor = MotorController(client, MotorSide.LEFT)
    motor.set_direction(Direction.REVERSE)
    motor.start()
    # Starting must not clobber the previously-commanded direction bit.
    assert client.read_register(_run_reverse_address(MotorSide.LEFT)) == (0b1 | (1 << 8))


def test_set_speed_writes_value(client: ModbusClient) -> None:
    motor = MotorController(client, MotorSide.RIGHT)
    motor.set_speed(400)
    assert motor.commanded.speed_reference == 400
    assert client.read_register(_speed_reference_address(MotorSide.RIGHT)) == 400


def test_set_speed_rejects_out_of_range() -> None:
    motor = MotorController(client=None, side=MotorSide.LEFT)  # no I/O should happen
    with pytest.raises(ValueError):
        motor.set_speed(1001)
    with pytest.raises(ValueError):
        motor.set_speed(-1)


def test_set_brake_method_writes_value(client: ModbusClient) -> None:
    motor = MotorController(client, MotorSide.LEFT)
    motor.set_brake_method(BrakeMethod.STANDARD)
    assert motor.commanded.brake_method is BrakeMethod.STANDARD
    assert client.read_register(_brake_method_address(MotorSide.LEFT)) == 1


def test_set_speed_control_method_writes_low_byte_only(client: ModbusClient) -> None:
    motor = MotorController(client, MotorSide.RIGHT)
    motor.set_speed_control_method(SpeedControlMethod.OPEN_LOOP)
    assert motor.commanded.speed_control_method is SpeedControlMethod.OPEN_LOOP
    # High byte (Slave Mode) must always be 0 — unsupported on this
    # deployment's firmware.
    assert client.read_register(_speed_control_method_address(MotorSide.RIGHT)) == 1


def test_set_acceleration_writes_milliseconds(client: ModbusClient) -> None:
    motor = MotorController(client, MotorSide.LEFT)
    motor.set_acceleration_ms(900)
    assert motor.commanded.acceleration_ms == 900
    assert client.read_register(_acceleration_address(MotorSide.LEFT)) == 900


def test_set_acceleration_rejects_out_of_range() -> None:
    motor = MotorController(client=None, side=MotorSide.LEFT)
    with pytest.raises(ValueError):
        motor.set_acceleration_ms(29)  # below documented minimum (30), and not the 0 sentinel
    with pytest.raises(ValueError):
        motor.set_acceleration_ms(10001)


def test_set_acceleration_allows_zero_as_no_change_sentinel(client: ModbusClient) -> None:
    motor = MotorController(client, MotorSide.LEFT)
    motor.set_acceleration_ms(0)
    assert client.read_register(_acceleration_address(MotorSide.LEFT)) == 0


def test_set_deceleration_writes_milliseconds(client: ModbusClient) -> None:
    motor = MotorController(client, MotorSide.RIGHT)
    motor.set_deceleration_ms(500)
    assert motor.commanded.deceleration_ms == 500
    assert client.read_register(_deceleration_address(MotorSide.RIGHT)) == 500


def test_set_deceleration_rejects_out_of_range() -> None:
    motor = MotorController(client=None, side=MotorSide.LEFT)
    with pytest.raises(ValueError):
        motor.set_deceleration_ms(10001)
    with pytest.raises(ValueError):
        motor.set_deceleration_ms(-1)

