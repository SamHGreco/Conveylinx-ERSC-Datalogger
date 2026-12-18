"""Tests for gui.motor_control.MotorControlTab (registry-based, Phase 4 extension).

Uses the simulated controller so no real hardware is involved.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from pytestqt.qtbot import QtBot

from conveylinx_monitor.communication.simulated_controller import SimulatedController
from conveylinx_monitor.gui.controller_session import ControllerSessionRegistry
from conveylinx_monitor.gui.motor_control import MotorControlTab
from conveylinx_monitor.utilities.configuration import ApplicationConfig, ControllerConfig

SIGNAL_TIMEOUT_MS = 5000


@pytest.fixture
def simulated_controller() -> Iterator[SimulatedController]:
    controller = SimulatedController()
    controller.start()
    try:
        yield controller
    finally:
        controller.stop()


@pytest.fixture
def registry(qtbot: QtBot) -> Iterator[ControllerSessionRegistry]:
    app_config = ApplicationConfig(hardware_commands_enabled=True, polling_interval_ms=100)
    reg = ControllerSessionRegistry(app_config)
    try:
        yield reg
    finally:
        reg.shutdown()


@pytest.fixture
def tab(qtbot: QtBot, registry: ControllerSessionRegistry) -> MotorControlTab:
    widget = MotorControlTab(registry)
    qtbot.addWidget(widget)
    return widget


def test_mode_banner_reflects_hardware_commands_enabled(tab: MotorControlTab) -> None:
    assert "HARDWARE COMMANDS ENABLED" in tab.mode_label.text()


def test_mode_banner_shows_disabled_by_default(qtbot: QtBot) -> None:
    # Regression test for the fixed safety-gate bug: the banner (and the
    # underlying gate) must reflect hardware_commands_enabled alone, not
    # simulation_mode, which defaults to True but no longer bypasses anything.
    default_config = ApplicationConfig()
    assert default_config.hardware_commands_enabled is False
    registry = ControllerSessionRegistry(default_config)
    widget = MotorControlTab(registry)
    qtbot.addWidget(widget)
    try:
        assert "disabled" in widget.mode_label.text().lower()
        assert "SIMULATION" not in widget.mode_label.text()
    finally:
        registry.shutdown()


def test_placeholder_shown_before_any_controller_connected(tab: MotorControlTab) -> None:
    assert tab._placeholder.isHidden() is False  # noqa: SLF001 - test introspection
    assert tab.view is None


def test_connecting_a_controller_builds_a_working_view(
    qtbot: QtBot, tab: MotorControlTab, registry: ControllerSessionRegistry, simulated_controller: SimulatedController
) -> None:
    controller_config = ControllerConfig(
        ip_address=simulated_controller.host,
        port=simulated_controller.port,
        name="Test Controller",
        operating_mode="PLC I/O",
    )
    session = registry.add(controller_config)

    with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
        assert session.start()

    assert tab.view is not None
    assert tab.view.left_panel.stop_button.isEnabled() is True


def test_tab_created_after_session_already_connected_picks_it_up(
    qtbot: QtBot, registry: ControllerSessionRegistry, simulated_controller: SimulatedController
) -> None:
    controller_config = ControllerConfig(
        ip_address=simulated_controller.host,
        port=simulated_controller.port,
        operating_mode="PLC I/O",
    )
    session = registry.add(controller_config)
    with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
        assert session.start()

    late_tab = MotorControlTab(registry)
    qtbot.addWidget(late_tab)

    assert late_tab.view is not None
    assert late_tab.view.left_panel.stop_button.isEnabled() is True


def test_removing_the_selected_session_clears_the_view(
    qtbot: QtBot, tab: MotorControlTab, registry: ControllerSessionRegistry, simulated_controller: SimulatedController
) -> None:
    controller_config = ControllerConfig(
        ip_address=simulated_controller.host,
        port=simulated_controller.port,
        operating_mode="PLC I/O",
    )
    session = registry.add(controller_config)
    with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
        assert session.start()
    assert tab.view is not None

    registry.remove(controller_config.ip_address)

    assert tab.controller_combo.count() == 0
