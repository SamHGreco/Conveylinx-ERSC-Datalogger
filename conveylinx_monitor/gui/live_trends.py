"""Real-time graphs for motor and controller measurements, via PyQtGraph.

Lets the engineer select a connected controller/motor, choose a display
time window (30s/1min/5min/30min), and pause updates without interrupting
acquisition (the underlying session keeps recording/polling regardless of
whether this tab is paused). Fault activations and accepted commands for
the selected motor are marked on the current-draw graph as vertical lines.

**Controller temperature is not graphed**: the manufacturer's verified
register map (:mod:`communication.register_map`) has no distinct
controller-temperature measurement register, only a boolean
``board_overheat`` fault bit (already surfaced via the fault list) — see
:mod:`acquisition.data_processor`. Graphing a fabricated value would
violate the project's "do not invent data" requirement.
"""

from __future__ import annotations

import time
from collections import deque

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from conveylinx_monitor.acquisition.data_processor import ControllerSnapshot
from conveylinx_monitor.control.command_manager import CommandOutcome, CommandRecord
from conveylinx_monitor.control.motor_controller import MotorSide
from conveylinx_monitor.gui.controller_session import ControllerSession, ControllerSessionRegistry

_TIME_WINDOWS_SECONDS = {
    "30 seconds": 30,
    "1 minute": 60,
    "5 minutes": 300,
    "30 minutes": 1800,
}
_DEFAULT_WINDOW = "1 minute"
_MAX_POINTS = 20000  # generous cap so old points fall off even at fast polling intervals


class LiveTrendsTab(QWidget):
    """Real-time current/frequency/speed/voltage/temperature graphs."""

    def __init__(self, registry: ControllerSessionRegistry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.registry = registry
        self._selected_key: tuple[str, MotorSide] | None = None
        self._paused = False
        self._series: dict[tuple[str, MotorSide], dict[str, deque]] = {}
        self._fault_lines: dict[tuple[str, MotorSide], list[pg.InfiniteLine]] = {}
        self._command_lines: dict[tuple[str, MotorSide], list[pg.InfiniteLine]] = {}
        self._last_faults: dict[tuple[str, MotorSide], frozenset[str]] = {}

        layout = QVBoxLayout(self)

        controls = QHBoxLayout()
        controls.addWidget(QLabel("Controller / Motor:"))
        self.motor_combo = QComboBox()
        self.motor_combo.currentIndexChanged.connect(self._on_motor_selected)
        controls.addWidget(self.motor_combo)
        controls.addWidget(QLabel("Window:"))
        self.window_combo = QComboBox()
        self.window_combo.addItems(list(_TIME_WINDOWS_SECONDS.keys()))
        self.window_combo.setCurrentText(_DEFAULT_WINDOW)
        self.window_combo.currentIndexChanged.connect(lambda _i: self._redraw())
        controls.addWidget(self.window_combo)
        self.pause_button = QPushButton("Pause")
        self.pause_button.setCheckable(True)
        self.pause_button.toggled.connect(self._on_pause_toggled)
        controls.addWidget(self.pause_button)
        controls.addStretch()
        layout.addLayout(controls)

        self.current_plot = pg.PlotWidget(title="Motor Current (A) — faults (red) / commands (green) marked")
        self.frequency_plot = pg.PlotWidget(title="Motor Frequency (Hz)")
        self.speed_plot = pg.PlotWidget(title="Commanded Speed Reference (0-1000, %PWM x10)")
        self.voltage_plot = pg.PlotWidget(title="Controller Supply Voltage (V)")
        self.temperature_plot = pg.PlotWidget(title="Motor Temperature (°C): calculated (red) / sensor (yellow)")
        for plot in (
            self.current_plot,
            self.frequency_plot,
            self.speed_plot,
            self.voltage_plot,
            self.temperature_plot,
        ):
            plot.showGrid(x=True, y=True, alpha=0.3)
            plot.setLabel("bottom", "seconds ago")
            layout.addWidget(plot)

        self.current_curve = self.current_plot.plot(pen="b")
        self.frequency_curve = self.frequency_plot.plot(pen="g")
        self.speed_curve = self.speed_plot.plot(pen="m")
        self.voltage_curve = self.voltage_plot.plot(pen="c")
        self.temp_calculated_curve = self.temperature_plot.plot(pen="r")
        self.temp_sensor_curve = self.temperature_plot.plot(pen="y")

        self.registry.session_added.connect(self._on_session_added)
        self.registry.session_removed.connect(self._on_session_removed)
        for session in list(registry.sessions.values()):
            self._on_session_added(session)

    # ------------------------------------------------------------------
    # Session add/remove
    # ------------------------------------------------------------------
    def _on_session_added(self, session: ControllerSession) -> None:
        ip_address = session.config.ip_address
        for side, motor_name in (
            (MotorSide.LEFT, session.config.left_motor_name),
            (MotorSide.RIGHT, session.config.right_motor_name),
        ):
            key = (ip_address, side)
            self._series[key] = {
                "t": deque(maxlen=_MAX_POINTS),
                "current": deque(maxlen=_MAX_POINTS),
                "frequency": deque(maxlen=_MAX_POINTS),
                "speed": deque(maxlen=_MAX_POINTS),
                "voltage": deque(maxlen=_MAX_POINTS),
                "temp_calc": deque(maxlen=_MAX_POINTS),
                "temp_sensor": deque(maxlen=_MAX_POINTS),
            }
            self._fault_lines[key] = []
            self._command_lines[key] = []
            display_name = session.config.name or ip_address
            self.motor_combo.addItem(f"{display_name} — {motor_name}", key)

        session.snapshot_ready.connect(lambda snapshot, ip=ip_address: self._on_snapshot(ip, snapshot))
        session.command_recorded.connect(lambda record, ip=ip_address: self._on_command(ip, record))
        if self._selected_key is None and self.motor_combo.count() > 0:
            self.motor_combo.setCurrentIndex(0)

    def _on_session_removed(self, ip_address: str) -> None:
        for index in reversed(range(self.motor_combo.count())):
            key = self.motor_combo.itemData(index)
            if key is not None and key[0] == ip_address:
                self.motor_combo.removeItem(index)
                self._series.pop(key, None)
                self._fault_lines.pop(key, None)
                self._command_lines.pop(key, None)
                self._last_faults.pop(key, None)
                if key == self._selected_key:
                    self._selected_key = None

    # ------------------------------------------------------------------
    # Controls
    # ------------------------------------------------------------------
    def _on_motor_selected(self, index: int) -> None:
        self._clear_markers()
        self._selected_key = self.motor_combo.itemData(index) if index >= 0 else None
        self._restore_markers()
        self._redraw()

    def _on_pause_toggled(self, checked: bool) -> None:
        self._paused = checked
        self.pause_button.setText("Resume" if checked else "Pause")
        if not checked:
            self._redraw()

    # ------------------------------------------------------------------
    # Data ingestion
    # ------------------------------------------------------------------
    def _on_snapshot(self, ip_address: str, snapshot: ControllerSnapshot) -> None:
        now = time.monotonic()
        for side, measurement in (
            (MotorSide.LEFT, snapshot.left_motor),
            (MotorSide.RIGHT, snapshot.right_motor),
        ):
            key = (ip_address, side)
            series = self._series.get(key)
            if series is None:
                continue

            commanded_speed = 0
            session = self.registry.sessions.get(ip_address)
            if session is not None and session.command_manager is not None:
                commanded_speed = session.command_manager._motors[side].commanded.speed_reference  # noqa: SLF001

            series["t"].append(now)
            series["current"].append(measurement.current_amps)
            series["frequency"].append(measurement.frequency_hz)
            series["speed"].append(commanded_speed)
            series["voltage"].append(snapshot.module_voltage_volts)
            series["temp_calc"].append(measurement.temperature_calculated_c)
            series["temp_sensor"].append(measurement.temperature_sensor_c)

            previous_faults = self._last_faults.get(key, frozenset())
            if measurement.faults - previous_faults and key == self._selected_key:
                self._add_marker(self._fault_lines[key], self.current_plot, now, pg.mkPen("r", style=Qt.PenStyle.DashLine))
            self._last_faults[key] = measurement.faults

        if not self._paused:
            self._redraw()

    def _on_command(self, ip_address: str, record: CommandRecord) -> None:
        key = (ip_address, record.side)
        if record.outcome is not CommandOutcome.ACCEPTED or key != self._selected_key:
            return
        self._add_marker(
            self._command_lines[key], self.current_plot, time.monotonic(), pg.mkPen("g", style=Qt.PenStyle.DashLine)
        )

    def _add_marker(self, store: list[pg.InfiniteLine], plot: pg.PlotWidget, when: float, pen) -> None:
        line = pg.InfiniteLine(pos=when, angle=90, pen=pen)
        store.append(line)
        if self._paused:
            return
        plot.addItem(line)

    def _clear_markers(self) -> None:
        if self._selected_key is None:
            return
        for line in self._fault_lines.get(self._selected_key, []) + self._command_lines.get(self._selected_key, []):
            self.current_plot.removeItem(line)

    def _restore_markers(self) -> None:
        if self._selected_key is None:
            return
        for line in self._fault_lines.get(self._selected_key, []) + self._command_lines.get(self._selected_key, []):
            self.current_plot.addItem(line)

    # ------------------------------------------------------------------
    # Redraw
    # ------------------------------------------------------------------
    def _redraw(self) -> None:
        if self._selected_key is None or self._paused:
            return
        series = self._series.get(self._selected_key)
        if series is None or not series["t"]:
            return

        window_s = _TIME_WINDOWS_SECONDS[self.window_combo.currentText()]
        now = time.monotonic()
        cutoff = now - window_s
        timestamps = list(series["t"])
        start_index = 0
        for index, value in enumerate(timestamps):
            if value >= cutoff:
                start_index = index
                break
        xs = [value - now for value in timestamps[start_index:]]

        self.current_curve.setData(xs, list(series["current"])[start_index:])
        self.frequency_curve.setData(xs, list(series["frequency"])[start_index:])
        self.speed_curve.setData(xs, list(series["speed"])[start_index:])
        self.voltage_curve.setData(xs, list(series["voltage"])[start_index:])
        self.temp_calculated_curve.setData(xs, list(series["temp_calc"])[start_index:])
        self.temp_sensor_curve.setData(xs, list(series["temp_sensor"])[start_index:])
