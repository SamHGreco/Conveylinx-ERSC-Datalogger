"""Multi-worksheet Excel report generation (Phase 11).

Builds one `.xlsx` workbook per recorded session via XlsxWriter, reusing
the Phase 6 database tables and the Phase 10 session/motor lookups
(:mod:`reporting.statistics`) as the single source of truth for what gets
exported, so a report's numbers always match what the engineer already
sees in the History Viewer. Unlike the History Viewer's graphs/table
(which downsample long recordings for GUI responsiveness, see
``reporting.statistics.fetch_samples``), the export always includes every
recorded sample — full fidelity is the entire point of exporting data.

Workbook layout: one "Summary" sheet (session metadata and per-motor
aggregate statistics), one "Samples" sheet per recorded motor (every
measurement sample), and one shared sheet each for fault events, motor
commands, and communication events. Excel worksheets are hard-capped at
``EXCEL_MAX_ROWS`` rows; a motor whose sample count exceeds that is split
across multiple numbered sheets rather than silently truncated.

``ExcelExportWorker`` runs the (potentially slow, for long recordings)
export on a background `QThread`, so generating a report never freezes
the GUI.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import xlsxwriter
from PySide6.QtCore import QThread, Signal

from conveylinx_monitor.control.motor_controller import MotorSide
from conveylinx_monitor.database.database_manager import DatabaseManager
from conveylinx_monitor.reporting.statistics import (
    MotorSessionStatistics,
    SessionListing,
    compute_motor_statistics,
    list_session_motors,
    list_sessions,
)

# Excel's hard per-worksheet row limit (rows 1..1,048,576, 1-indexed); one
# row is reserved for the header here, leaving this many data rows.
EXCEL_MAX_ROWS = 1_048_576
_MAX_DATA_ROWS_PER_SHEET = EXCEL_MAX_ROWS - 1

_INVALID_SHEET_NAME_CHARS = "[]:*?/\\"


def _safe_sheet_name(name: str) -> str:
    """Make a worksheet name valid: <=31 chars, none of Excel's reserved characters."""
    for ch in _INVALID_SHEET_NAME_CHARS:
        name = name.replace(ch, "_")
    return name[:31]


def _write_header(worksheet, bold, headers: tuple[str, ...]) -> None:
    for column, header in enumerate(headers):
        worksheet.write(0, column, header, bold)


def _write_rows_across_sheets(
    workbook,
    bold,
    base_sheet_name: str,
    headers: tuple[str, ...],
    rows: list[tuple],
    max_rows_per_sheet: int = _MAX_DATA_ROWS_PER_SHEET,
) -> None:
    """Write `rows` under `headers`, splitting across numbered sheets if needed.

    A session recorded by a long-duration/high-frequency test can exceed
    Excel's per-worksheet row limit; splitting across sheets (rather than
    truncating) keeps the export lossless.
    """
    if not rows:
        worksheet = workbook.add_worksheet(_safe_sheet_name(base_sheet_name))
        _write_header(worksheet, bold, headers)
        return

    for chunk_index, start in enumerate(range(0, len(rows), max_rows_per_sheet)):
        chunk = rows[start : start + max_rows_per_sheet]
        name = base_sheet_name if chunk_index == 0 else f"{base_sheet_name} ({chunk_index + 1})"
        worksheet = workbook.add_worksheet(_safe_sheet_name(name))
        _write_header(worksheet, bold, headers)
        for row_index, row in enumerate(chunk, start=1):
            for column, value in enumerate(row):
                worksheet.write(row_index, column, value)


def _format_stat(value: float | None) -> str | float:
    return "N/A" if value is None else value


def _write_summary_sheet(
    workbook,
    bold,
    session: SessionListing,
    motors: list[tuple[str, MotorSide]],
    statistics_by_motor: dict[tuple[str, MotorSide], MotorSessionStatistics],
) -> None:
    worksheet = workbook.add_worksheet(_safe_sheet_name("Summary"))
    worksheet.write(0, 0, "Test Name", bold)
    worksheet.write(0, 1, session.test_name)
    worksheet.write(1, 0, "Start", bold)
    worksheet.write(1, 1, session.start_timestamp)
    worksheet.write(2, 0, "End", bold)
    worksheet.write(2, 1, session.end_timestamp or "(in progress)")
    worksheet.write(3, 0, "Sampling Interval (ms)", bold)
    worksheet.write(3, 1, session.sampling_interval_ms)

    headers = (
        "Controller",
        "Motor",
        "Samples",
        "Running Samples",
        "Current Min (A)",
        "Current Max (A)",
        "Current Avg (A)",
        "Frequency Min (Hz)",
        "Frequency Max (Hz)",
        "Frequency Avg (Hz)",
        "Motor Temp Min (\u00b0C)",
        "Motor Temp Max (\u00b0C)",
        "Motor Temp Avg (\u00b0C)",
        "Voltage Min (V)",
        "Voltage Max (V)",
        "Voltage Avg (V)",
        "Fault Activations",
        "Commands by Outcome",
    )
    header_row = 5
    _write_header_at(worksheet, bold, headers, header_row)
    for row_offset, (controller_ip, side) in enumerate(motors, start=header_row + 1):
        stats = statistics_by_motor[(controller_ip, side)]
        outcomes = ", ".join(f"{outcome}: {count}" for outcome, count in sorted(stats.command_outcome_counts.items()))
        values = (
            controller_ip,
            side.value,
            stats.sample_count,
            stats.running_sample_count,
            _format_stat(stats.current_min_amps),
            _format_stat(stats.current_max_amps),
            _format_stat(stats.current_avg_amps),
            _format_stat(stats.frequency_min_hz),
            _format_stat(stats.frequency_max_hz),
            _format_stat(stats.frequency_avg_hz),
            _format_stat(stats.temperature_calculated_min_c),
            _format_stat(stats.temperature_calculated_max_c),
            _format_stat(stats.temperature_calculated_avg_c),
            _format_stat(stats.voltage_min_volts),
            _format_stat(stats.voltage_max_volts),
            _format_stat(stats.voltage_avg_volts),
            stats.fault_activation_count,
            outcomes or "none",
        )
        for column, value in enumerate(values):
            worksheet.write(row_offset, column, value)


def _write_header_at(worksheet, bold, headers: tuple[str, ...], row: int) -> None:
    for column, header in enumerate(headers):
        worksheet.write(row, column, header, bold)


def export_session_to_workbook(
    db: DatabaseManager,
    session_id: str,
    output_path: Path | str,
    max_rows_per_sheet: int = _MAX_DATA_ROWS_PER_SHEET,
) -> None:
    """Export one recording session to a multi-worksheet `.xlsx` workbook.

    Args:
        db: The application's database manager.
        session_id: The recording session to export.
        output_path: Where to write the workbook. Parent directories are
            created if needed.
        max_rows_per_sheet: Override for testing only — production code
            should leave this at the real Excel row limit.

    Raises:
        ValueError: If no session with `session_id` exists.
    """
    sessions_by_id = {session.session_id: session for session in list_sessions(db)}
    session = sessions_by_id.get(session_id)
    if session is None:
        raise ValueError(f"No recording session found with id {session_id!r}")

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    motors = list_session_motors(db, session_id)
    statistics_by_motor = {
        (controller_ip, side): compute_motor_statistics(db, session_id, controller_ip, side)
        for controller_ip, side in motors
    }

    workbook = xlsxwriter.Workbook(str(output_path))
    try:
        bold = workbook.add_format({"bold": True})
        _write_summary_sheet(workbook, bold, session, motors, statistics_by_motor)

        for controller_ip, side in motors:
            _write_samples_sheet(workbook, bold, db, session_id, controller_ip, side, max_rows_per_sheet)

        _write_fault_events_sheet(workbook, bold, db, session_id, max_rows_per_sheet)
        _write_commands_sheet(workbook, bold, db, session_id, max_rows_per_sheet)
        _write_communication_events_sheet(workbook, bold, db, session_id, max_rows_per_sheet)
    finally:
        workbook.close()


_SAMPLE_HEADERS = (
    "Timestamp",
    "Current (A)",
    "Frequency (Hz)",
    "Commanded Speed",
    "Motor Temp Calc (\u00b0C)",
    "Motor Temp Sensor (\u00b0C)",
    "Supply Voltage (V)",
    "Running",
    "Rotation Status",
)


def _write_samples_sheet(
    workbook, bold, db: DatabaseManager, session_id: str, controller_ip: str, side: MotorSide, max_rows_per_sheet: int
) -> None:
    db_rows: list[sqlite3.Row] = db.query(
        "SELECT * FROM measurement_samples WHERE session_id = ? AND controller_ip = ? AND side = ? ORDER BY timestamp",
        (session_id, controller_ip, side.value),
    )
    rows = [
        (
            row["timestamp"],
            row["current_amps"],
            row["frequency_hz"],
            row["commanded_speed_reference"],
            row["temperature_calculated_c"],
            row["temperature_sensor_c"],
            row["module_voltage_volts"],
            "Yes" if row["running"] else "No",
            row["rotation_status"],
        )
        for row in db_rows
    ]
    sheet_name = f"Samples {controller_ip} {side.value}"
    _write_rows_across_sheets(workbook, bold, sheet_name, _SAMPLE_HEADERS, rows, max_rows_per_sheet)


_FAULT_EVENT_HEADERS = ("Timestamp", "Controller", "Motor", "Fault", "Active")


def _write_fault_events_sheet(workbook, bold, db: DatabaseManager, session_id: str, max_rows_per_sheet: int) -> None:
    db_rows = db.query(
        "SELECT * FROM fault_events WHERE session_id = ? ORDER BY timestamp", (session_id,)
    )
    rows = [
        (row["timestamp"], row["controller_ip"], row["side"], row["fault_name"], "Yes" if row["active"] else "No")
        for row in db_rows
    ]
    _write_rows_across_sheets(workbook, bold, "Fault Events", _FAULT_EVENT_HEADERS, rows, max_rows_per_sheet)


_COMMAND_HEADERS = (
    "Timestamp",
    "Controller",
    "Motor",
    "Command",
    "Requested Value",
    "Previous Value",
    "Outcome",
    "Details",
)


def _write_commands_sheet(workbook, bold, db: DatabaseManager, session_id: str, max_rows_per_sheet: int) -> None:
    db_rows = db.query(
        "SELECT * FROM motor_commands WHERE session_id = ? ORDER BY timestamp", (session_id,)
    )
    rows = [
        (
            row["timestamp"],
            row["controller_ip"],
            row["side"],
            row["command_type"],
            row["requested_value"],
            row["previous_value"],
            row["outcome"],
            row["details"],
        )
        for row in db_rows
    ]
    _write_rows_across_sheets(workbook, bold, "Commands", _COMMAND_HEADERS, rows, max_rows_per_sheet)


_COMMUNICATION_EVENT_HEADERS = ("Timestamp", "Controller", "Connected")


def _write_communication_events_sheet(
    workbook, bold, db: DatabaseManager, session_id: str, max_rows_per_sheet: int
) -> None:
    db_rows = db.query(
        "SELECT * FROM communication_events WHERE session_id = ? ORDER BY timestamp", (session_id,)
    )
    rows = [
        (row["timestamp"], row["controller_ip"], "Yes" if row["connected"] else "No") for row in db_rows
    ]
    _write_rows_across_sheets(
        workbook, bold, "Communication Events", _COMMUNICATION_EVENT_HEADERS, rows, max_rows_per_sheet
    )


class ExcelExportWorker(QThread):
    """Runs :func:`export_session_to_workbook` off the GUI thread.

    Generating a report for a long, high-frequency recording can take
    several seconds; running it on a `QThread` keeps the GUI responsive.
    """

    export_succeeded = Signal(str)  # output_path
    export_failed = Signal(str)  # error message

    def __init__(self, db: DatabaseManager, session_id: str, output_path: Path | str, parent=None) -> None:
        super().__init__(parent)
        self.db = db
        self.session_id = session_id
        self.output_path = Path(output_path)

    def run(self) -> None:
        try:
            export_session_to_workbook(self.db, self.session_id, self.output_path)
        except Exception as exc:  # noqa: BLE001 - surfaced to the GUI, never swallowed
            self.export_failed.emit(str(exc))
        else:
            self.export_succeeded.emit(str(self.output_path))

