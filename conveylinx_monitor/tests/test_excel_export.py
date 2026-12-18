"""Tests for reporting.excel_export (Phase 11)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import openpyxl
import pytest

from conveylinx_monitor.acquisition.data_processor import MotorMeasurement
from conveylinx_monitor.control.command_manager import CommandOutcome, CommandRecord, CommandType
from conveylinx_monitor.control.motor_controller import MotorSide
from conveylinx_monitor.database.database_manager import DatabaseManager
from conveylinx_monitor.reporting.excel_export import ExcelExportWorker, export_session_to_workbook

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
def db(tmp_path: Path):
    manager = DatabaseManager(tmp_path / "test.db")
    try:
        yield manager
    finally:
        manager.close()


def _record_session(db: DatabaseManager, sample_count: int = 3) -> str:
    session_id = db.start_session("Export Test", 500, [(CONTROLLER_IP, MotorSide.LEFT)])
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for i in range(sample_count):
        db.record_sample(
            session_id, CONTROLLER_IP, MotorSide.LEFT, _measurement(current_amps=float(i)), 400, 24.0,
            base + timedelta(seconds=i),
        )
    db.record_fault_event(session_id, CONTROLLER_IP, MotorSide.LEFT, "over_current", True, base)
    accepted = CommandRecord(base, CONTROLLER_IP, MotorSide.LEFT, CommandType.START, None, None, CommandOutcome.ACCEPTED)
    db.record_command(session_id, CONTROLLER_IP, accepted)
    db.record_communication_event(session_id, CONTROLLER_IP, True, base)
    db.end_session(session_id, base + timedelta(seconds=sample_count))
    db.flush()
    return session_id


def test_export_raises_for_unknown_session(db: DatabaseManager, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="No recording session"):
        export_session_to_workbook(db, "does-not-exist", tmp_path / "out.xlsx")


def test_export_creates_expected_worksheets(db: DatabaseManager, tmp_path: Path) -> None:
    session_id = _record_session(db)
    output_path = tmp_path / "report.xlsx"

    export_session_to_workbook(db, session_id, output_path)

    assert output_path.exists()
    workbook = openpyxl.load_workbook(output_path)
    assert workbook.sheetnames == [
        "Summary",
        f"Samples {CONTROLLER_IP} left",
        "Fault Events",
        "Commands",
        "Communication Events",
    ]


def test_summary_sheet_contains_session_metadata_and_statistics(db: DatabaseManager, tmp_path: Path) -> None:
    session_id = _record_session(db, sample_count=3)
    output_path = tmp_path / "report.xlsx"
    export_session_to_workbook(db, session_id, output_path)

    workbook = openpyxl.load_workbook(output_path)
    summary = workbook["Summary"]
    assert summary["A1"].value == "Test Name"
    assert summary["B1"].value == "Export Test"

    header_row = [cell.value for cell in summary[6]]
    assert "Controller" in header_row
    assert "Samples" in header_row

    data_row = [cell.value for cell in summary[7]]
    assert data_row[0] == CONTROLLER_IP
    assert data_row[1] == "left"
    assert data_row[2] == 3  # sample count


def test_samples_sheet_contains_every_recorded_sample(db: DatabaseManager, tmp_path: Path) -> None:
    session_id = _record_session(db, sample_count=5)
    output_path = tmp_path / "report.xlsx"
    export_session_to_workbook(db, session_id, output_path)

    workbook = openpyxl.load_workbook(output_path)
    sheet = workbook[f"Samples {CONTROLLER_IP} left"]
    # Header row + 5 data rows.
    assert sheet.max_row == 6
    currents = [sheet.cell(row=r, column=2).value for r in range(2, 7)]
    assert currents == [0.0, 1.0, 2.0, 3.0, 4.0]


def test_fault_and_command_and_communication_sheets_populated(db: DatabaseManager, tmp_path: Path) -> None:
    session_id = _record_session(db)
    output_path = tmp_path / "report.xlsx"
    export_session_to_workbook(db, session_id, output_path)

    workbook = openpyxl.load_workbook(output_path)
    assert workbook["Fault Events"].cell(row=2, column=4).value == "over_current"
    assert workbook["Commands"].cell(row=2, column=4).value == "start"
    assert workbook["Communication Events"].cell(row=2, column=3).value == "Yes"


def test_samples_split_across_multiple_sheets_when_over_row_limit(db: DatabaseManager, tmp_path: Path) -> None:
    session_id = _record_session(db, sample_count=10)
    output_path = tmp_path / "report.xlsx"

    # Force a tiny per-sheet row cap to exercise the splitting logic
    # without generating an unreasonably large test file.
    export_session_to_workbook(db, session_id, output_path, max_rows_per_sheet=4)

    workbook = openpyxl.load_workbook(output_path)
    base_name = f"Samples {CONTROLLER_IP} left"
    assert base_name in workbook.sheetnames
    assert f"{base_name} (2)" in workbook.sheetnames
    assert f"{base_name} (3)" in workbook.sheetnames

    first_sheet = workbook[base_name]
    assert first_sheet.max_row == 5  # header + 4 data rows
    last_sheet = workbook[f"{base_name} (3)"]
    assert last_sheet.max_row == 3  # header + remaining 2 data rows


def test_export_worker_emits_succeeded_signal(qtbot, db: DatabaseManager, tmp_path: Path) -> None:
    session_id = _record_session(db)
    output_path = tmp_path / "worker_report.xlsx"
    worker = ExcelExportWorker(db, session_id, output_path)

    with qtbot.waitSignal(worker.export_succeeded, timeout=5000) as blocker:
        worker.start()

    assert blocker.args == [str(output_path)]
    assert output_path.exists()


def test_export_worker_emits_failed_signal_for_unknown_session(qtbot, db: DatabaseManager, tmp_path: Path) -> None:
    worker = ExcelExportWorker(db, "does-not-exist", tmp_path / "out.xlsx")

    with qtbot.waitSignal(worker.export_failed, timeout=5000) as blocker:
        worker.start()

    assert "No recording session" in blocker.args[0]
