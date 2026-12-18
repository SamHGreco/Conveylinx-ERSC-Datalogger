"""Historical session viewer and statistics (Phase 10), plus Excel export (Phase 11).

Reopens a past recording session from the Phase 6 database
(:mod:`database.database_manager`): lets the engineer pick a session and
one of its recorded motors, then shows aggregate performance statistics
(:mod:`reporting.statistics`), historical graphs, and a filterable data
table — all read-only and independent of whether any controller is
currently connected, so recordings remain reviewable long after the
hardware session ended. "Export to Excel..." runs
:class:`reporting.excel_export.ExcelExportWorker` on a background
`QThread` to write the whole selected session (every recorded sample, not
just what's shown/downsampled here) to a multi-worksheet workbook.
"""

from __future__ import annotations

from datetime import datetime

import pyqtgraph as pg
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from conveylinx_monitor.database.database_manager import DatabaseManager
from conveylinx_monitor.reporting.excel_export import ExcelExportWorker
from conveylinx_monitor.reporting.statistics import (
    MotorSessionStatistics,
    SessionListing,
    compute_motor_statistics,
    fetch_samples,
    list_session_motors,
    list_sessions,
)

_SAMPLE_COLUMN_HEADERS = (
    "Timestamp",
    "Current (A)",
    "Frequency (Hz)",
    "Commanded Speed",
    "Supply Voltage (V)",
    "Motor Temp (°C)",
    "Status",
)


def _format_value(value: float | None, unit: str = "", digits: int = 2) -> str:
    return "N/A" if value is None else f"{value:.{digits}f}{unit}"


def _format_statistics(stats: MotorSessionStatistics) -> str:
    outcomes = ", ".join(f"{outcome}: {count}" for outcome, count in sorted(stats.command_outcome_counts.items()))
    return "\n".join(
        [
            f"Motor: {stats.controller_ip} — {stats.side.value}",
            f"Samples recorded: {stats.sample_count}  (running: {stats.running_sample_count})",
            f"Current:      min {_format_value(stats.current_min_amps, ' A')}  "
            f"max {_format_value(stats.current_max_amps, ' A')}  avg {_format_value(stats.current_avg_amps, ' A')}",
            f"Frequency:    min {_format_value(stats.frequency_min_hz, ' Hz', 0)}  "
            f"max {_format_value(stats.frequency_max_hz, ' Hz', 0)}  "
            f"avg {_format_value(stats.frequency_avg_hz, ' Hz')}",
            f"Motor Temp:   min {_format_value(stats.temperature_calculated_min_c, ' \u00b0C', 0)}  "
            f"max {_format_value(stats.temperature_calculated_max_c, ' \u00b0C', 0)}  "
            f"avg {_format_value(stats.temperature_calculated_avg_c, ' \u00b0C')}",
            f"Supply Voltage: min {_format_value(stats.voltage_min_volts, ' V')}  "
            f"max {_format_value(stats.voltage_max_volts, ' V')}  avg {_format_value(stats.voltage_avg_volts, ' V')}",
            f"Fault activations: {stats.fault_activation_count}",
            f"Commands by outcome: {outcomes or 'none'}",
        ]
    )


class HistoryViewerTab(QWidget):
    """Reopens a past recording session: statistics, graphs, and a data table."""

    def __init__(self, db: DatabaseManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self._sessions: list[SessionListing] = []
        self._export_worker: ExcelExportWorker | None = None

        layout = QVBoxLayout(self)

        picker_row = QHBoxLayout()
        picker_row.addWidget(QLabel("Session:"))
        self.session_combo = QComboBox()
        self.session_combo.currentIndexChanged.connect(self._on_session_selected)
        picker_row.addWidget(self.session_combo, 1)
        picker_row.addWidget(QLabel("Motor:"))
        self.motor_combo = QComboBox()
        self.motor_combo.currentIndexChanged.connect(self._on_motor_selected)
        picker_row.addWidget(self.motor_combo)
        self.refresh_button = QPushButton("Refresh Session List")
        self.refresh_button.clicked.connect(self.refresh_sessions)
        picker_row.addWidget(self.refresh_button)
        self.export_button = QPushButton("Export to Excel...")
        self.export_button.clicked.connect(self._on_export_clicked)
        picker_row.addWidget(self.export_button)
        layout.addLayout(picker_row)

        self.export_status_label = QLabel("")
        layout.addWidget(self.export_status_label)

        self.statistics_text = QTextEdit()
        self.statistics_text.setReadOnly(True)
        self.statistics_text.setMaximumHeight(160)
        layout.addWidget(self.statistics_text)

        self.current_plot = pg.PlotWidget(title="Motor Current (A)")
        self.frequency_plot = pg.PlotWidget(title="Motor Frequency (Hz)")
        self.voltage_plot = pg.PlotWidget(title="Controller Supply Voltage (V)")
        self.temperature_plot = pg.PlotWidget(title="Motor Temperature (\u00b0C), calculated")
        for plot in (self.current_plot, self.frequency_plot, self.voltage_plot, self.temperature_plot):
            plot.showGrid(x=True, y=True, alpha=0.3)
            plot.setLabel("bottom", "seconds since recording start")
            layout.addWidget(plot)
        self.current_curve = self.current_plot.plot(pen="b")
        self.frequency_curve = self.frequency_plot.plot(pen="g")
        self.voltage_curve = self.voltage_plot.plot(pen="c")
        self.temperature_curve = self.temperature_plot.plot(pen="r")

        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Filter:"))
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter across all columns...")
        self.filter_edit.textChanged.connect(self._apply_filter)
        filter_row.addWidget(self.filter_edit)
        layout.addLayout(filter_row)

        self.table = QTableWidget(0, len(_SAMPLE_COLUMN_HEADERS))
        self.table.setHorizontalHeaderLabels(_SAMPLE_COLUMN_HEADERS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSortingEnabled(True)
        layout.addWidget(self.table)

        self.refresh_sessions()

    # ------------------------------------------------------------------
    # Session / motor selection
    # ------------------------------------------------------------------
    def refresh_sessions(self) -> None:
        """Reload the session list from the database (e.g. after a new recording)."""
        self._sessions = list_sessions(self.db)
        self.session_combo.blockSignals(True)
        self.session_combo.clear()
        for session in self._sessions:
            self.session_combo.addItem(f"{session.test_name} ({session.start_timestamp})", session.session_id)
        self.session_combo.blockSignals(False)

        if self._sessions:
            self.session_combo.setCurrentIndex(0)
            self._on_session_selected(0)
        else:
            self.motor_combo.clear()
            self._clear_views()

    def _on_session_selected(self, index: int) -> None:
        self.motor_combo.blockSignals(True)
        self.motor_combo.clear()
        self.motor_combo.blockSignals(False)

        if not 0 <= index < len(self._sessions):
            self._clear_views()
            return

        session_id = self._sessions[index].session_id
        motors = list_session_motors(self.db, session_id)
        self.motor_combo.blockSignals(True)
        for controller_ip, side in motors:
            self.motor_combo.addItem(f"{controller_ip} \u2014 {side.value}", (controller_ip, side))
        self.motor_combo.blockSignals(False)

        if motors:
            self.motor_combo.setCurrentIndex(0)
            self._load_motor(session_id, *motors[0])
        else:
            self._clear_views()

    def _on_motor_selected(self, index: int) -> None:
        session_index = self.session_combo.currentIndex()
        if not 0 <= session_index < len(self._sessions) or index < 0:
            return
        session_id = self._sessions[session_index].session_id
        controller_ip, side = self.motor_combo.itemData(index)
        self._load_motor(session_id, controller_ip, side)

    # ------------------------------------------------------------------
    # Excel export
    # ------------------------------------------------------------------
    def _on_export_clicked(self) -> None:
        session_index = self.session_combo.currentIndex()
        if not 0 <= session_index < len(self._sessions):
            self.export_status_label.setText("Select a session to export first.")
            return

        session = self._sessions[session_index]
        default_name = f"{session.test_name or 'session'}.xlsx"
        output_path, _filter = QFileDialog.getSaveFileName(self, "Export to Excel", default_name, "Excel Workbook (*.xlsx)")
        if not output_path:
            return

        self.export_button.setEnabled(False)
        self.export_status_label.setText(f"Exporting to {output_path}...")
        self._export_worker = ExcelExportWorker(self.db, session.session_id, output_path, parent=self)
        self._export_worker.export_succeeded.connect(self._on_export_succeeded)
        self._export_worker.export_failed.connect(self._on_export_failed)
        self._export_worker.start()

    def _on_export_succeeded(self, output_path: str) -> None:
        self.export_button.setEnabled(True)
        self.export_status_label.setText(f"Exported to {output_path}")

    def _on_export_failed(self, message: str) -> None:
        self.export_button.setEnabled(True)
        self.export_status_label.setText(f"Export failed: {message}")

    # ------------------------------------------------------------------
    # Data loading / rendering
    # ------------------------------------------------------------------
    def _load_motor(self, session_id: str, controller_ip: str, side) -> None:
        stats = compute_motor_statistics(self.db, session_id, controller_ip, side)
        self.statistics_text.setPlainText(_format_statistics(stats))

        rows = fetch_samples(self.db, session_id, controller_ip, side)
        self._populate_table(rows)
        self._populate_graphs(rows)

    def _clear_views(self) -> None:
        self.statistics_text.clear()
        self.table.setRowCount(0)
        self._clear_curves()

    def _populate_table(self, rows) -> None:
        was_sorting = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)
        for row in rows:
            table_row = self.table.rowCount()
            self.table.insertRow(table_row)
            values = (
                row["timestamp"],
                _format_value(row["current_amps"]),
                _format_value(row["frequency_hz"], digits=0),
                "" if row["commanded_speed_reference"] is None else str(row["commanded_speed_reference"]),
                _format_value(row["module_voltage_volts"], digits=1),
                _format_value(row["temperature_calculated_c"], digits=0),
                row["rotation_status"] or "",
            )
            for column, value in enumerate(values):
                self.table.setItem(table_row, column, QTableWidgetItem(value))
        self.table.setSortingEnabled(was_sorting)
        self._apply_filter(self.filter_edit.text())

    def _populate_graphs(self, rows) -> None:
        if not rows:
            self._clear_curves()
            return
        start = datetime.fromisoformat(rows[0]["timestamp"])
        xs = [(datetime.fromisoformat(row["timestamp"]) - start).total_seconds() for row in rows]
        self.current_curve.setData(xs, [row["current_amps"] for row in rows])
        self.frequency_curve.setData(xs, [row["frequency_hz"] for row in rows])
        self.voltage_curve.setData(xs, [row["module_voltage_volts"] for row in rows])
        self.temperature_curve.setData(xs, [row["temperature_calculated_c"] for row in rows])

    def _clear_curves(self) -> None:
        for curve in (self.current_curve, self.frequency_curve, self.voltage_curve, self.temperature_curve):
            curve.setData([], [])

    def _apply_filter(self, text: str) -> None:
        text = text.strip().lower()
        for row in range(self.table.rowCount()):
            match = not text or any(
                text in self.table.item(row, column).text().lower()
                for column in range(self.table.columnCount())
                if self.table.item(row, column) is not None
            )
            self.table.setRowHidden(row, not match)

