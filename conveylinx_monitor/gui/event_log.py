"""Unified faults, commands, and communication event log (Phase 9).

Combines three already-decoded-elsewhere event sources into one
chronological, filterable table, purely from **live** signals — this view
is intentionally independent of database recording (spec section 8 keeps
"recording" distinct from "monitoring"), so faults and commands are
visible here even when no recording session is active, mirroring the
Dashboard/Live Trends/Live Data tabs. (Persisted history across app
restarts is the Phase 10 History Viewer's job, reading back the Phase 6
database tables these events are *also* written to when recording.)

* **Fault events** — per-motor faults and controller-level ConveyStop
  reasons, both already decoded per-snapshot by
  :mod:`acquisition.data_processor`; this view adds the stateful
  activation/recovery tracking via :class:`acquisition.fault_decoder.FaultDecoder`
  (one instance per controller, so unrelated controllers' fault history
  never leaks into each other).
* **Command events** — from :attr:`gui.controller_session.ControllerSession.command_recorded`.
  A command's :class:`~control.command_manager.CommandRecord` is the same
  object re-emitted when START/STOP escalate from ACCEPTED to
  ACHIEVED/TIMED_OUT (see :mod:`control.command_manager`), so this view
  updates the existing row in place rather than inserting a duplicate.
* **Communication events** — connect/disconnect, from
  :attr:`~gui.controller_session.ControllerSession.connected_changed`.
"""

from __future__ import annotations

from datetime import datetime, timezone

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from conveylinx_monitor.acquisition.data_processor import ControllerSnapshot
from conveylinx_monitor.acquisition.fault_decoder import FaultDecoder
from conveylinx_monitor.control.command_manager import CommandOutcome, CommandRecord
from conveylinx_monitor.control.motor_controller import MotorSide
from conveylinx_monitor.gui.controller_session import ControllerSession, ControllerSessionRegistry

_COLUMN_HEADERS = ("Timestamp", "Controller", "Motor", "Event Type", "Description", "Status")
_EVENT_TYPE_COLUMN = 3

MAX_EVENTS = 5000

_FAULT_ACTIVE_COLOR = QColor(255, 205, 210)
_FAULT_CLEARED_COLOR = QColor(200, 230, 201)
_BLOCKED_OR_FAILED_COLOR = QColor(255, 224, 178)
_ACHIEVED_COLOR = QColor(200, 230, 201)
_DISCONNECTED_COLOR = QColor(255, 205, 210)
_CONNECTED_COLOR = QColor(200, 230, 201)
_DEFAULT_COLOR = QColor(255, 255, 255)

# Role used to store each row's insertion-order sequence number, for the
# MAX_EVENTS cap (see gui.live_table for why visual row index 0 cannot be
# assumed to be the oldest row once the table is user-sortable).
_SEQUENCE_ROLE = Qt.ItemDataRole.UserRole
# Role used to store id(CommandRecord) on rows representing a command
# event, so a later escalation (ACCEPTED -> ACHIEVED/TIMED_OUT) updates
# the existing row instead of appending a duplicate.
_COMMAND_IDENTITY_ROLE = Qt.ItemDataRole.UserRole + 1


def _command_status_color(outcome: CommandOutcome) -> QColor:
    if outcome in (CommandOutcome.BLOCKED, CommandOutcome.FAILED, CommandOutcome.TIMED_OUT):
        return _BLOCKED_OR_FAILED_COLOR
    if outcome is CommandOutcome.ACHIEVED:
        return _ACHIEVED_COLOR
    return _DEFAULT_COLOR


class EventLogTab(QWidget):
    """Live, unified, filterable log of fault/command/communication events."""

    def __init__(self, registry: ControllerSessionRegistry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.registry = registry
        self._fault_decoders: dict[str, FaultDecoder] = {}
        self._next_sequence = 0

        layout = QVBoxLayout(self)

        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Event Type:"))
        self.type_filter_combo = QComboBox()
        self.type_filter_combo.addItems(["All", "Fault", "Command", "Communication"])
        self.type_filter_combo.currentIndexChanged.connect(lambda _i: self._apply_filter())
        filter_row.addWidget(self.type_filter_combo)
        filter_row.addWidget(QLabel("Filter:"))
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter across all columns...")
        self.filter_edit.textChanged.connect(lambda _t: self._apply_filter())
        filter_row.addWidget(self.filter_edit)
        layout.addLayout(filter_row)

        self.table = QTableWidget(0, len(_COLUMN_HEADERS))
        self.table.setHorizontalHeaderLabels(_COLUMN_HEADERS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSortingEnabled(True)
        layout.addWidget(self.table)

        self.registry.session_added.connect(self._on_session_added)
        self.registry.session_removed.connect(self._on_session_removed)
        for session in list(registry.sessions.values()):
            self._on_session_added(session)

    # ------------------------------------------------------------------
    # Session add/remove
    # ------------------------------------------------------------------
    def _on_session_added(self, session: ControllerSession) -> None:
        ip_address = session.config.ip_address
        self._fault_decoders[ip_address] = FaultDecoder()
        session.snapshot_ready.connect(lambda snapshot, ip=ip_address: self._on_snapshot(ip, snapshot))
        session.command_recorded.connect(lambda record, ip=ip_address: self._on_command(ip, record))
        session.connected_changed.connect(lambda connected, ip=ip_address: self._on_connected_changed(ip, connected))

    def _on_session_removed(self, ip_address: str) -> None:
        self._fault_decoders.pop(ip_address, None)

    # ------------------------------------------------------------------
    # Event ingestion
    # ------------------------------------------------------------------
    def _on_snapshot(self, ip_address: str, snapshot: ControllerSnapshot) -> None:
        decoder = self._fault_decoders.setdefault(ip_address, FaultDecoder())
        for transition in decoder.process_snapshot(ip_address, snapshot):
            motor_name = "Controller" if transition.side is None else self._motor_name(ip_address, transition.side)
            description = transition.fault_name.replace("_", " ").title()
            status = "ACTIVE" if transition.active else "CLEARED"
            color = _FAULT_ACTIVE_COLOR if transition.active else _FAULT_CLEARED_COLOR
            self._append_row(transition.timestamp, ip_address, motor_name, "Fault", description, status, color)

    def _on_command(self, ip_address: str, record: CommandRecord) -> None:
        identity = id(record)
        row = self._find_row_by_command_identity(identity)
        status = record.outcome.value.upper()
        color = _command_status_color(record.outcome)
        timestamp = record.updated_at or record.timestamp
        if row is not None:
            self._set_row(row, timestamp, status_text=status, status_color=color)
            return

        motor_name = self._motor_name(ip_address, record.side)
        description = record.command_type.value.replace("_", " ").title()
        if record.requested_value not in (None, ""):
            description = f"{description} -> {record.requested_value}"
        self._append_row(
            record.timestamp, ip_address, motor_name, "Command", description, status, color, command_identity=identity
        )

    def _on_connected_changed(self, ip_address: str, connected: bool) -> None:
        status = "CONNECTED" if connected else "DISCONNECTED"
        color = _CONNECTED_COLOR if connected else _DISCONNECTED_COLOR
        self._append_row(
            datetime.now(timezone.utc), ip_address, "Controller", "Communication", status.title(), status, color
        )

    def _motor_name(self, ip_address: str, side: MotorSide) -> str:
        session = self.registry.sessions.get(ip_address)
        if session is None:
            return str(side.value)
        return session.config.left_motor_name if side is MotorSide.LEFT else session.config.right_motor_name

    # ------------------------------------------------------------------
    # Table maintenance
    # ------------------------------------------------------------------
    def _append_row(
        self,
        timestamp: datetime,
        controller_ip: str,
        motor_name: str,
        event_type: str,
        description: str,
        status: str,
        color: QColor,
        command_identity: int | None = None,
    ) -> None:
        session = self.registry.sessions.get(controller_ip)
        controller_name = session.config.name or controller_ip if session is not None else controller_ip

        was_sorting = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)

        row = self.table.rowCount()
        self.table.insertRow(row)
        values = (timestamp.isoformat(timespec="seconds"), controller_name, motor_name, event_type, description, status)
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setBackground(color)
            self.table.setItem(row, column, item)
        self.table.item(row, 0).setData(_SEQUENCE_ROLE, self._next_sequence)
        self._next_sequence += 1
        if command_identity is not None:
            self.table.item(row, 0).setData(_COMMAND_IDENTITY_ROLE, command_identity)

        self._enforce_event_cap()

        self.table.setSortingEnabled(was_sorting)
        self._apply_filter()

    def _set_row(self, row: int, timestamp: datetime, status_text: str, status_color: QColor) -> None:
        self.table.item(row, 0).setText(timestamp.isoformat(timespec="seconds"))
        status_item = self.table.item(row, 5)
        status_item.setText(status_text)
        for column in range(self.table.columnCount()):
            item = self.table.item(row, column)
            if item is not None:
                item.setBackground(status_color)
        self._apply_filter()

    def _find_row_by_command_identity(self, identity: int) -> int | None:
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(_COMMAND_IDENTITY_ROLE) == identity:
                return row
        return None

    def _enforce_event_cap(self) -> None:
        # See gui.live_table._enforce_row_cap: row index 0 is not reliably
        # the oldest row once the table is user-sortable, so the oldest
        # row is found via the sequence number stamped in _append_row.
        while self.table.rowCount() > MAX_EVENTS:
            oldest_row = 0
            oldest_sequence = None
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                sequence = item.data(_SEQUENCE_ROLE) if item is not None else None
                if sequence is not None and (oldest_sequence is None or sequence < oldest_sequence):
                    oldest_sequence = sequence
                    oldest_row = row
            self.table.removeRow(oldest_row)

    def _apply_filter(self) -> None:
        type_filter = self.type_filter_combo.currentText()
        text = self.filter_edit.text().strip().lower()
        for row in range(self.table.rowCount()):
            type_item = self.table.item(row, _EVENT_TYPE_COLUMN)
            type_matches = type_filter == "All" or (type_item is not None and type_item.text() == type_filter)
            text_matches = not text or any(
                text in self.table.item(row, column).text().lower()
                for column in range(self.table.columnCount())
                if self.table.item(row, column) is not None
            )
            self.table.setRowHidden(row, not (type_matches and text_matches))
