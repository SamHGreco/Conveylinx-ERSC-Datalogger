"""Tests for gui.live_trends.LiveTrendsTab (Phase 8).

Uses the simulated controller so no real hardware is involved.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from pytestqt.qtbot import QtBot

from conveylinx_monitor.communication.register_map import INPUT_ASSEMBLY
from conveylinx_monitor.communication.simulated_controller import SimulatedController
from conveylinx_monitor.control.motor_controller import MotorSide
from conveylinx_monitor.gui.controller_session import ControllerSessionRegistry
from conveylinx_monitor.gui.live_trends import LiveTrendsTab
from conveylinx_monitor.utilities.configuration import ApplicationConfig, ControllerConfig

SIGNAL_TIMEOUT_MS = 5000


@pytest.fixture
def simulated_controller() -> Iterator[SimulatedController]:
    controller = SimulatedController()
    controller.set_register(
        INPUT_ASSEMBLY.base_offset + INPUT_ASSEMBLY.register("left_motor_current").offset,
        1900,
    )
    controller.start()
    try:
        yield controller
    finally:
        controller.stop()


@pytest.fixture
def registry() -> Iterator[ControllerSessionRegistry]:
    app_config = ApplicationConfig(hardware_commands_enabled=True, polling_interval_ms=100)
    reg = ControllerSessionRegistry(app_config)
    try:
        yield reg
    finally:
        reg.shutdown()


@pytest.fixture
def trends(qtbot: QtBot, registry: ControllerSessionRegistry) -> LiveTrendsTab:
    widget = LiveTrendsTab(registry)
    qtbot.addWidget(widget)
    return widget


def test_connecting_adds_combo_entries_and_auto_selects_first(
    qtbot: QtBot, trends: LiveTrendsTab, registry: ControllerSessionRegistry, simulated_controller: SimulatedController
) -> None:
    controller_config = ControllerConfig(
        ip_address=simulated_controller.host, port=simulated_controller.port, operating_mode="PLC I/O"
    )
    session = registry.add(controller_config)
    with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
        assert session.start()

    assert trends.motor_combo.count() == 2
    assert trends._selected_key == (simulated_controller.host, MotorSide.LEFT)  # noqa: SLF001


def test_snapshot_appends_to_selected_series(
    qtbot: QtBot, trends: LiveTrendsTab, registry: ControllerSessionRegistry, simulated_controller: SimulatedController
) -> None:
    controller_config = ControllerConfig(
        ip_address=simulated_controller.host, port=simulated_controller.port, operating_mode="PLC I/O"
    )
    session = registry.add(controller_config)
    with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
        assert session.start()
    with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
        pass

    key = (simulated_controller.host, MotorSide.LEFT)
    assert len(trends._series[key]["current"]) >= 1  # noqa: SLF001
    assert trends._series[key]["current"][-1] == pytest.approx(1.9)  # noqa: SLF001


def test_pause_stops_live_redraw_but_keeps_collecting(
    qtbot: QtBot, trends: LiveTrendsTab, registry: ControllerSessionRegistry, simulated_controller: SimulatedController
) -> None:
    controller_config = ControllerConfig(
        ip_address=simulated_controller.host, port=simulated_controller.port, operating_mode="PLC I/O"
    )
    session = registry.add(controller_config)
    with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
        assert session.start()

    trends.pause_button.setChecked(True)
    assert trends._paused is True  # noqa: SLF001

    with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
        pass

    key = (simulated_controller.host, MotorSide.LEFT)
    assert len(trends._series[key]["current"]) >= 1  # noqa: SLF001
    # The plotted curve must not have been updated while paused.
    xs, _ys = trends.current_curve.getData()
    assert xs is None or len(xs) == 0


def test_removing_session_clears_combo_entries(
    qtbot: QtBot, trends: LiveTrendsTab, registry: ControllerSessionRegistry, simulated_controller: SimulatedController
) -> None:
    controller_config = ControllerConfig(
        ip_address=simulated_controller.host, port=simulated_controller.port, operating_mode="PLC I/O"
    )
    session = registry.add(controller_config)
    with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
        assert session.start()
    assert trends.motor_combo.count() == 2

    registry.remove(controller_config.ip_address)
    assert trends.motor_combo.count() == 0
