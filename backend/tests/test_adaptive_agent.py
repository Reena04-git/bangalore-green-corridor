"""Focused tests for adaptive phase timing and clearance safety."""

from dataclasses import replace

import pytest

from backend.app.agent import JunctionAgent
from backend.app.interfaces import (
    SignalMovement,
    SignalPhase,
    TLSSignalObservation,
)


PHASES = (
    SignalPhase(0, "Gr", 20.0),
    SignalPhase(1, "yr", 4.0),
    SignalPhase(2, "rr", 2.0),
    SignalPhase(3, "rG", 20.0),
    SignalPhase(4, "ry", 4.0),
    SignalPhase(5, "rr", 2.0),
)
MOVEMENTS = (
    SignalMovement(0, "in0", "out0"),
    SignalMovement(1, "in1", "out1"),
)


class RecordingSensor:
    """Provide deterministic signal and queue snapshots to an agent."""

    def __init__(self) -> None:
        self.observation = self.observation_for_phase(0, 20.0)

    def observation_for_phase(
        self,
        phase_index: int,
        remaining_s: float,
    ) -> TLSSignalObservation:
        return TLSSignalObservation(
            phase_index=phase_index,
            phase_remaining_s=remaining_s,
            phases=PHASES,
            movements=MOVEMENTS,
            lane_halting_counts={
                "in0": 2,
                "out0": 1,
                "in1": 2,
                "out1": 1,
            },
            lane_capacities={
                "in0": 10.0,
                "out0": 5.0,
                "in1": 5.0,
                "out1": 10.0,
            },
            program_id="0",
        )

    def tls_signal_observation(self, tls_id: str) -> TLSSignalObservation:
        return self.observation


class RecordingController:
    """Record phase and duration changes without running SUMO."""

    def __init__(self) -> None:
        self.phases = {"tls": 0}
        self.phase_changes: list[tuple[str, int]] = []
        self.duration_changes: list[tuple[str, int, float]] = []
        self.signal_states: dict[str, str] = {}
        self.programs: dict[str, str] = {}

    def set_phase(self, tls_id: str, phase_index: int) -> None:
        self.phase_changes.append((tls_id, phase_index))
        self.phases[tls_id] = phase_index

    def get_phase(self, tls_id: str) -> int:
        return self.phases[tls_id]

    def remaining_phase_duration(self, tls_id: str) -> float:
        return 0.0

    def set_phase_duration(self, tls_id: str, duration_s: float) -> None:
        self.duration_changes.append(
            (tls_id, self.phases[tls_id], duration_s)
        )

    def set_signal_state(self, tls_id: str, state: str) -> None:
        self.signal_states[tls_id] = state

    def set_program(self, tls_id: str, program_id: str) -> None:
        self.programs[tls_id] = program_id


def make_agent() -> tuple[JunctionAgent, RecordingSensor, RecordingController]:
    sensor = RecordingSensor()
    controller = RecordingController()
    agent = JunctionAgent("A01", ("tls",), 0.0, 0.0, sensor, controller)
    return agent, sensor, controller


def test_selects_highest_queue_pressure_only_after_minimum_green():
    agent, _sensor, controller = make_agent()

    agent.update_adaptive(0.0)
    agent.update_adaptive(5.0)
    assert controller.phase_changes == []

    events = agent.update_adaptive(10.0)

    assert controller.phase_changes == [("tls", 1)]
    assert events[0]["target_phase"] == 3
    assert events[0]["pressure_by_phase"] == pytest.approx({0: 0.0, 3: 0.3})


def test_incoming_lane_pressure_normalization_uses_lane_capacity():
    agent, _sensor, controller = make_agent()

    agent.update_adaptive(0.0, pressure_normalization="incoming_lane_capacity")
    agent.update_adaptive(5.0, pressure_normalization="incoming_lane_capacity")
    events = agent.update_adaptive(
        10.0,
        pressure_normalization="incoming_lane_capacity",
    )

    assert controller.phase_changes == [("tls", 1)]
    assert events[0]["pressure_by_phase"] == pytest.approx({0: 0.1, 3: 0.2})


def test_forces_switch_at_maximum_green_even_when_current_phase_wins():
    agent, sensor, controller = make_agent()
    sensor.observation = replace(
        sensor.observation,
        lane_halting_counts={"in0": 20, "out0": 0, "in1": 0, "out1": 0},
    )

    agent.update_adaptive(0.0, min_green_s=5.0, max_green_s=10.0)
    agent.update_adaptive(5.0, min_green_s=5.0, max_green_s=10.0)
    events = agent.update_adaptive(
        10.0,
        min_green_s=5.0,
        max_green_s=10.0,
    )

    assert controller.phase_changes == [("tls", 1)]
    assert events[0]["forced"] is True
    assert events[0]["target_phase"] == 0


def test_clearance_phases_are_not_shortened_or_skipped():
    agent, sensor, controller = make_agent()
    agent.update_adaptive(0.0)
    agent.update_adaptive(10.0)
    initial_duration_calls = list(controller.duration_changes)

    sensor.observation = sensor.observation_for_phase(1, 4.0)
    agent.update_adaptive(11.0)
    sensor.observation = sensor.observation_for_phase(2, 2.0)
    controller.phases["tls"] = 2
    agent.update_adaptive(15.0)
    sensor.observation = sensor.observation_for_phase(3, 20.0)
    controller.phases["tls"] = 3
    agent.update_adaptive(17.0)

    assert controller.phase_changes == [("tls", 1)]
    assert controller.duration_changes[: len(initial_duration_calls)] == (
        initial_duration_calls
    )
    assert all(
        phase_index in {1, 4, 5}
        for _tls_id, phase_index in controller.phase_changes
    )
    assert controller.duration_changes[-1][1] == 3


def test_agent_never_commands_a_conflicting_green_combination():
    agent, _sensor, controller = make_agent()

    agent.update_adaptive(0.0)
    agent.update_adaptive(10.0)

    assert controller.phase_changes == [("tls", 1)]
    assert all(
        not any(signal in "Gg" for signal in PHASES[phase_index].state)
        for _tls_id, phase_index in controller.phase_changes
    )


def test_agent_applies_the_same_policy_independently_to_multiple_tls_ids():
    controller = RecordingController()
    controller.phases["tls2"] = 0

    class MultiTLSSensor(RecordingSensor):
        def tls_signal_observation(self, tls_id: str) -> TLSSignalObservation:
            return self.observation

    multi_sensor = MultiTLSSensor()
    agent = JunctionAgent(
        "A03",
        ("tls", "tls2"),
        0.0,
        0.0,
        multi_sensor,
        controller,
    )

    agent.update_adaptive(0.0)
    agent.update_adaptive(10.0)

    assert controller.phase_changes == [("tls", 1), ("tls2", 1)]
    assert set(agent.adaptive_statistics()["tls"]) == {"tls", "tls2"}
