"""Live motor measurements and status overview, plus Start/Stop Recording.

Shows every connected controller's left/right motor at a glance (spec
section 5: current, frequency, commanded vs. actual speed proxy, supply
voltage, temperature, running status, direction, faults, communication) in
one table, and hosts the Start/Stop Recording controls (spec section 8):
recording is independent of motor control (works whether or not any
"Enable Control" gate is on) and only ever saves data for the motors the
engineer explicitly selects here.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from conveylinx_monitor.acquisition.data_processor import ControllerSnapshot
from conveylinx_monitor.control.motor_controller import MotorSide
from conveylinx_monitor.database.session_manager import SessionManager
from conveylinx_monitor.gui.controller_session import ControllerSession, ControllerSessionRegistry

_COLUMN_HEADERS = (
    "Controller",
    "Motor",
    "Current (A)",
    "Frequency (Hz)",
    "Commanded Speed",
    "Supply Voltage (V)",
    "Motor Temp (°C)",
    "Status",
    "Direction",
    "Faults",
)

_FAULT_COLOR = QColor(255, 205, 210)
_OK_COLOR = QColor(255, 255, 255)


class DashboardTab(QWidget):
    """Live overview of every connected controller/motor, with recording controls."""

    def __init__(
        self,
        registry: ControllerSessionRegistry,
        session_manager: SessionManager,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.registry = registry
        self.session_manager = session_manager
        self._row_index: dict[tuple[str, MotorSide], int] = {}

        layout = QVBoxLayout(self)

        recording_row = QHBoxLayout()
        recording_row.addWidget(QLabel("Test Name:"))
        self.test_name_edit = QLineEdit()
        recording_row.addWidget(self.test_name_edit)
        self.start_recording_button = QPushButton("Start Recording")
        self.start_recording_button.clicked.connect(self._on_start_recording_clicked)
        recording_row.addWidget(self.start_recording_button)
        self.stop_recording_button = QPushButton("Stop Recording")
        self.stop_recording_button.clicked.connect(self._on_stop_recording_clicked)
        self.stop_recording_button.setEnabled(False)
        recording_row.addWidget(self.stop_recording_button)
        self.recording_status_label = QLabel("Not recording")
        recording_row.addWidget(self.recording_status_label)
        recording_row.addStretch()
        layout.addLayout(recording_row)

        layout.addWidget(QLabel("Select motors to record (multi-select):"))
        self.selection_list = QListWidget()
        self.selection_list.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        self.selection_list.setMaximumHeight(100)
        layout.addWidget(self.selection_list)

        self.table = QTableWidget(0, len(_COLUMN_HEADERS))
        self.table.setHorizontalHeaderLabels(_COLUMN_HEADERS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSortingEnabled(True)
        layout.addWidget(self.table)

        self.registry.session_added.connect(self._on_session_added)
        self.registry.session_removed.connect(self._on_session_removed)
        for session in list(registry.sessions.values()):
            self._on_session_added(session)

        self.session_manager.session_started.connect(self._on_recording_started)
        self.session_manager.session_stopped.connect(self._on_recording_stopped)

    # ------------------------------------------------------------------
    # Session add/remove -> table and selection list rebuild
    # ------------------------------------------------------------------
    def _on_session_added(self, session: ControllerSession) -> None:
        ip_address = session.config.ip_address
        session.snapshot_ready.connect(lambda snapshot, ip=ip_address: self._on_snapshot(ip, snapshot))
        self._rebuild()

    def _on_session_removed(self, _ip_address: str) -> None:
        self._rebuild()

    def _rebuild(self) -> None:
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)
        self._row_index.clear()
        self.selection_list.clear()

        for session in self.registry.sessions.values():
            ip_address = session.config.ip_address
            display_name = session.config.name or ip_address
            for side, motor_name in (
                (MotorSide.LEFT, session.config.left_motor_name),
                (MotorSide.RIGHT, session.config.right_motor_name),
            ):
                row = self.table.rowCount()
                self.table.insertRow(row)
                self.table.setItem(row, 0, QTableWidgetItem(display_name))
                self.table.setItem(row, 1, QTableWidgetItem(motor_name))
                for column in range(2, len(_COLUMN_HEADERS)):
                    self.table.setItem(row, column, QTableWidgetItem(""))
                self._row_index[(ip_address, side)] = row

                item = QListWidgetItem(f"{display_name} — {motor_name}")
                item.setData(Qt.ItemDataRole.UserRole, (ip_address, side))
                self.selection_list.addItem(item)

                if session.latest_snapshot is not None:
                    self._update_row(ip_address, side, session.latest_snapshot)
        self.table.setSortingEnabled(True)

    # ------------------------------------------------------------------
    # Live updates
    # ------------------------------------------------------------------
    def _on_snapshot(self, ip_address: str, snapshot: ControllerSnapshot) -> None:
        for side in (MotorSide.LEFT, MotorSide.RIGHT):
            self._update_row(ip_address, side, snapshot)

    def _update_row(self, ip_address: str, side: MotorSide, snapshot: ControllerSnapshot) -> None:
        row = self._row_index.get((ip_address, side))
        if row is None:
            return
        measurement = snapshot.left_motor if side is MotorSide.LEFT else snapshot.right_motor

        commanded_speed = ""
        session = self.registry.sessions.get(ip_address)
        if session is not None and session.command_manager is not None:
            commanded_speed = str(session.command_manager._motors[side].commanded.speed_reference)  # noqa: SLF001

        self.table.item(row, 2).setText(f"{measurement.current_amps:.2f}")
        self.table.item(row, 3).setText(str(measurement.frequency_hz))
        self.table.item(row, 4).setText(commanded_speed)
        self.table.item(row, 5).setText(f"{snapshot.module_voltage_volts:.1f}")
        self.table.item(row, 6).setText(str(measurement.temperature_calculated_c))
        self.table.item(row, 7).setText("Running" if measurement.running else "Stopped")
        self.table.item(row, 8).setText(measurement.rotation_status)
        fault_item = self.table.item(row, 9)
        fault_item.setText(", ".join(sorted(measurement.faults)) if measurement.has_fault else "")
        fault_item.setBackground(_FAULT_COLOR if measurement.has_fault else _OK_COLOR)

    # ------------------------------------------------------------------
    # Recording controls
    # ------------------------------------------------------------------
    def _on_start_recording_clicked(self) -> None:
        selections = [item.data(Qt.ItemDataRole.UserRole) for item in self.selection_list.selectedItems()]
        if not selections:
            self.recording_status_label.setText("Select at least one motor to record")
            return
        test_name = self.test_name_edit.text().strip() or "Untitled Test"
        sampling_interval_ms = self.registry.app_config.polling_interval_ms
        try:
            self.session_manager.start_session(test_name, selections, sampling_interval_ms)
        except RuntimeError as exc:
            self.recording_status_label.setText(str(exc))

    def _on_stop_recording_clicked(self) -> None:
        self.session_manager.stop_session()

    def _on_recording_started(self, _session_id: str) -> None:
        self.start_recording_button.setEnabled(False)
        self.stop_recording_button.setEnabled(True)
        self.test_name_edit.setEnabled(False)
        self.selection_list.setEnabled(False)
        self.recording_status_label.setText(f"Recording: {self.session_manager.active_test_name}")

    def _on_recording_stopped(self, _session_id: str) -> None:
        self.start_recording_button.setEnabled(True)
        self.stop_recording_button.setEnabled(False)
        self.test_name_edit.setEnabled(True)
        self.selection_list.setEnabled(True)
        self.recording_status_label.setText("Not recording")
