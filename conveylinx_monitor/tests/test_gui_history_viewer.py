"""Tests for gui.history_viewer.HistoryViewerTab (Phase 10/11)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from conveylinx_monitor.acquisition.data_processor import MotorMeasurement
from conveylinx_monitor.control.motor_controller import MotorSide
from conveylinx_monitor.database.database_manager import DatabaseManager
from conveylinx_monitor.gui.history_viewer import HistoryViewerTab

CONTROLLER_IP = "192.168.202.20"


def _measurement(current_amps: float = 1.9) -> MotorMeasurement:
    return MotorMeasurement(
        current_amps=current_amps,
        frequency_hz=300,
        temperature_calculated_c=42,
        temperature_sensor_c=39,
        running=True,
        rotation_status="running_cw",
        digital_mode=False,
        faults=frozenset(),
        raw_status_word=0,
    )


@pytest.fixture
def db(tmp_path: Path) -> Iterator[DatabaseManager]:
    manager = DatabaseManager(tmp_path / "test.db")
    try:
        yield manager
    finally:
        manager.close()


def _record_session(db: DatabaseManager, test_name: str, sample_count: int = 3) -> str:
    session_id = db.start_session(test_name, 500, [(CONTROLLER_IP, MotorSide.LEFT)])
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for i in range(sample_count):
        db.record_sample(
            session_id, CONTROLLER_IP, MotorSide.LEFT, _measurement(current_amps=float(i)), 400, 24.0,
            base + timedelta(seconds=i),
        )
    db.end_session(session_id, base + timedelta(seconds=sample_count))
    db.flush()
    return session_id


def test_loads_most_recent_session_and_motor_on_construction(qtbot: QtBot, db: DatabaseManager) -> None:
    _record_session(db, "First Test")
    widget = HistoryViewerTab(db)
    qtbot.addWidget(widget)

    assert widget.session_combo.count() == 1
    assert widget.motor_combo.count() == 1
    assert widget.table.rowCount() == 3
    assert "Samples recorded: 3" in widget.statistics_text.toPlainText()


def test_empty_database_shows_no_sessions(qtbot: QtBot, db: DatabaseManager) -> None:
    widget = HistoryViewerTab(db)
    qtbot.addWidget(widget)

    assert widget.session_combo.count() == 0
    assert widget.table.rowCount() == 0
    assert widget.statistics_text.toPlainText() == ""


def test_refresh_sessions_picks_up_new_recordings(qtbot: QtBot, db: DatabaseManager) -> None:
    widget = HistoryViewerTab(db)
    qtbot.addWidget(widget)
    assert widget.session_combo.count() == 0

    _record_session(db, "Later Test")
    widget.refresh_sessions()

    assert widget.session_combo.count() == 1
    assert widget.table.rowCount() == 3


def test_filter_hides_non_matching_table_rows(qtbot: QtBot, db: DatabaseManager) -> None:
    _record_session(db, "Filter Test")
    widget = HistoryViewerTab(db)
    qtbot.addWidget(widget)

    widget.filter_edit.setText("0.00")
    visible_rows = [row for row in range(widget.table.rowCount()) if not widget.table.isRowHidden(row)]
    assert len(visible_rows) == 1

    widget.filter_edit.setText("")
    assert all(not widget.table.isRowHidden(row) for row in range(widget.table.rowCount()))


def test_graphs_reflect_selected_motor_current(qtbot: QtBot, db: DatabaseManager) -> None:
    _record_session(db, "Graph Test")
    widget = HistoryViewerTab(db)
    qtbot.addWidget(widget)

    xs, ys = widget.current_curve.getData()
    assert len(xs) == 3
    assert list(ys) == [0.0, 1.0, 2.0]


def test_export_button_writes_workbook_and_reports_success(
    qtbot: QtBot, db: DatabaseManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _record_session(db, "Export Button Test")
    widget = HistoryViewerTab(db)
    qtbot.addWidget(widget)

    output_path = tmp_path / "exported.xlsx"
    monkeypatch.setattr(
        "conveylinx_monitor.gui.history_viewer.QFileDialog.getSaveFileName",
        lambda *args, **kwargs: (str(output_path), "Excel Workbook (*.xlsx)"),
    )

    widget.export_button.click()
    qtbot.waitUntil(lambda: "Exported to" in widget.export_status_label.text(), timeout=5000)

    assert output_path.exists()
    assert widget.export_button.isEnabled()


def test_export_button_does_nothing_when_dialog_cancelled(
    qtbot: QtBot, db: DatabaseManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    _record_session(db, "Cancelled Export Test")
    widget = HistoryViewerTab(db)
    qtbot.addWidget(widget)

    monkeypatch.setattr(
        "conveylinx_monitor.gui.history_viewer.QFileDialog.getSaveFileName",
        lambda *args, **kwargs: ("", ""),
    )

    widget.export_button.click()
    assert widget._export_worker is None

