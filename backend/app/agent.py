"""Multi-TLS junction agents and queue-weighted adaptive phase selection."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .interfaces import (
    SensorInterface,
    SignalControllerInterface,
    SignalPhase,
    TLSSignalObservation,
)


@dataclass
class _TLSAdaptiveState:
    """Mutable controller bookkeeping for one TLS."""

    observed_phase: int | None = None
    green_started_at_s: float | None = None
    pending_green_phase: int | None = None
    next_decision_at_s: float | None = None
    last_update_at_s: float | None = None
    phase_usage_s: dict[int, float] = field(default_factory=dict)
    switch_count: int = 0


@dataclass
class JunctionAgent:
    """An agent that coordinates several traffic lights at one real junction."""

    agent_id: str
    tls_ids: tuple[str, ...]
    lat: float
    lon: float
    sensor: SensorInterface
    controller: SignalControllerInterface
    _adaptive_states: dict[str, _TLSAdaptiveState] = field(
        default_factory=dict,
        init=False,
        repr=False,
    )

    @classmethod
    def from_config(
        cls,
        config: dict,
        sensor: SensorInterface,
        controller: SignalControllerInterface,
    ) -> "JunctionAgent":
        """Create an agent from an entry in the configured agents file."""
        return cls(
            agent_id=config["agent_id"],
            tls_ids=tuple(config["tls_ids"]),
            lat=float(config["lat"]),
            lon=float(config["lon"]),
            sensor=sensor,
            controller=controller,
        )

    def approaching_vehicle_counts(self) -> dict[str, int]:
        """Read approaching vehicle counts for every controlled TLS."""
        return {
            tls_id: self.sensor.approaching_vehicle_count(tls_id)
            for tls_id in self.tls_ids
        }

    def set_phase_all(self, phase_index: int) -> None:
        """Set the same phase index on every controlled traffic light."""
        for tls_id in self.tls_ids:
            self.controller.set_phase(tls_id, phase_index)

    def get_phases(self) -> dict[str, int]:
        """Return current phases for every controlled traffic light."""
        return {
            tls_id: self.controller.get_phase(tls_id)
            for tls_id in self.tls_ids
        }

    def update_adaptive(
        self,
        now_s: float,
        min_green_s: float = 10.0,
        max_green_s: float = 60.0,
        decision_interval_s: float = 5.0,
        pressure_normalization: str = "per_lane_capacity",
    ) -> list[dict[str, object]]:
        """Select phases by normalized queue pressure without skipping clearance."""
        self._validate_settings(
            now_s,
            min_green_s,
            max_green_s,
            decision_interval_s,
            pressure_normalization,
        )
        events = []
        for tls_id in self.tls_ids:
            observation = self.sensor.tls_signal_observation(tls_id)
            events.extend(
                self._update_tls(
                    tls_id,
                    observation,
                    now_s,
                    min_green_s,
                    max_green_s,
                    decision_interval_s,
                    pressure_normalization,
                )
            )
        return events

    def _update_tls(
        self,
        tls_id: str,
        observation: TLSSignalObservation,
        now_s: float,
        min_green_s: float,
        max_green_s: float,
        decision_interval_s: float,
        pressure_normalization: str,
    ) -> list[dict[str, object]]:
        state = self._adaptive_states.setdefault(tls_id, _TLSAdaptiveState())
        phases = {phase.index: phase for phase in observation.phases}
        self._validate_observation(tls_id, observation, phases)
        service_phases = {
            phase.index
            for phase in observation.phases
            if self._is_service_phase(phase.state)
        }
        events: list[dict[str, object]] = []

        if state.last_update_at_s is not None:
            elapsed_since_update = now_s - state.last_update_at_s
            if state.observed_phase in service_phases:
                state.phase_usage_s[state.observed_phase] = (
                    state.phase_usage_s.get(state.observed_phase, 0.0)
                    + elapsed_since_update
                )
        phase_changed = state.observed_phase != observation.phase_index
        state.last_update_at_s = now_s

        if phase_changed:
            state.observed_phase = observation.phase_index
            if observation.phase_index in service_phases:
                if observation.phase_index == state.pending_green_phase:
                    state.pending_green_phase = None
                observation_phase = observation.phase_index
                state.green_started_at_s = now_s
                state.next_decision_at_s = (
                    now_s
                    if state.pending_green_phase is None
                    else now_s + decision_interval_s
                )
                self.controller.set_phase_duration(tls_id, max_green_s)
            else:
                observation_phase = observation.phase_index
                state.green_started_at_s = None
        else:
            observation_phase = observation.phase_index

        if observation_phase not in service_phases:
            return events
        if state.green_started_at_s is None:
            state.green_started_at_s = now_s
            state.next_decision_at_s = now_s

        green_elapsed_s = now_s - state.green_started_at_s
        if state.pending_green_phase is not None:
            if green_elapsed_s + 1e-9 >= min_green_s:
                clearance_phase = (observation_phase + 1) % len(
                    observation.phases
                )
                if clearance_phase in service_phases:
                    raise ValueError(
                        f"TLS {tls_id} has no clearance phase after "
                        f"green phase {observation_phase}"
                    )
                self.controller.set_phase(tls_id, clearance_phase)
                state.observed_phase = clearance_phase
                state.green_started_at_s = None
            return events

        decision_due = (
            state.next_decision_at_s is None
            or now_s + 1e-9 >= state.next_decision_at_s
        )
        forced_switch = green_elapsed_s + 1e-9 >= max_green_s
        if decision_due or forced_switch:
            pressures = self._phase_pressures(
                tls_id,
                observation,
                pressure_normalization,
            )
            target_phase = min(
                pressures,
                key=lambda phase_index: (-pressures[phase_index], phase_index),
            )
            current_phase = observation_phase
            if (
                green_elapsed_s + 1e-9 >= min_green_s
                and (target_phase != current_phase or forced_switch)
            ):
                clearance_phase = (current_phase + 1) % len(observation.phases)
                if clearance_phase in service_phases:
                    raise ValueError(
                        f"TLS {tls_id} has no clearance phase after "
                        f"green phase {current_phase}"
                    )
                self.controller.set_phase(tls_id, clearance_phase)
                state.observed_phase = clearance_phase
                state.green_started_at_s = None
                state.pending_green_phase = target_phase
                state.next_decision_at_s = now_s + decision_interval_s
                state.switch_count += 1
                events.append(
                    {
                        "event": "adaptive_switch",
                        "agent_id": self.agent_id,
                        "tls_id": tls_id,
                        "from_phase": current_phase,
                        "clearance_phase": clearance_phase,
                        "target_phase": target_phase,
                        "elapsed_green_s": round(green_elapsed_s, 3),
                        "forced": forced_switch,
                        "pressure_by_phase": pressures,
                    }
                )
                return events
            state.next_decision_at_s = now_s + decision_interval_s

        remaining_to_max_s = max_green_s - green_elapsed_s
        if (
            remaining_to_max_s > 0
            and observation.phase_remaining_s + 1e-9 < remaining_to_max_s
        ):
            self.controller.set_phase_duration(tls_id, remaining_to_max_s)
        return events

    def _phase_pressures(
        self,
        tls_id: str,
        observation: TLSSignalObservation,
        pressure_normalization: str,
    ) -> dict[int, float]:
        pressures = {}
        for phase in observation.phases:
            if not self._is_service_phase(phase.state):
                continue
            pressure = 0.0
            for movement in observation.movements:
                if (
                    movement.link_index >= len(phase.state)
                    or phase.state[movement.link_index] not in "Gg"
                ):
                    continue
                incoming_capacity = observation.lane_capacities.get(
                    movement.incoming_lane
                )
                outgoing_capacity = observation.lane_capacities.get(
                    movement.outgoing_lane
                )
                if (
                    incoming_capacity is None
                    or outgoing_capacity is None
                    or incoming_capacity <= 0
                    or outgoing_capacity <= 0
                ):
                    raise ValueError(
                        f"Missing positive lane capacity for a movement at "
                        f"TLS {tls_id}"
                    )
                incoming_queue = observation.lane_halting_counts.get(
                    movement.incoming_lane
                )
                outgoing_queue = observation.lane_halting_counts.get(
                    movement.outgoing_lane
                )
                if incoming_queue is None or outgoing_queue is None:
                    raise ValueError(
                        f"Missing halting-vehicle count for a movement at "
                        f"TLS {tls_id}"
                    )
                if pressure_normalization == "per_lane_capacity":
                    pressure += (
                        incoming_queue / incoming_capacity
                        - outgoing_queue / outgoing_capacity
                    )
                else:
                    pressure += (
                        incoming_queue - outgoing_queue
                    ) / incoming_capacity
            pressures[phase.index] = pressure
        if not pressures:
            raise ValueError(f"TLS {tls_id} has no green service phases")
        return pressures

    def adaptive_statistics(self) -> dict[str, object]:
        """Return per-TLS phase usage and adaptive switch counts."""
        tls_statistics = {
            tls_id: {
                "phase_usage_s": {
                    str(phase_index): round(seconds, 3)
                    for phase_index, seconds in sorted(state.phase_usage_s.items())
                },
                "switch_count": state.switch_count,
            }
            for tls_id, state in sorted(self._adaptive_states.items())
        }
        return {
            "agent_id": self.agent_id,
            "tls": tls_statistics,
            "switch_count": sum(
                state.switch_count for state in self._adaptive_states.values()
            ),
        }

    @staticmethod
    def _is_service_phase(state: str) -> bool:
        return any(signal in "Gg" for signal in state) and not any(
            signal in "yY" for signal in state
        )

    @staticmethod
    def _validate_observation(
        tls_id: str,
        observation: TLSSignalObservation,
        phases: dict[int, SignalPhase],
    ) -> None:
        if observation.phase_index not in phases:
            raise ValueError(
                f"Current phase {observation.phase_index} is missing from "
                f"the active program for TLS {tls_id}"
            )
        if not math.isfinite(observation.phase_remaining_s):
            raise ValueError(f"Invalid phase duration reported for TLS {tls_id}")
        if any(len(phase.state) == 0 for phase in observation.phases):
            raise ValueError(f"Empty phase state reported for TLS {tls_id}")
        if any(
            movement.link_index < 0
            or movement.link_index >= len(phase.state)
            for phase in observation.phases
            for movement in observation.movements
        ):
            raise ValueError(
                f"Movement link index is outside the active program for TLS "
                f"{tls_id}"
            )

    @staticmethod
    def _validate_settings(
        now_s: float,
        min_green_s: float,
        max_green_s: float,
        decision_interval_s: float,
        pressure_normalization: str,
    ) -> None:
        values = (now_s, min_green_s, max_green_s, decision_interval_s)
        if not all(math.isfinite(value) for value in values):
            raise ValueError("Adaptive controller settings must be finite")
        if min_green_s <= 0 or max_green_s < min_green_s:
            raise ValueError("Green durations must satisfy 0 < min_green <= max_green")
        if decision_interval_s <= 0:
            raise ValueError("Decision interval must be positive")
        if pressure_normalization not in {
            "per_lane_capacity",
            "incoming_lane_capacity",
        }:
            raise ValueError(
                f"Unknown pressure normalization: {pressure_normalization}"
            )
