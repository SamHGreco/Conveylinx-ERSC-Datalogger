"""Tests for gui.controller_session (ControllerSession / ControllerSessionRegistry).

Uses the simulated controller so no real hardware is involved.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from pytestqt.qtbot import QtBot

from conveylinx_monitor.communication.register_map import INPUT_ASSEMBLY
from conveylinx_monitor.communication.simulated_controller import SimulatedController
from conveylinx_monitor.control.command_manager import CommandOutcome
from conveylinx_monitor.control.motor_controller import MotorSide
from conveylinx_monitor.gui.controller_session import ControllerSession, ControllerSessionRegistry
from conveylinx_monitor.utilities.configuration import ApplicationConfig, ControllerConfig

SIGNAL_TIMEOUT_MS = 5000


@pytest.fixture
def simulated_controller() -> Iterator[SimulatedController]:
    controller = SimulatedController()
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
def app_config() -> ApplicationConfig:
    return ApplicationConfig(hardware_commands_enabled=True, polling_interval_ms=100)


@pytest.fixture
def controller_config(simulated_controller: SimulatedController) -> ControllerConfig:
    return ControllerConfig(
        ip_address=simulated_controller.host,
        port=simulated_controller.port,
        name="Test Controller",
        operating_mode="PLC I/O",
    )


def test_command_manager_available_before_start(app_config: ApplicationConfig, controller_config: ControllerConfig) -> None:
    # Regression test: command_manager must exist immediately, before start()
    # is called, since GUI code may react to session_added synchronously
    # (see gui.controller_session module docstring).
    session = ControllerSession(controller_config, app_config)
    assert session.command_manager is not None


def test_start_connects_and_emits_signals(
    qtbot: QtBot, app_config: ApplicationConfig, controller_config: ControllerConfig
) -> None:
    session = ControllerSession(controller_config, app_config)
    try:
        with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
            assert session.start()
        assert session.connected is True

        with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS) as blocker:
            pass
        snapshot = blocker.args[0]
        assert snapshot.left_motor.running is True
    finally:
        session.stop()


def test_command_manager_reflects_connection_state(
    qtbot: QtBot, app_config: ApplicationConfig, controller_config: ControllerConfig
) -> None:
    session = ControllerSession(controller_config, app_config)
    try:
        with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
            assert session.start()
        with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
            pass

        record = session.command_manager.request_stop(MotorSide.LEFT)
        assert record.outcome is CommandOutcome.BLOCKED
        assert "already commanded stopped" in record.details
        # i.e. validation ran at all, proving set_connected(True) propagated.
    finally:
        session.stop()


def test_request_stop_all_motors_issues_stop_for_both_sides(
    qtbot: QtBot, app_config: ApplicationConfig, controller_config: ControllerConfig
) -> None:
    session = ControllerSession(controller_config, app_config)
    try:
        with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
            assert session.start()
        with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
            pass

        # CommandedState starts at running=False regardless of the
        # simulated device's actual status, so Start the left motor first
        # to make the subsequent Stop a real (non-duplicate) command.
        start_record = session.command_manager.request_start(MotorSide.LEFT)
        assert start_record.outcome is CommandOutcome.ACCEPTED

        session.request_stop_all_motors()

        left_records = [r for r in session.command_manager.history if r.side == MotorSide.LEFT]
        assert left_records[-1].command_type.value == "stop"
        assert left_records[-1].outcome is CommandOutcome.ACCEPTED
    finally:
        session.stop()


def test_request_stop_all_motors_is_safe_when_never_started(
    app_config: ApplicationConfig, controller_config: ControllerConfig
) -> None:
    session = ControllerSession(controller_config, app_config)
    session.request_stop_all_motors()  # must not raise


def test_registry_add_and_remove(
    qtbot: QtBot, app_config: ApplicationConfig, controller_config: ControllerConfig
) -> None:
    registry = ControllerSessionRegistry(app_config)
    try:
        with qtbot.waitSignal(registry.session_added, timeout=SIGNAL_TIMEOUT_MS):
            session = registry.add(controller_config)
        assert registry.sessions[controller_config.ip_address] is session

        with qtbot.waitSignal(registry.session_removed, timeout=SIGNAL_TIMEOUT_MS):
            registry.remove(controller_config.ip_address)
        assert controller_config.ip_address not in registry.sessions
    finally:
        registry.shutdown()


def test_registry_stop_all_motors_reaches_every_session(
    qtbot: QtBot, app_config: ApplicationConfig, controller_config: ControllerConfig
) -> None:
    registry = ControllerSessionRegistry(app_config)
    try:
        session = registry.add(controller_config)
        with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
            assert session.start()
        with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
            pass

        start_record = session.command_manager.request_start(MotorSide.LEFT)
        assert start_record.outcome is CommandOutcome.ACCEPTED

        registry.stop_all_motors()

        left_records = [r for r in session.command_manager.history if r.side == MotorSide.LEFT]
        assert left_records[-1].command_type.value == "stop"
        assert left_records[-1].outcome is CommandOutcome.ACCEPTED
    finally:
        registry.shutdown()


def test_set_hardware_commands_enabled_updates_existing_sessions(
    qtbot: QtBot, controller_config: ControllerConfig
) -> None:
    # Start disabled, independent of the app_config fixture's default.
    app_config = ApplicationConfig(hardware_commands_enabled=False, polling_interval_ms=100)
    registry = ControllerSessionRegistry(app_config)
    try:
        session = registry.add(controller_config)
        with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
            assert session.start()
        with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
            pass

        blocked = session.command_manager.request_start(MotorSide.LEFT)
        assert blocked.outcome is CommandOutcome.BLOCKED

        registry.set_hardware_commands_enabled(True)
        assert app_config.hardware_commands_enabled is True
        assert session.command_manager.hardware_commands_enabled is True

        accepted = session.command_manager.request_start(MotorSide.LEFT)
        assert accepted.outcome is CommandOutcome.ACCEPTED
    finally:
        registry.shutdown()
