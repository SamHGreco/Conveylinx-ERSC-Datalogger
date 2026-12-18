"""Live, connected sessions for configured controllers, shared across GUI screens.

Ties together the acquisition layer (``PollingManager`` for status reads)
and the control layer (``CommandManager`` for motor commands) into a
single object per controller, so the Motor Control and Controller
Configuration screens share exactly one live connection per controller
instead of each screen managing its own.

:class:`ControllerSessionRegistry` owns every :class:`ControllerSession`
for the application and provides :meth:`ControllerSessionRegistry.stop_all_motors`,
used by the window-level "STOP ALL MOTORS" control (see
``gui.main_window``) so Stop is reachable regardless of which tab is
selected, per spec section 3: "The STOP button must remain accessible
regardless of the currently selected GUI tab."
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal

from conveylinx_monitor.acquisition.data_processor import ControllerSnapshot
from conveylinx_monitor.acquisition.polling_manager import PollingManager
from conveylinx_monitor.communication.modbus_client import ModbusClient
from conveylinx_monitor.communication.register_map import OperatingMode
from conveylinx_monitor.control.command_manager import CommandManager
from conveylinx_monitor.control.motor_controller import MotorController, MotorSide
from conveylinx_monitor.utilities.configuration import ApplicationConfig, ControllerConfig

logger = logging.getLogger("conveylinx_monitor.gui.controller_session")


def _parse_operating_mode(value: str) -> OperatingMode:
    """Convert a ControllerConfig.operating_mode string to OperatingMode.

    Unrecognized or empty values become OperatingMode.UNKNOWN, which
    CommandValidator blocks all commands for — a safe default that forces
    the engineer to explicitly confirm "PLC I/O" in Controller
    Configuration before any command can be issued.
    """
    try:
        return OperatingMode(value)
    except ValueError:
        return OperatingMode.UNKNOWN


class ControllerSession(QObject):
    """Owns the live connection (polling + command management) for one configured controller.

    The command channel (``ModbusClient``, ``MotorController``\\ s, and
    ``CommandManager``) is constructed eagerly in ``__init__`` — not
    lazily in :meth:`start` — specifically so :attr:`command_manager` is
    always available immediately after a session is added to a
    :class:`ControllerSessionRegistry`, even before the connection
    succeeds. This matters because GUI code (e.g. the Motor Control tab)
    may react to :attr:`ControllerSessionRegistry.session_added` and build
    a :class:`gui.motor_control.MotorControlView` right away; that would
    otherwise race against :meth:`start` if command-channel construction
    were deferred.
    """

    connected_changed = Signal(bool)
    snapshot_ready = Signal(object)  # ControllerSnapshot
    command_recorded = Signal(object)  # control.command_manager.CommandRecord

    def __init__(
        self,
        controller_config: ControllerConfig,
        app_config: ApplicationConfig,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = controller_config
        self.app_config = app_config
        self.connected = False
        self.latest_snapshot: ControllerSnapshot | None = None
        self.polling_manager: PollingManager | None = None

        self._write_client = ModbusClient(self.config.ip_address, self.config.port)
        left_motor = MotorController(
            self._write_client, MotorSide.LEFT, installed_reversed=self.config.left_motor_installed_reversed
        )
        right_motor = MotorController(
            self._write_client, MotorSide.RIGHT, installed_reversed=self.config.right_motor_installed_reversed
        )
        self.command_manager = CommandManager(
            self.config.ip_address,
            left_motor,
            right_motor,
            hardware_commands_enabled=self.app_config.hardware_commands_enabled,
            operating_mode=_parse_operating_mode(self.config.operating_mode),
            parent=self,
        )
        self.command_manager.command_recorded.connect(self.command_recorded)

    def start(self) -> bool:
        """Open the write-side connection and begin polling. Idempotent.

        Returns:
            True if already running or the command-channel connection
            opened successfully; False if that connection failed.
        """
        if self.polling_manager is not None:
            return True

        if not self._write_client.connect():
            logger.warning("Command channel failed to connect to %s:%s", self.config.ip_address, self.config.port)
            return False

        self.polling_manager = PollingManager(
            polling_interval_ms=self.app_config.polling_interval_ms, parent=self
        )
        self.polling_manager.controller_connected.connect(self._on_connected)
        self.polling_manager.controller_disconnected.connect(self._on_disconnected)
        self.polling_manager.snapshot_ready.connect(self._on_snapshot)
        self.polling_manager.add_controller(self.config.ip_address, self.config.port)
        return True

    def stop(self) -> None:
        """Close the connection and stop polling. Safe to call repeatedly."""
        if self.polling_manager is not None:
            self.polling_manager.shutdown()
            self.polling_manager.setParent(None)
            self.polling_manager = None
        self._write_client.close()
        if self.connected:
            self.connected = False
            self.connected_changed.emit(False)

    def request_stop_all_motors(self) -> None:
        """Request Stop for both motors on this controller.

        Unlike other commands, this works whenever a command channel
        exists, independent of any GUI "Enable Control" gate — matching
        CommandValidator.validate_stop, which only requires a connection.
        """
        self.command_manager.request_stop(MotorSide.LEFT)
        self.command_manager.request_stop(MotorSide.RIGHT)

    def _on_connected(self, _ip_address: str) -> None:
        self.connected = True
        if self.command_manager is not None:
            self.command_manager.set_connected(True)
        self.connected_changed.emit(True)

    def _on_disconnected(self, _ip_address: str) -> None:
        self.connected = False
        if self.command_manager is not None:
            self.command_manager.set_connected(False)
        self.connected_changed.emit(False)

    def _on_snapshot(self, _ip_address: str, snapshot: ControllerSnapshot) -> None:
        self.latest_snapshot = snapshot
        if self.command_manager is not None:
            self.command_manager.update_snapshot(snapshot)
        self.snapshot_ready.emit(snapshot)


class ControllerSessionRegistry(QObject):
    """Owns every :class:`ControllerSession` for the application."""

    session_added = Signal(object)  # ControllerSession
    session_removed = Signal(str)  # ip_address

    def __init__(self, app_config: ApplicationConfig, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.app_config = app_config
        self.sessions: dict[str, ControllerSession] = {}

    def add(self, controller_config: ControllerConfig) -> ControllerSession:
        """Create (but do not yet connect) a session for the given controller config."""
        if controller_config.ip_address in self.sessions:
            return self.sessions[controller_config.ip_address]
        session = ControllerSession(controller_config, self.app_config, parent=self)
        self.sessions[controller_config.ip_address] = session
        self.session_added.emit(session)
        return session

    def remove(self, ip_address: str) -> None:
        """Stop and remove the session for the given controller, if present."""
        session = self.sessions.pop(ip_address, None)
        if session is not None:
            session.stop()
            session.setParent(None)
            self.session_removed.emit(ip_address)

    def stop_all_motors(self) -> None:
        """Request Stop for every motor on every connected controller.

        Used by the window-level "STOP ALL MOTORS" control.
        """
        for session in self.sessions.values():
            session.request_stop_all_motors()

    def set_hardware_commands_enabled(self, enabled: bool) -> None:
        """Update the hardware-commands safety gate for new *and* existing sessions.

        ``CommandManager.hardware_commands_enabled`` is copied by value at
        construction time, so toggling ``ApplicationConfig.hardware_commands_enabled``
        alone would not affect already-connected controllers. This method
        updates both the shared config (for sessions connected later) and
        every currently-live session's ``CommandManager`` (so the change
        takes effect immediately for controllers already connected).
        """
        self.app_config.hardware_commands_enabled = enabled
        for session in self.sessions.values():
            session.command_manager.hardware_commands_enabled = enabled

    def shutdown(self) -> None:
        """Stop and remove every session (e.g. on application close)."""
        for ip_address in list(self.sessions):
            self.remove(ip_address)
