"""Tests for acquisition.fault_decoder.FaultDecoder (Phase 9)."""

from __future__ import annotations

from datetime import datetime, timezone

from conveylinx_monitor.acquisition.data_processor import ControllerSnapshot, MotorMeasurement
from conveylinx_monitor.acquisition.fault_decoder import FaultDecoder
from conveylinx_monitor.control.motor_controller import MotorSide


def _measurement(faults: frozenset[str] = frozenset()) -> MotorMeasurement:
    return MotorMeasurement(
        current_amps=1.9,
        frequency_hz=300,
        temperature_calculated_c=42,
        temperature_sensor_c=39,
        running=True,
        rotation_status="running_cw",
        digital_mode=False,
        faults=faults,
        raw_status_word=0,
    )


def _snapshot(
    left_faults: frozenset[str] = frozenset(),
    right_faults: frozenset[str] = frozenset(),
    convey_stop_reasons: frozenset[str] = frozenset(),
) -> ControllerSnapshot:
    return ControllerSnapshot(
        timestamp=datetime.now(timezone.utc),
        module_voltage_volts=24.0,
        convey_stop_active=bool(convey_stop_reasons),
        convey_stop_reasons=convey_stop_reasons,
        left_motor=_measurement(left_faults),
        right_motor=_measurement(right_faults),
        raw_registers=(),
    )


def test_first_snapshot_with_active_faults_produces_no_transition() -> None:
    # No prior state to compare against yet; the already-active fault is
    # the current state, surfaced by live views, not a "just activated" event.
    decoder = FaultDecoder()
    transitions = decoder.process_snapshot("192.168.202.20", _snapshot(left_faults=frozenset({"over_current"})))
    assert transitions == []


def test_new_fault_produces_activation_transition() -> None:
    decoder = FaultDecoder()
    decoder.process_snapshot("192.168.202.20", _snapshot())
    transitions = decoder.process_snapshot("192.168.202.20", _snapshot(left_faults=frozenset({"over_current"})))

    assert len(transitions) == 1
    transition = transitions[0]
    assert transition.side is MotorSide.LEFT
    assert transition.fault_name == "over_current"
    assert transition.active is True


def test_cleared_fault_produces_recovery_transition() -> None:
    decoder = FaultDecoder()
    decoder.process_snapshot("192.168.202.20", _snapshot(left_faults=frozenset({"over_current"})))
    decoder.process_snapshot("192.168.202.20", _snapshot(left_faults=frozenset({"over_current"})))
    transitions = decoder.process_snapshot("192.168.202.20", _snapshot())

    assert len(transitions) == 1
    assert transitions[0].active is False
    assert transitions[0].fault_name == "over_current"


def test_unchanged_faults_produce_no_transition() -> None:
    decoder = FaultDecoder()
    decoder.process_snapshot("192.168.202.20", _snapshot(left_faults=frozenset({"over_current"})))
    transitions = decoder.process_snapshot("192.168.202.20", _snapshot(left_faults=frozenset({"over_current"})))
    assert transitions == []


def test_both_motors_tracked_independently() -> None:
    decoder = FaultDecoder()
    decoder.process_snapshot("192.168.202.20", _snapshot())
    transitions = decoder.process_snapshot(
        "192.168.202.20", _snapshot(left_faults=frozenset({"over_current"}), right_faults=frozenset({"stalled"}))
    )

    sides = {t.side for t in transitions}
    names = {t.fault_name for t in transitions}
    assert sides == {MotorSide.LEFT, MotorSide.RIGHT}
    assert names == {"over_current", "stalled"}


def test_convey_stop_reason_transition_has_no_side() -> None:
    decoder = FaultDecoder()
    decoder.process_snapshot("192.168.202.20", _snapshot())
    transitions = decoder.process_snapshot(
        "192.168.202.20", _snapshot(convey_stop_reasons=frozenset({"stop_from_plc_command"}))
    )

    assert len(transitions) == 1
    assert transitions[0].side is None
    assert transitions[0].fault_name == "stop_from_plc_command"
    assert transitions[0].active is True


def test_different_controllers_tracked_independently() -> None:
    decoder = FaultDecoder()
    decoder.process_snapshot("192.168.202.20", _snapshot())
    # A different controller's first snapshot with an active fault must
    # not be treated as a transition, even though controller .20 has
    # already been seen.
    transitions = decoder.process_snapshot("192.168.202.21", _snapshot(left_faults=frozenset({"over_current"})))
    assert transitions == []


def test_reset_clears_state_for_one_controller_only() -> None:
    decoder = FaultDecoder()
    decoder.process_snapshot("192.168.202.20", _snapshot(left_faults=frozenset({"over_current"})))
    decoder.process_snapshot("192.168.202.21", _snapshot(left_faults=frozenset({"stalled"})))

    decoder.reset("192.168.202.20")

    # .20 forgotten: re-seeing the same fault now produces no transition
    # (treated as a fresh first observation).
    transitions_20 = decoder.process_snapshot("192.168.202.20", _snapshot(left_faults=frozenset({"over_current"})))
    assert transitions_20 == []

    # .21 state preserved: the same unchanged fault produces no transition.
    transitions_21 = decoder.process_snapshot("192.168.202.21", _snapshot(left_faults=frozenset({"stalled"})))
    assert transitions_21 == []

    # But a genuinely new fault on .21 still produces a transition.
    transitions_21_new = decoder.process_snapshot(
        "192.168.202.21", _snapshot(left_faults=frozenset({"stalled", "over_current"}))
    )
    assert len(transitions_21_new) == 1
    assert transitions_21_new[0].fault_name == "over_current"


def test_reset_all_clears_every_controller() -> None:
    decoder = FaultDecoder()
    decoder.process_snapshot("192.168.202.20", _snapshot(left_faults=frozenset({"over_current"})))
    decoder.reset()
    transitions = decoder.process_snapshot("192.168.202.20", _snapshot(left_faults=frozenset({"over_current"})))
    assert transitions == []
