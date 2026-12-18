"""Application entry point.

Phase 1: wires up logging and configuration, and launches the PySide6
window shell so the dependency stack can be verified end to end. Real
communication, acquisition, control, and database wiring are added in later
phases.
"""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from conveylinx_monitor.gui.main_window import MainWindow
from conveylinx_monitor.utilities.configuration import ApplicationConfig
from conveylinx_monitor.utilities.logging_config import configure_logging


def main() -> int:
    logger = configure_logging()
    logger.info("Starting ConveyLinx Motor Control & Data Acquisition application")

    config = ApplicationConfig.load()
    logger.info(
        "Loaded configuration: polling_interval_ms=%s simulation_mode=%s "
        "hardware_commands_enabled=%s controllers=%d",
        config.polling_interval_ms,
        config.simulation_mode,
        config.hardware_commands_enabled,
        len(config.controllers),
    )

    app = QApplication(sys.argv)
    window = MainWindow(config=config)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
