"""Tests for gui.controller_settings.ControllerConfigPanel.

Uses the simulated controller so no real hardware is involved.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from pytestqt.qtbot import QtBot

from conveylinx_monitor.communication.simulated_controller import SimulatedController
from conveylinx_monitor.gui.controller_session import ControllerSessionRegistry
from conveylinx_monitor.gui.controller_settings import ControllerConfigPanel
from conveylinx_monitor.utilities.configuration import ApplicationConfig

SIGNAL_TIMEOUT_MS = 5000


@pytest.fixture
def simulated_controller() -> Iterator[SimulatedController]:
    controller = SimulatedController()
    controller.start()
    try:
        yield controller
    finally:
        controller.stop()


@pytest.fixture
def app_config() -> ApplicationConfig:
    return ApplicationConfig(hardware_commands_enabled=True, polling_interval_ms=100)


@pytest.fixture
def registry(app_config: ApplicationConfig) -> Iterator[ControllerSessionRegistry]:
    reg = ControllerSessionRegistry(app_config)
    try:
        yield reg
    finally:
        reg.shutdown()


@pytest.fixture
def panel(qtbot: QtBot, registry: ControllerSessionRegistry, tmp_path) -> ControllerConfigPanel:
    widget = ControllerConfigPanel(registry, config_path=tmp_path / "config.json")
    qtbot.addWidget(widget)
    return widget


def test_add_controller_appends_to_app_config_and_persists(panel: ControllerConfigPanel, tmp_path) -> None:
    panel.ip_edit.setText("192.168.1.50")
    panel.name_edit.setText("Zone 1")
    panel.add_button.click()

    assert len(panel.app_config.controllers) == 1
    assert panel.app_config.controllers[0].ip_address == "192.168.1.50"
    assert panel.list_widget.count() == 1

    reloaded = ApplicationConfig.load(tmp_path / "config.json")
    assert len(reloaded.controllers) == 1
    assert reloaded.controllers[0].ip_address == "192.168.1.50"


def test_add_controller_defaults_operating_mode_to_unknown(panel: ControllerConfigPanel) -> None:
    panel.ip_edit.setText("192.168.1.51")
    panel.add_button.click()

    assert panel.app_config.controllers[0].operating_mode == "Unknown"


def test_add_controller_with_blank_ip_is_ignored(panel: ControllerConfigPanel) -> None:
    panel.ip_edit.setText("   ")
    panel.add_button.click()
    assert len(panel.app_config.controllers) == 0


def test_polling_interval_change_persists(panel: ControllerConfigPanel, tmp_path) -> None:
    panel.polling_spinbox.setValue(750)
    reloaded = ApplicationConfig.load(tmp_path / "config.json")
    assert reloaded.polling_interval_ms == 750


def test_connect_button_connects_the_configured_controller(
    qtbot: QtBot, panel: ControllerConfigPanel, registry: ControllerSessionRegistry, simulated_controller: SimulatedController
) -> None:
    panel.ip_edit.setText(simulated_controller.host)
    panel.port_spinbox.setValue(simulated_controller.port)
    panel.operating_mode_combo.setCurrentText("PLC I/O")
    panel.add_button.click()

    row = panel.list_widget.itemWidget(panel.list_widget.item(0))
    with qtbot.waitSignal(registry.session_added, timeout=SIGNAL_TIMEOUT_MS):
        row.connect_button.click()

    session = registry.sessions[simulated_controller.host]
    with qtbot.waitSignal(session.connected_changed, timeout=SIGNAL_TIMEOUT_MS):
        pass
    assert session.connected is True
    assert row.status_label.text() == "Connected"


def test_remove_controller_disconnects_and_removes_from_list(
    panel: ControllerConfigPanel, registry: ControllerSessionRegistry
) -> None:
    panel.ip_edit.setText("192.168.1.60")
    panel.add_button.click()
    assert panel.list_widget.count() == 1

    controller_config = panel.app_config.controllers[0]
    panel.remove_controller(controller_config)

    assert panel.list_widget.count() == 0
    assert controller_config not in panel.app_config.controllers


def test_enabling_hardware_commands_requires_confirmation(qtbot: QtBot, tmp_path) -> None:
    app_config = ApplicationConfig(hardware_commands_enabled=False, polling_interval_ms=100)
    registry = ControllerSessionRegistry(app_config)
    panel = ControllerConfigPanel(registry, config_path=tmp_path / "config.json")
    qtbot.addWidget(panel)
    panel._confirm_enable_hardware_commands = lambda: True  # noqa: SLF001 - test override

    try:
        panel.hardware_enabled_checkbox.setChecked(True)

        assert panel.hardware_enabled_checkbox.isChecked() is True
        assert app_config.hardware_commands_enabled is True
        reloaded = ApplicationConfig.load(tmp_path / "config.json")
        assert reloaded.hardware_commands_enabled is True
    finally:
        registry.shutdown()


def test_declining_confirmation_reverts_the_checkbox(qtbot: QtBot, tmp_path) -> None:
    app_config = ApplicationConfig(hardware_commands_enabled=False, polling_interval_ms=100)
    registry = ControllerSessionRegistry(app_config)
    panel = ControllerConfigPanel(registry, config_path=tmp_path / "config.json")
    qtbot.addWidget(panel)
    panel._confirm_enable_hardware_commands = lambda: False  # noqa: SLF001 - test override

    try:
        panel.hardware_enabled_checkbox.setChecked(True)

        assert panel.hardware_enabled_checkbox.isChecked() is False
        assert app_config.hardware_commands_enabled is False
    finally:
        registry.shutdown()


def test_disabling_hardware_commands_needs_no_confirmation(qtbot: QtBot, tmp_path) -> None:
    app_config = ApplicationConfig(hardware_commands_enabled=True, polling_interval_ms=100)
    registry = ControllerSessionRegistry(app_config)
    panel = ControllerConfigPanel(registry, config_path=tmp_path / "config.json")
    qtbot.addWidget(panel)

    def _should_not_be_called():
        raise AssertionError("confirmation must not be requested when disabling")

    panel._confirm_enable_hardware_commands = _should_not_be_called  # noqa: SLF001 - test override

    try:
        panel.hardware_enabled_checkbox.setChecked(False)
        assert app_config.hardware_commands_enabled is False
    finally:
        registry.shutdown()
    assert "192.168.1.60" not in registry.sessions
