"""Tests for gui.live_table.LiveDataTable (Phase 8).

Uses the simulated controller so no real hardware is involved.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from pytestqt.qtbot import QtBot

from conveylinx_monitor.communication.register_map import INPUT_ASSEMBLY
from conveylinx_monitor.communication.simulated_controller import SimulatedController
from conveylinx_monitor.gui.controller_session import ControllerSessionRegistry
from conveylinx_monitor.gui.live_table import MAX_ROWS, LiveDataTable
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
def table(qtbot: QtBot, registry: ControllerSessionRegistry) -> LiveDataTable:
    widget = LiveDataTable(registry)
    qtbot.addWidget(widget)
    return widget


def test_snapshot_appends_two_rows(
    qtbot: QtBot, table: LiveDataTable, registry: ControllerSessionRegistry, simulated_controller: SimulatedController
) -> None:
    controller_config = ControllerConfig(
        ip_address=simulated_controller.host, port=simulated_controller.port, operating_mode="PLC I/O"
    )
    session = registry.add(controller_config)
    with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
        assert session.start()
    with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
        pass

    assert table.table.rowCount() >= 2
    # Left motor's current column (index 3) reflects the simulated value.
    currents = [table.table.item(r, 3).text() for r in range(table.table.rowCount())]
    assert "1.90" in currents


def test_row_count_is_capped(table: LiveDataTable) -> None:
    # The table is user-sortable, so visual row order is not guaranteed to
    # match insertion order once Qt re-sorts after setSortingEnabled(True).
    # Verify the *set* of surviving rows (oldest evicted) rather than
    # assuming a specific display position.
    for i in range(MAX_ROWS + 50):
        table._append_row((f"{i:06d}",) + ("",) * 11)  # noqa: SLF001
    assert table.table.rowCount() == MAX_ROWS
    remaining = {table.table.item(row, 0).text() for row in range(table.table.rowCount())}
    expected = {f"{i:06d}" for i in range(50, MAX_ROWS + 50)}
    assert remaining == expected


def test_filter_hides_non_matching_rows(table: LiveDataTable) -> None:
    table._append_row(("t1", "192.168.1.10", "Left Motor") + ("",) * 9)  # noqa: SLF001
    table._append_row(("t2", "192.168.1.20", "Right Motor") + ("",) * 9)  # noqa: SLF001

    table.filter_edit.setText("1.10")
    visible_ips = {
        table.table.item(row, 1).text() for row in range(table.table.rowCount()) if not table.table.isRowHidden(row)
    }
    hidden_ips = {
        table.table.item(row, 1).text() for row in range(table.table.rowCount()) if table.table.isRowHidden(row)
    }
    assert visible_ips == {"192.168.1.10"}
    assert hidden_ips == {"192.168.1.20"}

    table.filter_edit.setText("")
    assert all(not table.table.isRowHidden(row) for row in range(table.table.rowCount()))


def test_controller_temp_column_is_honestly_na(
    qtbot: QtBot, table: LiveDataTable, registry: ControllerSessionRegistry, simulated_controller: SimulatedController
) -> None:
    controller_config = ControllerConfig(
        ip_address=simulated_controller.host, port=simulated_controller.port, operating_mode="PLC I/O"
    )
    session = registry.add(controller_config)
    with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
        assert session.start()
    with qtbot.waitSignal(session.snapshot_ready, timeout=SIGNAL_TIMEOUT_MS):
        pass

    assert table.table.item(0, 8).text() == "N/A"
