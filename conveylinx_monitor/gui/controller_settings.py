"""Controller IP/motor naming/polling configuration screen.

Allows engineers to add, remove, and connect/disconnect configured
controllers; assign per-motor display names and installation orientation;
and edit the global polling interval — all backed by
:class:`utilities.configuration.ApplicationConfig`, persisted immediately
on every change. Connecting a controller here creates (or reuses) its
:class:`gui.controller_session.ControllerSession` via the shared
:class:`gui.controller_session.ControllerSessionRegistry`, which the Motor
Control tab then picks up automatically — there is exactly one live
connection per controller for the whole application.

The Operating Mode field defaults to "Unknown" rather than assuming "PLC
I/O": per the project's safety requirements, the application never changes
a controller's operating mode automatically, and CommandValidator blocks
all motor commands until the engineer explicitly confirms the mode here.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from conveylinx_monitor.communication.modbus_client import DEFAULT_MODBUS_PORT
from conveylinx_monitor.communication.register_map import OperatingMode
from conveylinx_monitor.gui.controller_session import ControllerSession, ControllerSessionRegistry
from conveylinx_monitor.utilities.configuration import (
    DEFAULT_CONFIG_PATH,
    ApplicationConfig,
    ControllerConfig,
)

_OPERATING_MODE_CHOICES = (
    OperatingMode.UNKNOWN.value,
    OperatingMode.PLC_IO.value,
    OperatingMode.STAND_ALONE_NDC.value,
)

_ENABLE_HARDWARE_COMMANDS_CONFIRMATION_TEXT = (
    "This will allow motor Start/Stop/Direction/Speed/Brake/Acceleration/"
    "Deceleration commands to be transmitted to REAL, connected hardware "
    "controllers — not simulated ones.\n\n"
    "Before continuing, confirm:\n"
    "  • You have verified live monitoring (current/frequency/status) "
    "against physical reality for this controller.\n"
    "  • The conveyor area is clear, and hardwired safety devices "
    "(E-stop, guards) are in place and independently functional.\n"
    "  • You are prepared to physically observe the motor while testing.\n\n"
    "Enable hardware commands now?"
)


class _ControllerRow(QWidget):
    """One row in the configured-controllers list: status + connect/remove."""

    def __init__(self, panel: "ControllerConfigPanel", controller_config: ControllerConfig) -> None:
        super().__init__()
        self.panel = panel
        self.config = controller_config
        self._session: ControllerSession | None = None

        layout = QHBoxLayout(self)
        display_name = controller_config.name or controller_config.ip_address
        mode_text = controller_config.operating_mode or "operating mode not set"
        self.label = QLabel(f"{display_name} — {controller_config.ip_address}:{controller_config.port} ({mode_text})")
        layout.addWidget(self.label)
        self.status_label = QLabel("Not connected")
        layout.addWidget(self.status_label)
        layout.addStretch()
        self.connect_button = QPushButton("Connect")
        self.connect_button.clicked.connect(self._on_connect_clicked)
        layout.addWidget(self.connect_button)
        self.remove_button = QPushButton("Remove")
        self.remove_button.clicked.connect(self._on_remove_clicked)
        layout.addWidget(self.remove_button)

    def _on_connect_clicked(self) -> None:
        if self._session is not None:
            self.panel.registry.remove(self.config.ip_address)
            self._session = None
            self.connect_button.setText("Connect")
            self.status_label.setText("Not connected")
            return

        session = self.panel.registry.add(self.config)
        self._session = session
        session.connected_changed.connect(self._on_connected_changed)
        if not session.start():
            self.status_label.setText("Failed to connect (command channel)")
            self.panel.registry.remove(self.config.ip_address)
            self._session = None
            return
        self.status_label.setText("Connecting...")
        self.connect_button.setText("Disconnect")

    def _on_connected_changed(self, connected: bool) -> None:
        self.status_label.setText("Connected" if connected else "Disconnected")

    def _on_remove_clicked(self) -> None:
        self.panel.remove_controller(self.config)


class ControllerConfigPanel(QWidget):
    """Controller Configuration section: add/remove/connect controllers,
    per-motor naming/orientation, the global polling interval, and the
    master hardware-commands safety gate."""

    def __init__(
        self,
        registry: ControllerSessionRegistry,
        config_path: str = DEFAULT_CONFIG_PATH,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.registry = registry
        self.app_config: ApplicationConfig = registry.app_config
        self.config_path = config_path

        layout = QVBoxLayout(self)

        self.hardware_enabled_checkbox = QCheckBox(
            "Enable Hardware Commands (send real commands to connected controllers)"
        )
        self.hardware_enabled_checkbox.setStyleSheet("font-weight: bold;")
        self.hardware_enabled_checkbox.setChecked(self.app_config.hardware_commands_enabled)
        self.hardware_enabled_checkbox.toggled.connect(self._on_hardware_enabled_toggled)
        layout.addWidget(self.hardware_enabled_checkbox)

        polling_row = QHBoxLayout()
        polling_row.addWidget(QLabel("Polling Interval (ms):"))
        self.polling_spinbox = QSpinBox()
        self.polling_spinbox.setRange(100, 60000)
        self.polling_spinbox.setValue(self.app_config.polling_interval_ms)
        self.polling_spinbox.valueChanged.connect(self._on_polling_interval_changed)
        polling_row.addWidget(self.polling_spinbox)
        polling_row.addStretch()
        layout.addLayout(polling_row)

        add_group = QGroupBox("Add Controller")
        add_form = QFormLayout(add_group)
        self.ip_edit = QLineEdit()
        add_form.addRow("IP Address:", self.ip_edit)
        self.port_spinbox = QSpinBox()
        self.port_spinbox.setRange(1, 65535)
        self.port_spinbox.setValue(DEFAULT_MODBUS_PORT)
        add_form.addRow("Port:", self.port_spinbox)
        self.name_edit = QLineEdit()
        add_form.addRow("Name:", self.name_edit)
        self.operating_mode_combo = QComboBox()
        self.operating_mode_combo.addItems(_OPERATING_MODE_CHOICES)
        add_form.addRow("Operating Mode:", self.operating_mode_combo)
        self.left_name_edit = QLineEdit("Left Motor")
        add_form.addRow("Left Motor Name:", self.left_name_edit)
        self.left_reversed_checkbox = QCheckBox("Left motor installed reversed")
        add_form.addRow("", self.left_reversed_checkbox)
        self.right_name_edit = QLineEdit("Right Motor")
        add_form.addRow("Right Motor Name:", self.right_name_edit)
        self.right_reversed_checkbox = QCheckBox("Right motor installed reversed")
        add_form.addRow("", self.right_reversed_checkbox)
        self.add_button = QPushButton("Add Controller")
        self.add_button.clicked.connect(self._on_add_clicked)
        add_form.addRow("", self.add_button)
        layout.addWidget(add_group)

        layout.addWidget(QLabel("Configured Controllers:"))
        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget)

        for controller_config in self.app_config.controllers:
            self._add_row(controller_config)

    def _on_polling_interval_changed(self, value: int) -> None:
        self.app_config.polling_interval_ms = value
        self.app_config.save(self.config_path)

    def _on_hardware_enabled_toggled(self, checked: bool) -> None:
        if checked and not self._confirm_enable_hardware_commands():
            # Revert without re-triggering this handler.
            self.hardware_enabled_checkbox.blockSignals(True)
            self.hardware_enabled_checkbox.setChecked(False)
            self.hardware_enabled_checkbox.blockSignals(False)
            return
        self.registry.set_hardware_commands_enabled(checked)
        self.app_config.save(self.config_path)

    def _confirm_enable_hardware_commands(self) -> bool:
        """Block on an explicit Yes/No confirmation before enabling hardware commands.

        Split out from :meth:`_on_hardware_enabled_toggled` so tests can
        override this single method instead of mocking ``QMessageBox``.
        """
        reply = QMessageBox.warning(
            self,
            "Enable Hardware Commands",
            _ENABLE_HARDWARE_COMMANDS_CONFIRMATION_TEXT,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    def _on_add_clicked(self) -> None:
        ip_address = self.ip_edit.text().strip()
        if not ip_address:
            return

        controller_config = ControllerConfig(
            ip_address=ip_address,
            port=self.port_spinbox.value(),
            name=self.name_edit.text().strip(),
            operating_mode=self.operating_mode_combo.currentText(),
            left_motor_name=self.left_name_edit.text().strip() or "Left Motor",
            right_motor_name=self.right_name_edit.text().strip() or "Right Motor",
            left_motor_installed_reversed=self.left_reversed_checkbox.isChecked(),
            right_motor_installed_reversed=self.right_reversed_checkbox.isChecked(),
        )
        self.app_config.controllers.append(controller_config)
        self.app_config.save(self.config_path)
        self._add_row(controller_config)

        self.ip_edit.clear()
        self.name_edit.clear()
        self.operating_mode_combo.setCurrentIndex(0)
        self.left_name_edit.setText("Left Motor")
        self.right_name_edit.setText("Right Motor")
        self.left_reversed_checkbox.setChecked(False)
        self.right_reversed_checkbox.setChecked(False)

    def _add_row(self, controller_config: ControllerConfig) -> None:
        item = QListWidgetItem(self.list_widget)
        row_widget = _ControllerRow(self, controller_config)
        item.setSizeHint(row_widget.sizeHint())
        self.list_widget.addItem(item)
        self.list_widget.setItemWidget(item, row_widget)

    def remove_controller(self, controller_config: ControllerConfig) -> None:
        """Disconnect (if connected), remove from configuration, and persist."""
        self.registry.remove(controller_config.ip_address)
        if controller_config in self.app_config.controllers:
            self.app_config.controllers.remove(controller_config)
            self.app_config.save(self.config_path)

        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            widget = self.list_widget.itemWidget(item)
            if widget is not None and widget.config is controller_config:
                self.list_widget.takeItem(i)
                break
