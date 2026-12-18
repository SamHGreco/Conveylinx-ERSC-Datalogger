"""Background polling loop(s) per controller, isolated from the GUI thread.

Wraps :class:`communication.controller_manager.ControllerManager`:
subscribes to its raw Input Assembly reads, converts them to
engineering-unit :class:`~acquisition.data_processor.ControllerSnapshot`
objects via :mod:`acquisition.data_processor`, and re-emits them as its own
Qt signals. GUI (Phase 7) and database recording (Phase 6) code should use
this class rather than talking to ``ControllerManager`` directly, so the
communication layer stays raw/transport-only.
"""

from __future__ import annotations

import logging
from datetime import datetime

from PySide6.QtCore import QObject, Signal

from conveylinx_monitor.communication.controller_manager import (
    RECONNECT_INTERVAL_MS,
    ControllerManager,
)
from conveylinx_monitor.communication.modbus_client import DEFAULT_MODBUS_PORT

from .data_processor import ControllerSnapshot, process_input_assembly

logger = logging.getLogger("conveylinx_monitor.acquisition.polling_manager")


class PollingManager(QObject):
    """Polls configured controllers and emits engineering-unit measurements."""

    controller_connected = Signal(str)
    controller_disconnected = Signal(str)
    snapshot_ready = Signal(str, object)  # ip_address, ControllerSnapshot
    read_error = Signal(str, str)

    def __init__(
        self,
        polling_interval_ms: int = 500,
        reconnect_interval_ms: int = RECONNECT_INTERVAL_MS,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._controller_manager = ControllerManager(polling_interval_ms, reconnect_interval_ms, self)
        self._controller_manager.controller_connected.connect(self.controller_connected)
        self._controller_manager.controller_disconnected.connect(self.controller_disconnected)
        self._controller_manager.input_assembly_read.connect(self._on_input_assembly_read)
        self._controller_manager.read_error.connect(self.read_error)
        self._latest: dict[str, ControllerSnapshot] = {}

    def add_controller(self, ip_address: str, port: int = DEFAULT_MODBUS_PORT) -> None:
        """Start connecting to and polling the given controller."""
        self._controller_manager.add_controller(ip_address, port)

    def remove_controller(self, ip_address: str) -> None:
        """Stop and disconnect the given controller, if present."""
        self._latest.pop(ip_address, None)
        self._controller_manager.remove_controller(ip_address)

    def shutdown(self) -> None:
        """Stop and disconnect all controllers."""
        self._controller_manager.shutdown()
        self._latest.clear()

    def is_connected(self, ip_address: str) -> bool:
        return self._controller_manager.is_connected(ip_address)

    def latest_snapshot(self, ip_address: str) -> ControllerSnapshot | None:
        """Return the most recently processed snapshot for a controller, if any."""
        return self._latest.get(ip_address)

    def _on_input_assembly_read(self, ip_address: str, registers: list[int], timestamp: datetime) -> None:
        try:
            snapshot = process_input_assembly(registers, timestamp)
        except ValueError:
            logger.exception("Failed to process input assembly for %s", ip_address)
            return

        self._latest[ip_address] = snapshot
        self.snapshot_ready.emit(ip_address, snapshot)
