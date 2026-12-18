"""Tests for acquisition.polling_manager (Phase 3).

Uses the simulated controller so no real hardware is involved.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from pytestqt.qtbot import QtBot

from conveylinx_monitor.acquisition.data_processor import ControllerSnapshot
from conveylinx_monitor.acquisition.polling_manager import PollingManager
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
        1900,
    )
    controller.set_register(
        INPUT_ASSEMBLY.base_offset + INPUT_ASSEMBLY.register("module_voltage").offset,
        23500,
    )
    controller.set_register(
        INPUT_ASSEMBLY.base_offset + INPUT_ASSEMBLY.register("left_motor_status").offset,
        0b10,  # running_cw
    )
    controller.start()
    try:
        yield controller
    finally:
        controller.stop()


@pytest.fixture
def manager(qtbot: QtBot) -> Iterator[PollingManager]:
    mgr = PollingManager(
        polling_interval_ms=POLL_INTERVAL_MS,
        reconnect_interval_ms=RECONNECT_INTERVAL_MS,
    )
    try:
        yield mgr
    finally:
        mgr.shutdown()


def test_polling_manager_emits_engineering_unit_snapshot(
    qtbot: QtBot, manager: PollingManager, simulated_controller: SimulatedController
) -> None:
    with qtbot.waitSignal(manager.controller_connected, timeout=SIGNAL_TIMEOUT_MS):
        manager.add_controller(simulated_controller.host, simulated_controller.port)

    with qtbot.waitSignal(manager.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS) as blocker:
        pass

    ip_address, snapshot = blocker.args
    assert ip_address == simulated_controller.host
    assert isinstance(snapshot, ControllerSnapshot)
    assert snapshot.left_motor.current_amps == pytest.approx(1.9)
    assert snapshot.left_motor.running is True
    assert snapshot.module_voltage_volts == pytest.approx(23.5)


def test_polling_manager_tracks_latest_snapshot(
    qtbot: QtBot, manager: PollingManager, simulated_controller: SimulatedController
) -> None:
    assert manager.latest_snapshot(simulated_controller.host) is None

    with qtbot.waitSignal(manager.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
        manager.add_controller(simulated_controller.host, simulated_controller.port)

    snapshot = manager.latest_snapshot(simulated_controller.host)
    assert snapshot is not None
    assert snapshot.left_motor.current_amps == pytest.approx(1.9)


def test_polling_manager_forwards_disconnect(
    qtbot: QtBot, manager: PollingManager, simulated_controller: SimulatedController
) -> None:
    with qtbot.waitSignal(manager.controller_connected, timeout=SIGNAL_TIMEOUT_MS):
        manager.add_controller(simulated_controller.host, simulated_controller.port)

    with qtbot.waitSignal(manager.controller_disconnected, timeout=SIGNAL_TIMEOUT_MS):
        simulated_controller.stop()
