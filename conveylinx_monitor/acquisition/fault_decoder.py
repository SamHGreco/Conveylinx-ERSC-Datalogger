"""Decodes manufacturer-documented fault/status bitfields over time.

Per-snapshot fault bit decoding (which faults are active right now) is
already implemented in :func:`acquisition.data_processor.decode_motor_status`
(Phase 3), using the verified fault bit definitions in
:mod:`communication.register_map`. This module adds the *stateful* layer
on top of that: tracking fault activation/recovery transitions across
successive :class:`~acquisition.data_processor.ControllerSnapshot`\\ s so
they can be logged as timestamped events (:mod:`gui.event_log`, Phase 9).

Two independent fault sources are tracked, both already decoded per-snapshot
elsewhere and both documented in the manual's register tables:

* Per-motor faults (:attr:`~acquisition.data_processor.MotorMeasurement.faults`,
  e.g. ``over_current``, ``motor_overheated``) — reported with a
  :class:`control.motor_controller.MotorSide`.
* Controller-level ConveyStop reasons
  (:attr:`~acquisition.data_processor.ControllerSnapshot.convey_stop_reasons`,
  e.g. ``stop_from_plc_command``) — reported with ``side=None`` since they
  apply to the whole controller, not one motor.

A transition is only emitted when the active fault/reason *set* changes
between successive calls for a given controller (and side, for motor
faults) — not on every poll — matching the "record status changes rather
than repeatedly saving unchanged statuses" principle already used by
:mod:`database.session_manager` for the Phase 6 database.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from conveylinx_monitor.acquisition.data_processor import ControllerSnapshot
from conveylinx_monitor.control.motor_controller import MotorSide


@dataclass(frozen=True)
class FaultTransition:
    """One fault/ConveyStop-reason activation or recovery event."""

    controller_ip: str
    side: MotorSide | None  # None for controller-level ConveyStop reasons
    fault_name: str
    active: bool
    timestamp: datetime


class FaultDecoder:
    """Tracks fault/ConveyStop-reason activation and recovery transitions across snapshots."""

    def __init__(self) -> None:
        self._last_motor_faults: dict[tuple[str, MotorSide], frozenset[str]] = {}
        self._last_convey_stop_reasons: dict[str, frozenset[str]] = {}

    def process_snapshot(self, controller_ip: str, snapshot: ControllerSnapshot) -> list[FaultTransition]:
        """Return the fault/ConveyStop-reason transitions since the last snapshot for this controller.

        Returns an empty list on the very first snapshot seen for a given
        controller/side (there is nothing to compare against yet — any
        already-active faults are surfaced as the current state by the
        live views, not as a spurious "just activated" event).
        """
        transitions: list[FaultTransition] = []

        for side, measurement in (
            (MotorSide.LEFT, snapshot.left_motor),
            (MotorSide.RIGHT, snapshot.right_motor),
        ):
            key = (controller_ip, side)
            previous = self._last_motor_faults.get(key)
            current = measurement.faults
            if previous is not None and previous != current:
                for fault_name in sorted(current - previous):
                    transitions.append(FaultTransition(controller_ip, side, fault_name, True, snapshot.timestamp))
                for fault_name in sorted(previous - current):
                    transitions.append(FaultTransition(controller_ip, side, fault_name, False, snapshot.timestamp))
            self._last_motor_faults[key] = current

        previous_reasons = self._last_convey_stop_reasons.get(controller_ip)
        current_reasons = snapshot.convey_stop_reasons
        if previous_reasons is not None and previous_reasons != current_reasons:
            for reason in sorted(current_reasons - previous_reasons):
                transitions.append(FaultTransition(controller_ip, None, reason, True, snapshot.timestamp))
            for reason in sorted(previous_reasons - current_reasons):
                transitions.append(FaultTransition(controller_ip, None, reason, False, snapshot.timestamp))
        self._last_convey_stop_reasons[controller_ip] = current_reasons

        return transitions

    def reset(self, controller_ip: str | None = None) -> None:
        """Clear tracked state, e.g. when a controller session is removed.

        With no argument, clears every controller's tracked state.
        """
        if controller_ip is None:
            self._last_motor_faults.clear()
            self._last_convey_stop_reasons.clear()
            return
        for key in [k for k in self._last_motor_faults if k[0] == controller_ip]:
            del self._last_motor_faults[key]
        self._last_convey_stop_reasons.pop(controller_ip, None)


