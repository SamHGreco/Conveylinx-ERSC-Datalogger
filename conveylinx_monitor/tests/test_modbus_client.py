"""Tests for communication.modbus_client, using the simulated controller
(Phase 2). No real hardware is used.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from conveylinx_monitor.communication.modbus_client import ModbusClient, ModbusReadError
from conveylinx_monitor.communication.register_map import INPUT_ASSEMBLY
from conveylinx_monitor.communication.simulated_controller import SimulatedController


@pytest.fixture
def simulated_controller() -> Iterator[SimulatedController]:
    controller = SimulatedController()
    # Populate the input assembly with known values at their documented offsets.
    controller.set_registers(
        INPUT_ASSEMBLY.base_offset,
        [0] * INPUT_ASSEMBLY.length,
    )
    controller.set_register(
        INPUT_ASSEMBLY.base_offset + INPUT_ASSEMBLY.register("left_motor_current").offset,
        1900,
    )
    controller.set_register(
        INPUT_ASSEMBLY.base_offset + INPUT_ASSEMBLY.register("module_voltage").offset,
        23500,
    )
    controller.start()
    try:
        yield controller
    finally:
        controller.stop()


def test_read_assembly_returns_values_at_correct_offsets(simulated_controller: SimulatedController) -> None:
    client = ModbusClient(simulated_controller.host, simulated_controller.port, timeout=2.0)
    assert client.connect()
    try:
        registers = client.read_assembly(INPUT_ASSEMBLY)
        assert len(registers) == INPUT_ASSEMBLY.length
        assert INPUT_ASSEMBLY.value_at("left_motor_current", registers) == 1900
        assert INPUT_ASSEMBLY.value_at("module_voltage", registers) == 23500
    finally:
        client.close()


def test_read_assembly_raises_when_not_connected() -> None:
    # Use a port nothing is listening on.
    client = ModbusClient("127.0.0.1", port=1, timeout=0.5)
    with pytest.raises(ModbusReadError):
        client.read_assembly(INPUT_ASSEMBLY)


def test_client_reports_connected_state(simulated_controller: SimulatedController) -> None:
    client = ModbusClient(simulated_controller.host, simulated_controller.port, timeout=2.0)
    assert not client.connected
    assert client.connect()
    assert client.connected
    client.close()
