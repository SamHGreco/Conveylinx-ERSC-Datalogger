"""Continuously updating measurement table (spec section 7).

Appends one row per received snapshot per motor, capped to a maximum row
count (oldest rows are dropped first) so memory stays bounded during long
sessions. Supports column sorting (QTableWidget's built-in sort) and a
free-text filter applied across all visible columns.

**Controller Temp column**: always "N/A" — the manufacturer's verified
register map has no distinct controller-temperature measurement register
(only a boolean "board_overheat" fault bit), so this column is kept,
labeled, and filled honestly rather than fabricating a value, per spec's
"Clearly identify unavailable measurements" principle (reused here from
the Performance Statistics section, section 13).
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from conveylinx_monitor.acquisition.data_processor import ControllerSnapshot
from conveylinx_monitor.control.motor_controller import MotorSide
from conveylinx_monitor.gui.controller_session import ControllerSession, ControllerSessionRegistry

_COLUMN_HEADERS = (
    "Timestamp",
    "Controller IP",
    "Motor Name",
    "Current (A)",
    "Frequency (Hz)",
    "Commanded Speed",
    "Supply Voltage (V)",
    "Motor Temp (°C)",
    "Controller Temp",
    "Status",
    "Direction",
    "Faults",
)

MAX_ROWS = 2000


class LiveDataTable(QWidget):
    """Continuously updating, filterable, sortable measurement table."""

    def __init__(self, registry: ControllerSessionRegistry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.registry = registry
        # Monotonic counter used to identify the truly oldest row for the
        # MAX_ROWS cap, independent of the table's current visual sort
        # order — see _enforce_row_cap for why this is necessary.
        self._next_sequence = 0

        layout = QVBoxLayout(self)

        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Filter:"))
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter across all columns...")
        self.filter_edit.textChanged.connect(self._apply_filter)
        filter_row.addWidget(self.filter_edit)
        layout.addLayout(filter_row)

        self.table = QTableWidget(0, len(_COLUMN_HEADERS))
        self.table.setHorizontalHeaderLabels(_COLUMN_HEADERS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSortingEnabled(True)
        layout.addWidget(self.table)

        self.registry.session_added.connect(self._on_session_added)
        for session in list(registry.sessions.values()):
            self._on_session_added(session)

    def _on_session_added(self, session: ControllerSession) -> None:
        ip_address = session.config.ip_address
        session.snapshot_ready.connect(lambda snapshot, ip=ip_address: self._on_snapshot(ip, snapshot))

    def _on_snapshot(self, ip_address: str, snapshot: ControllerSnapshot) -> None:
        session = self.registry.sessions.get(ip_address)
        for side, measurement in (
            (MotorSide.LEFT, snapshot.left_motor),
            (MotorSide.RIGHT, snapshot.right_motor),
        ):
            motor_name = ip_address
            if session is not None:
                motor_name = session.config.left_motor_name if side is MotorSide.LEFT else session.config.right_motor_name

            values = (
                snapshot.timestamp.isoformat(timespec="seconds"),
                ip_address,
                motor_name,
                f"{measurement.current_amps:.2f}",
                str(measurement.frequency_hz),
                "",
                f"{snapshot.module_voltage_volts:.1f}",
                str(measurement.temperature_calculated_c),
                "N/A",
                "Running" if measurement.running else "Stopped",
                measurement.rotation_status,
                ", ".join(sorted(measurement.faults)) if measurement.has_fault else "",
            )
            self._append_row(values)

    def _append_row(self, values: tuple[str, ...]) -> None:
        was_sorting = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)

        row = self.table.rowCount()
        self.table.insertRow(row)
        for column, value in enumerate(values):
            self.table.setItem(row, column, QTableWidgetItem(value))
        # Stamp the row with an insertion-order sequence number (on the
        # first/Timestamp column's item) so the oldest row can always be
        # found correctly, even once the user has sorted the table by a
        # different column.
        self.table.item(row, 0).setData(Qt.ItemDataRole.UserRole, self._next_sequence)
        self._next_sequence += 1

        self._enforce_row_cap()

        self.table.setSortingEnabled(was_sorting)
        self._apply_filter(self.filter_edit.text())

    def _enforce_row_cap(self) -> None:
        """Drop the oldest row(s) until the table has at most MAX_ROWS rows.

        Rows are user-sortable (see __init__), so once a column other
        than insertion order has been sorted, the row at *visual* index 0
        is no longer necessarily the oldest one — it is whatever the
        active sort places first. Removing by visual index in that case
        would evict an arbitrary row instead of the oldest, silently
        discarding recent data while keeping stale rows alive forever.
        Each row's true age is tracked via the sequence number stamped in
        _append_row, so the oldest row is found by scanning for the
        minimum sequence value rather than assuming row index 0.
        """
        while self.table.rowCount() > MAX_ROWS:
            oldest_row = 0
            oldest_sequence = None
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                sequence = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
                if sequence is not None and (oldest_sequence is None or sequence < oldest_sequence):
                    oldest_sequence = sequence
                    oldest_row = row
            self.table.removeRow(oldest_row)

    def _apply_filter(self, text: str) -> None:
        text = text.strip().lower()
        for row in range(self.table.rowCount()):
            if not text:
                self.table.setRowHidden(row, False)
                continue
            match = any(
                text in (self.table.item(row, column).text().lower())
                for column in range(self.table.columnCount())
                if self.table.item(row, column) is not None
            )
            self.table.setRowHidden(row, not match)
