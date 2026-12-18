"""Tests for communication.controller_manager (Phase 2).

Uses the simulated controller so no real hardware is involved, and uses
short polling/reconnect intervals so the tests run quickly.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from pytestqt.qtbot import QtBot

from conveylinx_monitor.communication.controller_manager import ControllerManager
from conveylinx_monitor.communication.register_map import INPUT_ASSEMBLY
from conveylinx_monitor.communication.simulated_controller import SimulatedController

POLL_INTERVAL_MS = 100
RECONNECT_INTERVAL_MS = 200
SIGNAL_TIMEOUT_MS = 5000


@pytest.fixture
def simulated_controller() -> Iterator[SimulatedController]:
    controller = SimulatedController()
    controller.set_register(
        INPUT_ASSEMBLY.base_offset + INPUT_ASSEMBLY.register("left_motor_current").offset,
        1234,
    )
    controller.start()
    try:
        yield controller
    finally:
        controller.stop()


@pytest.fixture
def manager(qtbot: QtBot) -> Iterator[ControllerManager]:
    mgr = ControllerManager(
        polling_interval_ms=POLL_INTERVAL_MS,
        reconnect_interval_ms=RECONNECT_INTERVAL_MS,
    )
    try:
        yield mgr
    finally:
        mgr.shutdown()


def test_manager_connects_and_reads_input_assembly(
    qtbot: QtBot, manager: ControllerManager, simulated_controller: SimulatedController
) -> None:
    with qtbot.waitSignal(manager.controller_connected, timeout=SIGNAL_TIMEOUT_MS):
        manager.add_controller(simulated_controller.host, simulated_controller.port)

    with qtbot.waitSignal(manager.input_assembly_read, timeout=SIGNAL_TIMEOUT_MS) as blocker:
        pass
    ip_address, registers, timestamp = blocker.args
    assert ip_address == simulated_controller.host
    assert INPUT_ASSEMBLY.value_at("left_motor_current", registers) == 1234
    assert timestamp is not None


def test_manager_reports_disconnect_when_controller_goes_away(
    qtbot: QtBot, manager: ControllerManager, simulated_controller: SimulatedController
) -> None:
    with qtbot.waitSignal(manager.controller_connected, timeout=SIGNAL_TIMEOUT_MS):
        manager.add_controller(simulated_controller.host, simulated_controller.port)

    with qtbot.waitSignal(manager.controller_disconnected, timeout=SIGNAL_TIMEOUT_MS):
        simulated_controller.stop()


def test_manager_handles_one_bad_and_one_good_controller_independently(
    qtbot: QtBot, manager: ControllerManager, simulated_controller: SimulatedController
) -> None:
    # Unreachable controller (distinct loopback address) must not prevent the
    # healthy one from connecting. Controllers are keyed by IP address, so a
    # distinct address is used here rather than a different port on the same host.
    with qtbot.waitSignal(manager.controller_connected, timeout=SIGNAL_TIMEOUT_MS) as blocker:
        manager.add_controller("127.0.0.2", port=1)  # nothing listens on port 1
        manager.add_controller(simulated_controller.host, simulated_controller.port)

    assert blocker.args[0] == simulated_controller.host
