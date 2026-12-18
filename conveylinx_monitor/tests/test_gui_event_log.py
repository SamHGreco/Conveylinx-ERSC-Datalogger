"""Tests for gui.event_log.EventLogTab (Phase 9).

Uses the simulated controller so no real hardware is involved.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta

import pytest
from pytestqt.qtbot import QtBot

from conveylinx_monitor.communication.register_map import INPUT_ASSEMBLY
from conveylinx_monitor.communication.simulated_controller import SimulatedController
from conveylinx_monitor.control.command_manager import CommandOutcome
from conveylinx_monitor.control.motor_controller import MotorSide
from conveylinx_monitor.gui.controller_session import ControllerSessionRegistry
from conveylinx_monitor.gui.event_log import EventLogTab
from conveylinx_monitor.utilities.configuration import ApplicationConfig, ControllerConfig

SIGNAL_TIMEOUT_MS = 5000

# over_current is bit 9 of left_motor_status/right_motor_status (manual pp. 399-402).
_OVER_CURRENT_BIT = 1 << 9


@pytest.fixture
def simulated_controller() -> Iterator[SimulatedController]:
    controller = SimulatedController()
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
def event_log(qtbot: QtBot, registry: ControllerSessionRegistry) -> EventLogTab:
    widget = EventLogTab(registry)
    qtbot.addWidget(widget)
    return widget


def _connect(qtbot: QtBot, registry: ControllerSessionRegistry, simulated_controller: SimulatedController):
    controller_config = ControllerConfig(
        ip_address=simulated_controller.host, port=simulated_controller.port, operating_mode="PLC I/O"
    )
    session = registry.add(controller_config)
    with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
        assert session.start()
    return session


def _rows(event_log: EventLogTab) -> list[tuple[str, ...]]:
    return [
        tuple(event_log.table.item(row, col).text() for col in range(event_log.table.columnCount()))
        for row in range(event_log.table.rowCount())
    ]


def test_connecting_logs_a_communication_event(
    qtbot: QtBot, event_log: EventLogTab, registry: ControllerSessionRegistry, simulated_controller: SimulatedController
) -> None:
    _connect(qtbot, registry, simulated_controller)
    rows = _rows(event_log)
    assert any(row[3] == "Communication" and row[5] == "CONNECTED" for row in rows)


def test_fault_activation_and_recovery_are_logged(
    qtbot: QtBot, event_log: EventLogTab, registry: ControllerSessionRegistry, simulated_controller: SimulatedController
) -> None:
    offset = INPUT_ASSEMBLY.base_offset + INPUT_ASSEMBLY.register("left_motor_status").offset
    session = _connect(qtbot, registry, simulated_controller)
    with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
        pass  # establish baseline (no faults) so the next change is a real transition

    simulated_controller.set_register(offset, _OVER_CURRENT_BIT)
    with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
        pass
    rows = _rows(event_log)
    assert any(
        row[3] == "Fault" and "Over Current" in row[4] and row[5] == "ACTIVE" and row[2] == "Left Motor"
        for row in rows
    )

    simulated_controller.set_register(offset, 0)
    with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
        pass
    rows = _rows(event_log)
    assert any(row[3] == "Fault" and "Over Current" in row[4] and row[5] == "CLEARED" for row in rows)


def test_command_escalation_updates_existing_row_rather_than_duplicating(
    qtbot: QtBot, event_log: EventLogTab, registry: ControllerSessionRegistry, simulated_controller: SimulatedController
) -> None:
    session = _connect(qtbot, registry, simulated_controller)
    with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
        pass

    # CommandManager's real achievement_timeout (5s, matching
    # DEFAULT_ACHIEVEMENT_TIMEOUT) is tuned for real hardware polling, not
    # for a shared, non-dedicated test machine where scheduling jitter can
    # occasionally exceed it, which would otherwise permanently lock the
    # outcome at TIMED_OUT instead of ACHIEVED regardless of how long this
    # test then waits. Widen it for this test only, production behavior
    # (CommandManager's own default) is unaffected.
    session.command_manager.achievement_timeout = timedelta(seconds=60)

    start_record = session.command_manager.request_start(MotorSide.LEFT)
    assert start_record.outcome is CommandOutcome.ACCEPTED

    rows = _rows(event_log)
    command_rows = [row for row in rows if row[3] == "Command"]
    assert len(command_rows) == 1
    assert command_rows[0][5] == "ACCEPTED"

    # Running state confirmation should escalate the SAME row to ACHIEVED.
    # A register write only takes effect on the simulated server's *next*
    # serviced request, so poll for the resulting GUI state (qtbot.waitUntil)
    # rather than relying on catching one specific signal emission, which
    # can race against the polling cycle under system load.
    simulated_controller.set_register(
        INPUT_ASSEMBLY.base_offset + INPUT_ASSEMBLY.register("left_motor_status").offset, 0b10
    )  # running_cw

    def _escalated_to_achieved() -> bool:
        command_rows = [row for row in _rows(event_log) if row[3] == "Command"]
        return len(command_rows) == 1 and command_rows[0][5] == "ACHIEVED"

    qtbot.waitUntil(_escalated_to_achieved, timeout=30000)


def test_event_type_filter_hides_non_matching_rows(
    qtbot: QtBot, event_log: EventLogTab, registry: ControllerSessionRegistry, simulated_controller: SimulatedController
) -> None:
    _connect(qtbot, registry, simulated_controller)

    event_log.type_filter_combo.setCurrentText("Fault")
    visible_types = {
        event_log.table.item(row, 3).text()
        for row in range(event_log.table.rowCount())
        if not event_log.table.isRowHidden(row)
    }
    assert visible_types <= {"Fault"}

    event_log.type_filter_combo.setCurrentText("All")
    assert all(not event_log.table.isRowHidden(row) for row in range(event_log.table.rowCount()))
