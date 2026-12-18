"""Recording session lifecycle management.

Starts/stops recording sessions independent of motor control (spec
section 8: "Recording must be independent of motor control... Only save
measurements when recording is enabled"), listening to every controller
session's live signals (snapshots, commands, connection changes) but only
persisting to the database while a recording session is active, and only
for the motors the engineer selected.

Per spec: "Record status changes rather than repeatedly saving unchanged
statuses" — ``_on_snapshot`` only writes a status/fault event row when the
decoded value differs from the last one seen for that motor, not on every
poll. "Record every successfully acquired analog measurement" — the
measurement sample itself IS written every poll, for selected motors.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from PySide6.QtCore import QObject, Signal

from conveylinx_monitor.acquisition.data_processor import ControllerSnapshot
from conveylinx_monitor.control.command_manager import CommandRecord
from conveylinx_monitor.control.motor_controller import MotorSide
from conveylinx_monitor.gui.controller_session import ControllerSession, ControllerSessionRegistry

from .database_manager import DatabaseManager

logger = logging.getLogger("conveylinx_monitor.database.session_manager")


class SessionManager(QObject):
    """Starts, stops, and tracks data recording sessions."""

    session_started = Signal(str)  # session_id
    session_stopped = Signal(str)

    def __init__(
        self,
        db: DatabaseManager,
        registry: ControllerSessionRegistry,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.registry = registry
        self.active_session_id: str | None = None
        self.active_test_name: str | None = None
        self.selected_motors: set[tuple[str, MotorSide]] = set()
        self._last_status: dict[tuple[str, MotorSide], str] = {}
        self._last_faults: dict[tuple[str, MotorSide], frozenset[str]] = {}

        self.registry.session_added.connect(self._hook_session)
        for session in list(registry.sessions.values()):
            self._hook_session(session)

    @property
    def is_recording(self) -> bool:
        return self.active_session_id is not None

    def start_session(
        self,
        test_name: str,
        selected_motors: list[tuple[str, MotorSide]],
        sampling_interval_ms: int,
    ) -> str:
        """Start a new recording session. Raises RuntimeError if one is already active."""
        if self.active_session_id is not None:
            raise RuntimeError("a recording session is already active; stop it first")

        self.selected_motors = set(selected_motors)
        self._last_status.clear()
        self._last_faults.clear()

        for controller_ip, side in self.selected_motors:
            session = self.registry.sessions.get(controller_ip)
            self.db.upsert_controller(controller_ip, session.config.name if session else "")
            motor_name = ""
            if session is not None:
                motor_name = (
                    session.config.left_motor_name if side is MotorSide.LEFT else session.config.right_motor_name
                )
            self.db.upsert_motor(controller_ip, side, motor_name)

        self.active_session_id = self.db.start_session(test_name, sampling_interval_ms, list(self.selected_motors))
        self.active_test_name = test_name
        self.session_started.emit(self.active_session_id)
        return self.active_session_id

    def stop_session(self) -> None:
        """Stop the active recording session, if any."""
        if self.active_session_id is None:
            return
        session_id = self.active_session_id
        self.db.end_session(session_id, datetime.now(timezone.utc))
        self.active_session_id = None
        self.active_test_name = None
        self.session_stopped.emit(session_id)

    def _hook_session(self, session: ControllerSession) -> None:
        ip_address = session.config.ip_address
        session.snapshot_ready.connect(lambda snapshot, ip=ip_address: self._on_snapshot(ip, snapshot))
        session.command_recorded.connect(lambda record, ip=ip_address: self._on_command(ip, record))
        session.connected_changed.connect(
            lambda connected, ip=ip_address: self._on_connected_changed(ip, connected)
        )

    def _on_snapshot(self, controller_ip: str, snapshot: ControllerSnapshot) -> None:
        if self.active_session_id is None:
            return

        session = self.registry.sessions.get(controller_ip)
        for side, measurement in (
            (MotorSide.LEFT, snapshot.left_motor),
            (MotorSide.RIGHT, snapshot.right_motor),
        ):
            key = (controller_ip, side)
            if key not in self.selected_motors:
                continue

            commanded_speed_reference = 0
            if session is not None and session.command_manager is not None:
                commanded_speed_reference = session.command_manager._motors[side].commanded.speed_reference  # noqa: SLF001

            self.db.record_sample(
                self.active_session_id,
                controller_ip,
                side,
                measurement,
                commanded_speed_reference,
                snapshot.module_voltage_volts,
                snapshot.timestamp,
            )

            previous_status = self._last_status.get(key)
            if previous_status != measurement.rotation_status:
                self.db.record_status_event(
                    self.active_session_id, controller_ip, side, measurement.rotation_status, snapshot.timestamp
                )
                self._last_status[key] = measurement.rotation_status

            previous_faults = self._last_faults.get(key, frozenset())
            if previous_faults != measurement.faults:
                for fault_name in measurement.faults - previous_faults:
                    self.db.record_fault_event(
                        self.active_session_id, controller_ip, side, fault_name, True, snapshot.timestamp
                    )
                for fault_name in previous_faults - measurement.faults:
                    self.db.record_fault_event(
                        self.active_session_id, controller_ip, side, fault_name, False, snapshot.timestamp
                    )
                self._last_faults[key] = measurement.faults

        if self.db.is_disk_space_low():
            logger.warning("Continuing recording session %s despite low disk space", self.active_session_id)

    def _on_command(self, controller_ip: str, record: CommandRecord) -> None:
        if self.active_session_id is None:
            return
        if (controller_ip, record.side) not in self.selected_motors:
            return
        self.db.record_command(self.active_session_id, controller_ip, record)

    def _on_connected_changed(self, controller_ip: str, connected: bool) -> None:
        if self.active_session_id is None:
            return
        if not any(ip == controller_ip for ip, _side in self.selected_motors):
            return
        self.db.record_communication_event(self.active_session_id, controller_ip, connected, datetime.now(timezone.utc))
