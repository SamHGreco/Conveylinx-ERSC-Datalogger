"""Top-level application window.

Hosts a window-level, always-visible **STOP ALL MOTORS** control above the
section tabs (spec section 3: "The STOP button must remain accessible
regardless of the currently selected GUI tab"), plus the Dashboard, Motor
Control, Live Trends, Live Data, Events, Test History, and Controller
Configuration tabs, which are real, working widgets sharing one
:class:`gui.controller_session.ControllerSessionRegistry` and one
:class:`database.session_manager.SessionManager` for the whole
application.
"""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QPushButton, QTabWidget, QVBoxLayout, QWidget

from conveylinx_monitor.database.database_manager import DatabaseManager
from conveylinx_monitor.database.session_manager import SessionManager
from conveylinx_monitor.utilities.configuration import ApplicationConfig

from .controller_session import ControllerSessionRegistry
from .controller_settings import ControllerConfigPanel
from .dashboard import DashboardTab
from .event_log import EventLogTab
from .history_viewer import HistoryViewerTab
from .live_table import LiveDataTable
from .live_trends import LiveTrendsTab
from .motor_control import MotorControlTab


class MainWindow(QMainWindow):
    """Application main window and section navigation."""

    def __init__(self, config: ApplicationConfig | None = None) -> None:
        super().__init__()
        self.setWindowTitle("ConveyLinx Motor Control & Data Acquisition")
        self.resize(1200, 800)

        self.app_config = config or ApplicationConfig.load()
        self.registry = ControllerSessionRegistry(self.app_config, parent=self)
        self.db = DatabaseManager(self.app_config.database_path)
        self.session_manager = SessionManager(self.db, self.registry, parent=self)

        central = QWidget()
        central_layout = QVBoxLayout(central)

        stop_bar = QHBoxLayout()
        self.stop_all_button = QPushButton("STOP ALL MOTORS")
        self.stop_all_button.setStyleSheet(
            "background-color: #b00020; color: white; font-weight: bold; padding: 10px;"
        )
        self.stop_all_button.clicked.connect(self.registry.stop_all_motors)
        stop_bar.addWidget(self.stop_all_button)
        stop_bar.addStretch()
        central_layout.addLayout(stop_bar)

        history_tab = HistoryViewerTab(self.db)
        # Keep the session picker current as soon as a recording finishes,
        # without requiring the engineer to remember to click "Refresh".
        self.session_manager.session_stopped.connect(lambda _session_id: history_tab.refresh_sessions())

        tabs = QTabWidget()
        tabs.addTab(DashboardTab(self.registry, self.session_manager), "Dashboard")
        tabs.addTab(MotorControlTab(self.registry), "Motor Control")
        tabs.addTab(LiveTrendsTab(self.registry), "Live Trends")
        tabs.addTab(LiveDataTable(self.registry), "Live Data")
        tabs.addTab(EventLogTab(self.registry), "Events")
        tabs.addTab(history_tab, "Test History")
        tabs.addTab(ControllerConfigPanel(self.registry), "Controller Configuration")
        central_layout.addWidget(tabs)

        self.setCentralWidget(central)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override naming
        """Ensure every controller connection/thread is cleanly stopped on exit."""
        if self.session_manager.is_recording:
            self.session_manager.stop_session()
        self.registry.shutdown()
        self.db.close()
        super().closeEvent(event)


