"""Session performance statistics (Phase 10).

Pure, read-only aggregation over the Phase 6 database tables
(:mod:`database.models`) for a single recorded session, used by
:mod:`gui.history_viewer`. All computation happens in SQL against
:meth:`database.database_manager.DatabaseManager.query`, which uses its
own short-lived connection so reads never queue behind the background
writer thread's pending writes (safe under WAL mode).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from conveylinx_monitor.control.motor_controller import MotorSide
from conveylinx_monitor.database.database_manager import DatabaseManager

# Historical graphs/tables are downsampled above this many samples so the
# GUI stays responsive for long-duration recordings (spec section 10:
# "support downsampling for long recordings").
DEFAULT_MAX_POINTS = 2000


@dataclass(frozen=True)
class SessionListing:
    """One row of the session picker in the History Viewer."""

    session_id: str
    test_name: str
    start_timestamp: str
    end_timestamp: str | None
    sampling_interval_ms: int


@dataclass(frozen=True)
class MotorSessionStatistics:
    """Aggregate performance statistics for one motor across one session.

    Any field is ``None`` if the session has zero samples for this motor
    (e.g. it was selected for recording but never actually produced a
    reading) — surfaced as "N/A" by the GUI rather than a misleading 0.
    """

    controller_ip: str
    side: MotorSide
    sample_count: int
    running_sample_count: int
    current_min_amps: float | None
    current_max_amps: float | None
    current_avg_amps: float | None
    frequency_min_hz: float | None
    frequency_max_hz: float | None
    frequency_avg_hz: float | None
    temperature_calculated_min_c: float | None
    temperature_calculated_max_c: float | None
    temperature_calculated_avg_c: float | None
    voltage_min_volts: float | None
    voltage_max_volts: float | None
    voltage_avg_volts: float | None
    fault_activation_count: int
    command_outcome_counts: dict[str, int]


def list_sessions(db: DatabaseManager) -> list[SessionListing]:
    """Return every recording session, most recent first."""
    rows = db.query(
        "SELECT session_id, test_name, start_timestamp, end_timestamp, sampling_interval_ms "
        "FROM recording_sessions ORDER BY start_timestamp DESC"
    )
    return [
        SessionListing(
            session_id=row["session_id"],
            test_name=row["test_name"],
            start_timestamp=row["start_timestamp"],
            end_timestamp=row["end_timestamp"],
            sampling_interval_ms=row["sampling_interval_ms"],
        )
        for row in rows
    ]


def list_session_motors(db: DatabaseManager, session_id: str) -> list[tuple[str, MotorSide]]:
    """Return the (controller_ip, side) motors selected for recording in a session."""
    rows = db.query(
        "SELECT controller_ip, side FROM session_motor_selections WHERE session_id = ? ORDER BY controller_ip, side",
        (session_id,),
    )
    return [(row["controller_ip"], MotorSide(row["side"])) for row in rows]


def compute_motor_statistics(
    db: DatabaseManager, session_id: str, controller_ip: str, side: MotorSide
) -> MotorSessionStatistics:
    """Compute aggregate statistics for one motor across one session."""
    rows = db.query(
        "SELECT COUNT(*) AS n, SUM(running) AS running_n, "
        "MIN(current_amps) AS c_min, MAX(current_amps) AS c_max, AVG(current_amps) AS c_avg, "
        "MIN(frequency_hz) AS f_min, MAX(frequency_hz) AS f_max, AVG(frequency_hz) AS f_avg, "
        "MIN(temperature_calculated_c) AS t_min, MAX(temperature_calculated_c) AS t_max, "
        "AVG(temperature_calculated_c) AS t_avg, "
        "MIN(module_voltage_volts) AS v_min, MAX(module_voltage_volts) AS v_max, "
        "AVG(module_voltage_volts) AS v_avg "
        "FROM measurement_samples WHERE session_id = ? AND controller_ip = ? AND side = ?",
        (session_id, controller_ip, side.value),
    )
    row = rows[0]
    sample_count = row["n"] or 0

    fault_rows = db.query(
        "SELECT COUNT(*) AS n FROM fault_events "
        "WHERE session_id = ? AND controller_ip = ? AND side = ? AND active = 1",
        (session_id, controller_ip, side.value),
    )
    fault_activation_count = fault_rows[0]["n"] or 0

    command_rows = db.query(
        "SELECT outcome, COUNT(*) AS n FROM motor_commands "
        "WHERE session_id = ? AND controller_ip = ? AND side = ? GROUP BY outcome",
        (session_id, controller_ip, side.value),
    )
    command_outcome_counts = {command_row["outcome"]: command_row["n"] for command_row in command_rows}

    return MotorSessionStatistics(
        controller_ip=controller_ip,
        side=side,
        sample_count=sample_count,
        running_sample_count=row["running_n"] or 0,
        current_min_amps=row["c_min"],
        current_max_amps=row["c_max"],
        current_avg_amps=row["c_avg"],
        frequency_min_hz=row["f_min"],
        frequency_max_hz=row["f_max"],
        frequency_avg_hz=row["f_avg"],
        temperature_calculated_min_c=row["t_min"],
        temperature_calculated_max_c=row["t_max"],
        temperature_calculated_avg_c=row["t_avg"],
        voltage_min_volts=row["v_min"],
        voltage_max_volts=row["v_max"],
        voltage_avg_volts=row["v_avg"],
        fault_activation_count=fault_activation_count,
        command_outcome_counts=command_outcome_counts,
    )


def fetch_samples(
    db: DatabaseManager,
    session_id: str,
    controller_ip: str,
    side: MotorSide,
    max_points: int = DEFAULT_MAX_POINTS,
) -> list[sqlite3.Row]:
    """Return a session/motor's recorded samples in chronological order.

    Downsampled to at most ``max_points`` rows (by taking every Nth row,
    by primary key) if the session recorded more than that many samples,
    so a long-duration recording never forces the History Viewer to plot
    or render hundreds of thousands of rows at once.
    """
    count_rows = db.query(
        "SELECT COUNT(*) AS n FROM measurement_samples WHERE session_id = ? AND controller_ip = ? AND side = ?",
        (session_id, controller_ip, side.value),
    )
    total = count_rows[0]["n"] or 0
    if total <= max_points:
        return db.query(
            "SELECT * FROM measurement_samples WHERE session_id = ? AND controller_ip = ? AND side = ? "
            "ORDER BY timestamp",
            (session_id, controller_ip, side.value),
        )

    stride = max(1, total // max_points)
    return db.query(
        "SELECT * FROM measurement_samples WHERE session_id = ? AND controller_ip = ? AND side = ? "
        "AND (id % ?) = 0 ORDER BY timestamp",
        (session_id, controller_ip, side.value, stride),
    )

