"""SQLite connection, schema, indexing, and batched writes.

A single background thread owns the SQLite connection (SQLite connections
are not safe to share across threads without care); all other code enqueues
write jobs and returns immediately, so recording never blocks the GUI
thread or the acquisition/control threads. Writes are batched (flushed
every ``batch_size`` items or ``flush_interval_s`` seconds, whichever comes
first) to keep I/O efficient for long-duration recordings. Write-Ahead
Logging is enabled so readers (history viewer, Excel export) are not
blocked by concurrent writes.
"""

from __future__ import annotations

import logging
import queue
import shutil
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from conveylinx_monitor.acquisition.data_processor import MotorMeasurement
from conveylinx_monitor.control.command_manager import CommandRecord
from conveylinx_monitor.control.motor_controller import MotorSide

from .models import SCHEMA_SQL

logger = logging.getLogger("conveylinx_monitor.database.database_manager")

# Below this much free disk space, long recordings risk failing outright;
# log a warning so the engineer can react before that happens.
LOW_DISK_SPACE_WARNING_BYTES = 500 * 1024 * 1024  # 500 MB


def _iso(timestamp: datetime) -> str:
    return timestamp.astimezone(timezone.utc).isoformat()


class DatabaseManager:
    """Owns the SQLite connection and schema for the application."""

    def __init__(
        self,
        database_path: Path | str,
        batch_size: int = 50,
        flush_interval_s: float = 1.0,
    ) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.batch_size = batch_size
        self.flush_interval_s = flush_interval_s

        self._queue: queue.Queue[tuple[str, tuple] | None] = queue.Queue()
        self._ready = threading.Event()
        self._stop_requested = threading.Event()
        self._thread = threading.Thread(target=self._run, name="DatabaseManager", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=10):
            raise RuntimeError("DatabaseManager background thread failed to start")

    # ------------------------------------------------------------------
    # Background writer thread
    # ------------------------------------------------------------------
    def _run(self) -> None:
        conn = sqlite3.connect(str(self.database_path), check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA_SQL)
        conn.commit()
        self._conn = conn
        self._ready.set()

        batch: list[tuple[str, tuple]] = []
        last_flush = time.monotonic()
        stop = False
        try:
            while not stop:
                try:
                    item = self._queue.get(timeout=0.2)
                except queue.Empty:
                    pass
                else:
                    if item is None:
                        stop = True
                        self._queue.task_done()
                    else:
                        batch.append(item)

                now = time.monotonic()
                if batch and (len(batch) >= self.batch_size or now - last_flush >= self.flush_interval_s or stop):
                    self._write_batch(conn, batch)
                    # Only mark tasks done once they are actually committed,
                    # so flush()'s queue.join() reflects real persistence,
                    # not just dequeuing.
                    for _ in batch:
                        self._queue.task_done()
                    batch = []
                    last_flush = now
        finally:
            if batch:
                self._write_batch(conn, batch)
                for _ in batch:
                    self._queue.task_done()
            conn.close()

    @staticmethod
    def _write_batch(conn: sqlite3.Connection, batch: list[tuple[str, tuple]]) -> None:
        try:
            cur = conn.cursor()
            for sql, params in batch:
                cur.execute(sql, params)
            conn.commit()
        except sqlite3.Error:
            logger.exception("Failed to write a batch of %d database record(s)", len(batch))

    def _enqueue(self, sql: str, params: tuple) -> None:
        self._queue.put((sql, params))

    def flush(self, timeout: float | None = None) -> None:
        """Block until every currently queued write has been committed."""
        self._queue.join()

    def close(self) -> None:
        """Flush remaining writes and stop the background thread."""
        self._queue.put(None)
        self._thread.join(timeout=10)

    # ------------------------------------------------------------------
    # Disk space monitoring (spec section 9: "implement disk-space
    # monitoring and graceful error handling" for long-term recordings)
    # ------------------------------------------------------------------
    def free_disk_bytes(self) -> int:
        return shutil.disk_usage(self.database_path.parent).free

    def is_disk_space_low(self) -> bool:
        low = self.free_disk_bytes() < LOW_DISK_SPACE_WARNING_BYTES
        if low:
            logger.warning(
                "Low disk space near %s: %.1f MB free (warning threshold %.0f MB)",
                self.database_path.parent,
                self.free_disk_bytes() / (1024 * 1024),
                LOW_DISK_SPACE_WARNING_BYTES / (1024 * 1024),
            )
        return low

    # ------------------------------------------------------------------
    # Controllers / motors (upserted so later queries can show names even
    # if a ControllerConfig entry is later renamed/removed)
    # ------------------------------------------------------------------
    def upsert_controller(self, ip_address: str, name: str) -> None:
        self._enqueue(
            "INSERT INTO controllers (ip_address, name) VALUES (?, ?) "
            "ON CONFLICT(ip_address) DO UPDATE SET name=excluded.name",
            (ip_address, name),
        )

    def upsert_motor(self, controller_ip: str, side: MotorSide, name: str) -> None:
        self._enqueue(
            "INSERT INTO motors (controller_ip, side, name) VALUES (?, ?, ?) "
            "ON CONFLICT(controller_ip, side) DO UPDATE SET name=excluded.name",
            (controller_ip, side.value, name),
        )

    # ------------------------------------------------------------------
    # Recording sessions
    # ------------------------------------------------------------------
    def start_session(
        self,
        test_name: str,
        sampling_interval_ms: int,
        selected_motors: list[tuple[str, MotorSide]],
        start_timestamp: datetime | None = None,
    ) -> str:
        session_id = str(uuid.uuid4())
        start_timestamp = start_timestamp or datetime.now(timezone.utc)
        self._enqueue(
            "INSERT INTO recording_sessions "
            "(session_id, test_name, start_timestamp, end_timestamp, sampling_interval_ms) "
            "VALUES (?, ?, ?, NULL, ?)",
            (session_id, test_name, _iso(start_timestamp), sampling_interval_ms),
        )
        for controller_ip, side in selected_motors:
            self._enqueue(
                "INSERT INTO session_motor_selections (session_id, controller_ip, side) VALUES (?, ?, ?)",
                (session_id, controller_ip, side.value),
            )
        return session_id

    def end_session(self, session_id: str, end_timestamp: datetime | None = None) -> None:
        end_timestamp = end_timestamp or datetime.now(timezone.utc)
        self._enqueue(
            "UPDATE recording_sessions SET end_timestamp = ? WHERE session_id = ?",
            (_iso(end_timestamp), session_id),
        )

    # ------------------------------------------------------------------
    # Recorded data
    # ------------------------------------------------------------------
    def record_sample(
        self,
        session_id: str,
        controller_ip: str,
        side: MotorSide,
        measurement: MotorMeasurement,
        commanded_speed_reference: int,
        module_voltage_volts: float,
        timestamp: datetime,
    ) -> None:
        self._enqueue(
            "INSERT INTO measurement_samples "
            "(session_id, controller_ip, side, timestamp, current_amps, frequency_hz, "
            "commanded_speed_reference, temperature_calculated_c, temperature_sensor_c, "
            "module_voltage_volts, running, rotation_status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session_id,
                controller_ip,
                side.value,
                _iso(timestamp),
                measurement.current_amps,
                measurement.frequency_hz,
                commanded_speed_reference,
                measurement.temperature_calculated_c,
                measurement.temperature_sensor_c,
                module_voltage_volts,
                int(measurement.running),
                measurement.rotation_status,
            ),
        )

    def record_command(self, session_id: str | None, controller_ip: str, record: CommandRecord) -> None:
        self._enqueue(
            "INSERT INTO motor_commands "
            "(session_id, controller_ip, side, timestamp, command_type, requested_value, "
            "previous_value, outcome, details) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session_id,
                controller_ip,
                record.side.value,
                _iso(record.timestamp),
                record.command_type.value,
                str(record.requested_value),
                str(record.previous_value),
                record.outcome.value,
                record.details,
            ),
        )

    def record_status_event(
        self, session_id: str, controller_ip: str, side: MotorSide, rotation_status: str, timestamp: datetime
    ) -> None:
        self._enqueue(
            "INSERT INTO motor_status_events (session_id, controller_ip, side, timestamp, rotation_status) "
            "VALUES (?, ?, ?, ?, ?)",
            (session_id, controller_ip, side.value, _iso(timestamp), rotation_status),
        )

    def record_fault_event(
        self,
        session_id: str,
        controller_ip: str,
        side: MotorSide,
        fault_name: str,
        active: bool,
        timestamp: datetime,
    ) -> None:
        self._enqueue(
            "INSERT INTO fault_events (session_id, controller_ip, side, timestamp, fault_name, active) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, controller_ip, side.value, _iso(timestamp), fault_name, int(active)),
        )

    def record_communication_event(
        self, session_id: str, controller_ip: str, connected: bool, timestamp: datetime
    ) -> None:
        self._enqueue(
            "INSERT INTO communication_events (session_id, controller_ip, timestamp, connected) "
            "VALUES (?, ?, ?, ?)",
            (session_id, controller_ip, _iso(timestamp), int(connected)),
        )

    # ------------------------------------------------------------------
    # Read-only queries (Phase 10: history viewer / statistics)
    # ------------------------------------------------------------------
    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        """Run a read-only query against a short-lived connection.

        A separate connection (not the writer thread's) is used so reads
        never queue behind pending writes; WAL mode allows this safely.
        """
        conn = sqlite3.connect(str(self.database_path))
        conn.row_factory = sqlite3.Row
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()
