"""Manages configured controllers: connection lifecycle and reconnection.

Each controller runs on its own background ``QThread`` so a slow or
unreachable controller never blocks the GUI and never interrupts
communication with other, healthy controllers (spec section 2, items 7-9).

**Phase 2 scope: read-only.** This class only polls the PLC I/O Mode input
assembly (status/monitoring data); it has no motor command (write)
capability. Continuous polling plus engineering-unit conversion for display
is wired up to the GUI in Phase 3/7.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from PySide6.QtCore import QMetaObject, QObject, Qt, QThread, QTimer, Signal, Slot

from .modbus_client import DEFAULT_MODBUS_PORT, ModbusClient, ModbusReadError
from .register_map import INPUT_ASSEMBLY

logger = logging.getLogger("conveylinx_monitor.communication.controller_manager")

RECONNECT_INTERVAL_MS = 2000


class _ControllerWorker(QObject):
    """Runs on a dedicated QThread: owns one ModbusClient and polls it.

    Internal to :mod:`controller_manager`; GUI and acquisition code should
    only interact with :class:`ControllerManager`.
    """

    connected_changed = Signal(str, bool)
    input_assembly_read = Signal(str, list, object)  # ip_address, registers, timestamp (UTC)
    read_error = Signal(str, str)

    def __init__(
        self,
        ip_address: str,
        port: int,
        polling_interval_ms: int,
        reconnect_interval_ms: int = RECONNECT_INTERVAL_MS,
    ) -> None:
        super().__init__()
        self.ip_address = ip_address
        self.port = port
        self.polling_interval_ms = polling_interval_ms
        self.reconnect_interval_ms = reconnect_interval_ms
        self._client: ModbusClient | None = None
        self._connected = False
        self._poll_timer: QTimer | None = None
        self._reconnect_timer: QTimer | None = None

    @Slot()
    def start(self) -> None:
        """Entry point invoked once this worker's thread's event loop is running."""
        self._client = ModbusClient(self.ip_address, self.port)

        self._poll_timer = QTimer()
        self._poll_timer.setInterval(self.polling_interval_ms)
        self._poll_timer.timeout.connect(self._poll)

        self._reconnect_timer = QTimer()
        self._reconnect_timer.setInterval(self.reconnect_interval_ms)
        self._reconnect_timer.timeout.connect(self._try_connect)

        self._try_connect()

    @Slot()
    def stop(self) -> None:
        """Stop polling/reconnect timers and close the connection."""
        if self._poll_timer:
            self._poll_timer.stop()
        if self._reconnect_timer:
            self._reconnect_timer.stop()
        if self._client:
            self._client.close()
        self._set_connected(False)

    def _set_connected(self, connected: bool) -> None:
        if connected != self._connected:
            self._connected = connected
            self.connected_changed.emit(self.ip_address, connected)

    def _try_connect(self) -> None:
        assert self._client is not None
        try:
            ok = self._client.connect()
        except Exception:  # pragma: no cover - defensive against unexpected pymodbus errors
            logger.exception("Unexpected error connecting to %s", self.ip_address)
            ok = False

        if ok:
            logger.info("Connected to controller %s:%s", self.ip_address, self.port)
            assert self._reconnect_timer is not None and self._poll_timer is not None
            self._reconnect_timer.stop()
            self._poll_timer.start()
            self._set_connected(True)
        else:
            logger.warning("Unable to connect to controller %s:%s; will retry", self.ip_address, self.port)
            assert self._reconnect_timer is not None and self._poll_timer is not None
            self._poll_timer.stop()
            self._set_connected(False)
            if not self._reconnect_timer.isActive():
                self._reconnect_timer.start()

    def _poll(self) -> None:
        assert self._client is not None and self._poll_timer is not None and self._reconnect_timer is not None
        try:
            registers = self._client.read_assembly(INPUT_ASSEMBLY)
        except ModbusReadError as exc:
            logger.warning("Read failed for %s: %s", self.ip_address, exc)
            self.read_error.emit(self.ip_address, str(exc))
            self._poll_timer.stop()
            self._client.close()
            self._set_connected(False)
            self._reconnect_timer.start()
            return
        except Exception as exc:  # pragma: no cover - defensive against unexpected pymodbus errors
            logger.exception("Unexpected error reading from %s", self.ip_address)
            self.read_error.emit(self.ip_address, str(exc))
            self._poll_timer.stop()
            self._client.close()
            self._set_connected(False)
            self._reconnect_timer.start()
            return

        timestamp = datetime.now(timezone.utc)
        self.input_assembly_read.emit(self.ip_address, registers, timestamp)


class ControllerManager(QObject):
    """Owns and supervises all configured controller connections.

    Does not block the GUI thread: each controller's Modbus I/O runs on its
    own ``QThread``, and results are delivered back via Qt signals.
    """

    controller_connected = Signal(str)
    controller_disconnected = Signal(str)
    input_assembly_read = Signal(str, list, object)
    read_error = Signal(str, str)

    def __init__(
        self,
        polling_interval_ms: int = 500,
        reconnect_interval_ms: int = RECONNECT_INTERVAL_MS,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.polling_interval_ms = polling_interval_ms
        self.reconnect_interval_ms = reconnect_interval_ms
        self._threads: dict[str, QThread] = {}
        self._workers: dict[str, _ControllerWorker] = {}

    def add_controller(self, ip_address: str, port: int = DEFAULT_MODBUS_PORT) -> None:
        """Start connecting to and polling the given controller."""
        if ip_address in self._workers:
            logger.warning("Controller %s already added; ignoring duplicate", ip_address)
            return

        thread = QThread()
        worker = _ControllerWorker(ip_address, port, self.polling_interval_ms, self.reconnect_interval_ms)
        worker.moveToThread(thread)

        thread.started.connect(worker.start)
        worker.connected_changed.connect(self._on_connected_changed)
        worker.input_assembly_read.connect(self.input_assembly_read)
        worker.read_error.connect(self.read_error)

        self._threads[ip_address] = thread
        self._workers[ip_address] = worker
        thread.start()

    def remove_controller(self, ip_address: str) -> None:
        """Stop and disconnect the given controller, if present."""
        thread = self._threads.pop(ip_address, None)
        worker = self._workers.pop(ip_address, None)
        if worker is not None:
            QMetaObject.invokeMethod(worker, "stop", Qt.ConnectionType.BlockingQueuedConnection)
        if thread is not None:
            thread.quit()
            thread.wait(2000)

    def shutdown(self) -> None:
        """Stop and disconnect all controllers."""
        for ip_address in list(self._threads):
            self.remove_controller(ip_address)

    def is_connected(self, ip_address: str) -> bool:
        worker = self._workers.get(ip_address)
        return bool(worker and worker._connected)  # noqa: SLF001 - internal, same-module cooperation

    def _on_connected_changed(self, ip_address: str, connected: bool) -> None:
        if connected:
            self.controller_connected.emit(ip_address)
        else:
            self.controller_disconnected.emit(ip_address)
