"""Start, stop, direction, speed, brake, and speed-control-method widgets.

Implements the Motor Control section (spec section 3) for a single motor
port. Every control routes through a
:class:`control.command_manager.CommandManager`, so each click is
validated, safety-gated (``hardware_commands_enabled``), and logged
exactly as everywhere else in the application. This widget never talks to
Modbus directly.

Per spec section 4 ("Safety architecture"): a deliberate "Enable Control"
action is required before Start/Direction/Speed/Brake/Speed-Control-Method/
Acceleration/Deceleration controls become active. **Stop is intentionally
excluded from that gate** and stays enabled whenever the controller is
connected, matching :meth:`control.command_validator.CommandValidator.validate_stop`,
which only requires a connection — never blocked by the enable gate, motor
state, or faults.

Per spec section 3.C: the speed slider never transmits while being
dragged; only "Apply Speed" does. The same pattern is used for brake
method, speed control method, and acceleration/deceleration.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from conveylinx_monitor.acquisition.data_processor import ControllerSnapshot, MotorMeasurement
from conveylinx_monitor.control.command_manager import CommandManager, CommandOutcome, CommandRecord
from conveylinx_monitor.control.motor_controller import (
    MAX_ACCELERATION_MS,
    MAX_DECELERATION_MS,
    MAX_SPEED_REFERENCE,
    MIN_ACCELERATION_MS,
    MIN_DECELERATION_MS,
    MIN_SPEED_REFERENCE,
    BrakeMethod,
    Direction,
    MotorSide,
    SpeedControlMethod,
)
from conveylinx_monitor.gui.controller_session import ControllerSession, ControllerSessionRegistry
from conveylinx_monitor.utilities.configuration import ApplicationConfig

_BRAKE_METHOD_LABELS: dict[BrakeMethod, str] = {
    BrakeMethod.STANDARD: "Standard",
    BrakeMethod.FREE_COAST: "Free Coast",
    BrakeMethod.SERVO_1: "Servo 1",
    BrakeMethod.SERVO_2: "Servo 2",
}
_SPEED_CONTROL_METHOD_LABELS: dict[SpeedControlMethod, str] = {
    SpeedControlMethod.OPEN_LOOP: "Open Loop",
    SpeedControlMethod.CLOSED_LOOP: "Closed Loop",
}


class MotorControlPanel(QWidget):
    """Start/stop, direction, speed, brake, speed-control-method, and
    acceleration/deceleration controls for one motor port."""

    def __init__(
        self,
        command_manager: CommandManager,
        side: MotorSide,
        display_name: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.command_manager = command_manager
        self.side = side
        self._connected = False

        self._build_ui(display_name)
        self.command_manager.command_recorded.connect(self._on_command_recorded)
        self.set_connected(False)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self, display_name: str) -> None:
        root = QVBoxLayout(self)
        group = QGroupBox(display_name)
        root.addWidget(group)
        layout = QVBoxLayout(group)

        status_row = QHBoxLayout()
        self.status_label = QLabel("Status: unknown")
        self.fault_label = QLabel("")
        self.fault_label.setStyleSheet("color: red;")
        status_row.addWidget(self.status_label)
        status_row.addWidget(self.fault_label)
        status_row.addStretch()
        layout.addLayout(status_row)

        self.enable_checkbox = QCheckBox("Enable Control")
        self.enable_checkbox.toggled.connect(self._on_enable_toggled)
        layout.addWidget(self.enable_checkbox)

        start_stop_row = QHBoxLayout()
        self.start_button = QPushButton("Start")
        self.stop_button = QPushButton("Stop")
        self.start_button.clicked.connect(self._on_start_clicked)
        self.stop_button.clicked.connect(self._on_stop_clicked)
        start_stop_row.addWidget(self.start_button)
        start_stop_row.addWidget(self.stop_button)
        layout.addLayout(start_stop_row)

        direction_row = QHBoxLayout()
        direction_row.addWidget(QLabel("Direction:"))
        self.forward_button = QPushButton("Forward")
        self.reverse_button = QPushButton("Reverse")
        self.forward_button.setCheckable(True)
        self.reverse_button.setCheckable(True)
        self.forward_button.setChecked(True)
        self.forward_button.clicked.connect(lambda: self._on_direction_clicked(Direction.FORWARD))
        self.reverse_button.clicked.connect(lambda: self._on_direction_clicked(Direction.REVERSE))
        direction_row.addWidget(self.forward_button)
        direction_row.addWidget(self.reverse_button)
        layout.addLayout(direction_row)

        speed_row = QHBoxLayout()
        speed_row.addWidget(QLabel("Speed (0-1000, %PWM x10):"))
        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(MIN_SPEED_REFERENCE, MAX_SPEED_REFERENCE)
        self.speed_spinbox = QSpinBox()
        self.speed_spinbox.setRange(MIN_SPEED_REFERENCE, MAX_SPEED_REFERENCE)
        self.speed_slider.valueChanged.connect(self.speed_spinbox.setValue)
        self.speed_spinbox.valueChanged.connect(self.speed_slider.setValue)
        self.apply_speed_button = QPushButton("Apply Speed")
        self.apply_speed_button.clicked.connect(self._on_apply_speed_clicked)
        speed_row.addWidget(self.speed_slider)
        speed_row.addWidget(self.speed_spinbox)
        speed_row.addWidget(self.apply_speed_button)
        layout.addLayout(speed_row)

        brake_row = QHBoxLayout()
        brake_row.addWidget(QLabel("Brake Method:"))
        self.brake_combo = QComboBox()
        for method, label in _BRAKE_METHOD_LABELS.items():
            self.brake_combo.addItem(label, method)
        self.apply_brake_button = QPushButton("Apply Brake Method")
        self.apply_brake_button.clicked.connect(self._on_apply_brake_clicked)
        brake_row.addWidget(self.brake_combo)
        brake_row.addWidget(self.apply_brake_button)
        layout.addLayout(brake_row)

        speed_control_method_row = QHBoxLayout()
        speed_control_method_row.addWidget(QLabel("Speed Control Method:"))
        self.speed_control_method_combo = QComboBox()
        for method, label in _SPEED_CONTROL_METHOD_LABELS.items():
            self.speed_control_method_combo.addItem(label, method)
        self.apply_speed_control_method_button = QPushButton("Apply Speed Control Method")
        self.apply_speed_control_method_button.clicked.connect(
            self._on_apply_speed_control_method_clicked
        )
        speed_control_method_row.addWidget(self.speed_control_method_combo)
        speed_control_method_row.addWidget(self.apply_speed_control_method_button)
        layout.addLayout(speed_control_method_row)

        acceleration_row = QHBoxLayout()
        acceleration_row.addWidget(QLabel("Acceleration (ms):"))
        self.acceleration_spinbox = QSpinBox()
        self.acceleration_spinbox.setRange(0, MAX_ACCELERATION_MS)
        self.acceleration_spinbox.setValue(MIN_ACCELERATION_MS)
        self.apply_acceleration_button = QPushButton("Apply Acceleration")
        self.apply_acceleration_button.clicked.connect(self._on_apply_acceleration_clicked)
        acceleration_row.addWidget(self.acceleration_spinbox)
        acceleration_row.addWidget(self.apply_acceleration_button)
        layout.addLayout(acceleration_row)

        deceleration_row = QHBoxLayout()
        deceleration_row.addWidget(QLabel("Deceleration (ms):"))
        self.deceleration_spinbox = QSpinBox()
        self.deceleration_spinbox.setRange(MIN_DECELERATION_MS, MAX_DECELERATION_MS)
        self.apply_deceleration_button = QPushButton("Apply Deceleration")
        self.apply_deceleration_button.clicked.connect(self._on_apply_deceleration_clicked)
        deceleration_row.addWidget(self.deceleration_spinbox)
        deceleration_row.addWidget(self.apply_deceleration_button)
        layout.addLayout(deceleration_row)

        self.last_command_label = QLabel("Last command: none")
        layout.addWidget(self.last_command_label)

        self._gated_widgets = (
            self.start_button,
            self.forward_button,
            self.reverse_button,
            self.apply_speed_button,
            self.apply_brake_button,
            self.apply_speed_control_method_button,
            self.apply_acceleration_button,
            self.apply_deceleration_button,
        )

    # ------------------------------------------------------------------
    # External API: connection/status updates
    # ------------------------------------------------------------------
    def set_connected(self, connected: bool) -> None:
        """Update whether the owning controller is currently connected."""
        self._connected = connected
        self.stop_button.setEnabled(connected)
        self.enable_checkbox.setEnabled(connected)
        if not connected:
            self.enable_checkbox.setChecked(False)
            self.status_label.setText("Status: disconnected")
            self.fault_label.setText("")
        self._refresh_gated_widgets()

    def update_measurement(self, measurement: MotorMeasurement) -> None:
        """Refresh the displayed actual status from a new acquisition snapshot."""
        state = "running" if measurement.running else "stopped"
        self.status_label.setText(
            f"Status: {state} ({measurement.rotation_status}) | "
            f"{measurement.frequency_hz} Hz | {measurement.current_amps:.2f} A"
        )
        if measurement.has_fault:
            self.fault_label.setText("FAULT: " + ", ".join(sorted(measurement.faults)))
        else:
            self.fault_label.setText("")

    # ------------------------------------------------------------------
    # Internal: enable-control gate
    # ------------------------------------------------------------------
    def _on_enable_toggled(self, _checked: bool) -> None:
        self._refresh_gated_widgets()

    def _refresh_gated_widgets(self) -> None:
        enabled = self._connected and self.enable_checkbox.isChecked()
        for widget in self._gated_widgets:
            widget.setEnabled(enabled)

    # ------------------------------------------------------------------
    # Internal: command handlers
    # ------------------------------------------------------------------
    def _on_start_clicked(self) -> None:
        self.command_manager.request_start(self.side)

    def _on_stop_clicked(self) -> None:
        self.command_manager.request_stop(self.side)

    def _on_direction_clicked(self, direction: Direction) -> None:
        self.forward_button.setChecked(direction == Direction.FORWARD)
        self.reverse_button.setChecked(direction == Direction.REVERSE)
        self.command_manager.request_direction(self.side, direction)

    def _on_apply_speed_clicked(self) -> None:
        self.command_manager.request_speed(self.side, self.speed_spinbox.value())

    def _on_apply_brake_clicked(self) -> None:
        method = self.brake_combo.currentData()
        self.command_manager.request_brake_method(self.side, method)

    def _on_apply_speed_control_method_clicked(self) -> None:
        method = self.speed_control_method_combo.currentData()
        self.command_manager.request_speed_control_method(self.side, method)

    def _on_apply_acceleration_clicked(self) -> None:
        self.command_manager.request_acceleration(self.side, self.acceleration_spinbox.value())

    def _on_apply_deceleration_clicked(self) -> None:
        self.command_manager.request_deceleration(self.side, self.deceleration_spinbox.value())

    def _on_command_recorded(self, record: CommandRecord) -> None:
        if record.side != self.side:
            return
        text = f"Last command: {record.command_type.value} -> {record.outcome.value}"
        if record.details:
            text += f" ({record.details})"
        self.last_command_label.setText(text)
        if record.command_type.value == "set_direction" and record.outcome != CommandOutcome.ACCEPTED:
            # The click already toggled the button optimistically; revert
            # to the actual commanded direction if the command was blocked
            # or failed.
            motor = self.command_manager._motors[self.side]  # noqa: SLF001 - same-package cooperation
            self.forward_button.setChecked(motor.commanded.direction == Direction.FORWARD)
            self.reverse_button.setChecked(motor.commanded.direction == Direction.REVERSE)


class MotorControlView(QWidget):
    """Motor Control section for one controller: left and right motor panels."""

    def __init__(
        self,
        command_manager: CommandManager,
        left_name: str = "Left Motor",
        right_name: str = "Right Motor",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.command_manager = command_manager

        layout = QHBoxLayout(self)
        self.left_panel = MotorControlPanel(command_manager, MotorSide.LEFT, left_name)
        self.right_panel = MotorControlPanel(command_manager, MotorSide.RIGHT, right_name)
        layout.addWidget(self.left_panel)
        layout.addWidget(self.right_panel)

    def set_connected(self, connected: bool) -> None:
        self.left_panel.set_connected(connected)
        self.right_panel.set_connected(connected)

    def update_snapshot(self, snapshot: ControllerSnapshot) -> None:
        """Refresh both panels from a new acquisition.data_processor.ControllerSnapshot."""
        self.left_panel.update_measurement(snapshot.left_motor)
        self.right_panel.update_measurement(snapshot.right_motor)


class MotorControlTab(QWidget):
    """Motor Control section: pick a connected controller, then control its
    left/right motors via :class:`MotorControlView`.

    Controllers are connected from the Controller Configuration screen
    (:mod:`gui.controller_settings`), which shares the same
    :class:`gui.controller_session.ControllerSessionRegistry` passed in
    here — there is exactly one live connection per controller for the
    whole application. Supports selecting between multiple simultaneously
    connected controllers (spec section 2: "Support simultaneous
    monitoring of multiple controllers").
    """

    def __init__(self, registry: ControllerSessionRegistry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.registry = registry
        self.registry.session_added.connect(self._on_session_added)
        self.registry.session_removed.connect(self._on_session_removed)

        self._current_session: ControllerSession | None = None
        self.view: MotorControlView | None = None

        self._layout = QVBoxLayout(self)

        config = registry.app_config
        if config.hardware_commands_enabled:
            mode_text = "⚠ HARDWARE COMMANDS ENABLED — commands sent here WILL reach connected controllers"
        else:
            mode_text = "Hardware commands disabled — commands are validated but never transmitted"
        self.mode_label = QLabel(mode_text)
        self.mode_label.setStyleSheet("font-weight: bold;")
        self._layout.addWidget(self.mode_label)

        selector_row = QHBoxLayout()
        selector_row.addWidget(QLabel("Controller:"))
        self.controller_combo = QComboBox()
        self.controller_combo.currentIndexChanged.connect(self._on_controller_selected)
        selector_row.addWidget(self.controller_combo)
        selector_row.addStretch()
        self._layout.addLayout(selector_row)

        self._placeholder = QLabel(
            "Connect a controller from the Controller Configuration tab to begin."
        )
        self._layout.addWidget(self._placeholder)

        # Pick up any controllers already connected before this tab was created.
        for session in registry.sessions.values():
            self._on_session_added(session)

    def _on_session_added(self, session: ControllerSession) -> None:
        display_name = session.config.name or session.config.ip_address
        self.controller_combo.addItem(f"{display_name} ({session.config.ip_address})", session)
        if self.controller_combo.count() == 1:
            self.controller_combo.setCurrentIndex(0)

    def _on_session_removed(self, ip_address: str) -> None:
        for index in range(self.controller_combo.count()):
            session = self.controller_combo.itemData(index)
            if session is not None and session.config.ip_address == ip_address:
                self.controller_combo.removeItem(index)
                break

    def _on_controller_selected(self, index: int) -> None:
        session = self.controller_combo.itemData(index) if index >= 0 else None
        self._switch_to(session)

    def _switch_to(self, session: ControllerSession | None) -> None:
        if self._current_session is not None:
            self._current_session.connected_changed.disconnect(self._on_current_connected_changed)
            self._current_session.snapshot_ready.disconnect(self._on_current_snapshot_ready)
            self._current_session = None

        if self.view is not None:
            self.view.setParent(None)
            self.view.deleteLater()
            self.view = None

        if session is None:
            self._placeholder.show()
            return

        self._placeholder.hide()
        self._current_session = session
        self.view = MotorControlView(
            session.command_manager,
            left_name=session.config.left_motor_name,
            right_name=session.config.right_motor_name,
        )
        self._layout.addWidget(self.view)
        self.view.set_connected(session.connected)
        if session.latest_snapshot is not None:
            self.view.update_snapshot(session.latest_snapshot)
        session.connected_changed.connect(self._on_current_connected_changed)
        session.snapshot_ready.connect(self._on_current_snapshot_ready)

    def _on_current_connected_changed(self, connected: bool) -> None:
        if self.view is not None:
            self.view.set_connected(connected)

    def _on_current_snapshot_ready(self, snapshot: ControllerSnapshot) -> None:
        if self.view is not None:
            self.view.update_snapshot(snapshot)


