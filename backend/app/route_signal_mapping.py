"""Pure-Python route-to-signal mapping from a SUMO network and agent config."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Mapping, Sequence

from backend.app.interfaces import (
    SignalControllerInterface,
    SignalPhase,
    TLSSignalObservation,
)


@dataclass(frozen=True)
class RouteMovement:
    """One route edge transition and its possible signal-controlled lanes."""

    route_index: int
    agent_id: str
    tls_id: str
    from_edge: str
    to_edge: str
    link_lanes: Mapping[int, tuple[str, ...]]

    @property
    def link_indices(self) -> tuple[int, ...]:
        """Return the static signal link indices for this route movement."""
        return tuple(sorted(self.link_lanes))

    def green_phases(
        self,
        phases: Sequence[SignalPhase],
        lane_id: str | None = None,
    ) -> frozenset[int]:
        """Return phases green for every candidate lane, or the observed lane."""
        if not self.link_indices:
            return frozenset()

        def green_for(links: Sequence[int]) -> frozenset[int]:
            green_by_link = {
                link_index: {
                    phase.index
                    for phase in phases
                    if len(phase.state) > link_index
                    and phase.state[link_index] in {"G", "g"}
                }
                for link_index in links
            }
            return frozenset(set.intersection(*green_by_link.values()))

        common_green = green_for(self.link_indices)
        if common_green:
            return common_green
        if lane_id is not None:
            matching = tuple(
                link_index
                for link_index, lanes in self.link_lanes.items()
                if lane_id in lanes
            )
            if matching:
                return green_for(matching)
        return frozenset()


@dataclass(frozen=True)
class RouteSignalPlan:
    """Static program and route movements for one controlled TLS."""

    agent_id: str
    tls_id: str
    phases: tuple[SignalPhase, ...]
    movements: tuple[RouteMovement, ...]


@dataclass(frozen=True)
class RouteSignalContext:
    """Network data and route-aware mappings for a single ambulance route."""

    route_edges: tuple[str, ...]
    route_agents: tuple[str, ...]
    edge_lengths_m: Mapping[str, float]
    speed_limits_mps: Mapping[str, float]
    controlled_junction_edges: Mapping[str, tuple[str, ...]]
    plans_by_tls: Mapping[str, RouteSignalPlan]
    movements_by_agent: Mapping[str, tuple[RouteMovement, ...]]


@lru_cache(maxsize=8)
def build_route_signal_context(
    network_file: Path,
    agents_file: Path,
    route_edges: tuple[str, ...],
) -> RouteSignalContext:
    """Find actual route links, lanes, and green phases in a static SUMO net."""
    if not route_edges or len(route_edges) != len(set(route_edges)):
        raise ValueError("route_edges must be non-empty and contain no duplicates")

    agent_payload = json.loads(agents_file.read_text(encoding="utf-8"))
    agent_by_tls = {
        tls_id: agent["agent_id"]
        for agent in agent_payload["agents"]
        for tls_id in agent["tls_ids"]
    }

    root = ET.parse(network_file).getroot()
    edge_lengths, speed_limits = _route_edge_data(root, route_edges)
    route_positions: dict[tuple[str, str], list[int]] = {}
    for index, pair in enumerate(zip(route_edges, route_edges[1:])):
        route_positions.setdefault(pair, []).append(index)

    raw_movements: dict[
        tuple[str, int, str, str], dict[int, set[str]]
    ] = {}
    for connection in root.findall("connection"):
        tls_id = connection.get("tl")
        from_edge = connection.get("from")
        to_edge = connection.get("to")
        link_index = connection.get("linkIndex")
        if (
            tls_id not in agent_by_tls
            or from_edge is None
            or to_edge is None
            or link_index is None
        ):
            continue
        route_indices = route_positions.get((from_edge, to_edge), ())
        if not route_indices:
            continue
        lane_number = connection.get("fromLane")
        if lane_number is None:
            raise ValueError(
                f"Signal connection {tls_id}/{link_index} is missing fromLane"
            )
        lane_id = f"{from_edge}_{lane_number}"
        for route_index in route_indices:
            key = (tls_id, route_index, from_edge, to_edge)
            raw_movements.setdefault(key, {}).setdefault(
                int(link_index), set()
            ).add(lane_id)

    phases_by_tls = _static_program_phases(root, raw_movements)
    movements_by_tls: dict[str, list[RouteMovement]] = {}
    movements_by_agent: dict[str, list[RouteMovement]] = {}
    controlled_edges: dict[str, list[tuple[int, str]]] = {}
    for (tls_id, route_index, from_edge, to_edge), link_lanes in sorted(
        raw_movements.items(),
        key=lambda item: (item[0][1], item[0][0]),
    ):
        agent_id = agent_by_tls[tls_id]
        movement = RouteMovement(
            route_index=route_index,
            agent_id=agent_id,
            tls_id=tls_id,
            from_edge=from_edge,
            to_edge=to_edge,
            link_lanes={
                index: tuple(sorted(lanes))
                for index, lanes in sorted(link_lanes.items())
            },
        )
        movements_by_tls.setdefault(tls_id, []).append(movement)
        movements_by_agent.setdefault(agent_id, []).append(movement)
        controlled_edges.setdefault(agent_id, []).append((route_index, from_edge))

    plans = {
        tls_id: RouteSignalPlan(
            agent_id=agent_by_tls[tls_id],
            tls_id=tls_id,
            phases=phases_by_tls[tls_id],
            movements=tuple(movements),
        )
        for tls_id, movements in movements_by_tls.items()
    }
    sorted_agent_movements = {
        agent_id: tuple(sorted(movements, key=lambda item: item.route_index))
        for agent_id, movements in movements_by_agent.items()
    }
    route_agents = tuple(
        dict.fromkeys(
            movement.agent_id
            for movement in sorted(
                (movement for group in movements_by_agent.values() for movement in group),
                key=lambda item: item.route_index,
            )
        )
    )
    return RouteSignalContext(
        route_edges=route_edges,
        route_agents=route_agents,
        edge_lengths_m=edge_lengths,
        speed_limits_mps=speed_limits,
        controlled_junction_edges={
            agent_id: tuple(
                edge
                for _index, edge in sorted(
                    set(edge_pairs), key=lambda item: item[0]
                )
            )
            for agent_id, edge_pairs in controlled_edges.items()
        },
        plans_by_tls=plans,
        movements_by_agent=sorted_agent_movements,
    )


def _route_edge_data(
    root: ET.Element,
    route_edges: Sequence[str],
) -> tuple[dict[str, float], dict[str, float]]:
    """Extract representative length and maximum lane speed per route edge."""
    route_edge_ids = set(route_edges)
    lengths: dict[str, float] = {}
    speeds: dict[str, float] = {}
    for edge in root.findall("edge"):
        edge_id = edge.get("id")
        if edge_id not in route_edge_ids:
            continue
        lanes = edge.findall("lane")
        lane_lengths = [
            float(lane.get("length", "0")) for lane in lanes
        ]
        lane_speeds = [float(lane.get("speed", "0")) for lane in lanes]
        if not lane_lengths or min(lane_lengths) <= 0 or min(lane_speeds) <= 0:
            raise ValueError(f"Invalid route edge geometry or speed: {edge_id}")
        lengths[edge_id] = max(lane_lengths)
        speeds[edge_id] = max(lane_speeds)
    missing_edges = route_edge_ids - lengths.keys()
    if missing_edges:
        raise ValueError(f"Network is missing route edges: {sorted(missing_edges)}")
    return lengths, speeds


def _static_program_phases(
    root: ET.Element,
    raw_movements: Mapping[tuple[str, int, str, str], object],
) -> dict[str, tuple[SignalPhase, ...]]:
    """Read static programs for every TLS matched to the ambulance route."""
    tls_ids = {key[0] for key in raw_movements}
    phases_by_tls: dict[str, tuple[SignalPhase, ...]] = {}
    for tls_id in tls_ids:
        logics = [
            item for item in root.findall("tlLogic") if item.get("id") == tls_id
        ]
        static_logics = [
            item for item in logics if item.get("type") == "static"
        ]
        selected = next(
            (
                item
                for item in static_logics
                if item.get("programID") == "0"
            ),
            static_logics[0] if static_logics else None,
        )
        if selected is None:
            raise ValueError(f"TLS {tls_id} has no static signal program")
        phases_by_tls[tls_id] = tuple(
            SignalPhase(
                index=index,
                state=phase.get("state", ""),
                duration_s=float(phase.get("duration", "0")),
            )
            for index, phase in enumerate(selected.findall("phase"))
        )
        if not phases_by_tls[tls_id]:
            raise ValueError(f"Static signal program has no phases: {tls_id}")
    return phases_by_tls


@dataclass
class _TLSActuationState:
    """Bookkeeping for emergency and recovery extensions at one TLS."""

    phase_index: int | None = None
    phase_started_at_s: float | None = None
    preemption_started_at_s: float | None = None
    preemption_phase: int | None = None
    target_green_minimum_completed: bool = False
    held_phases: set[int] | None = None
    recovery_phase: int | None = None
    recovery_phase_started_at_s: float | None = None
    recovery_extended: bool = False
    original_program_id: str | None = None
    clearance_stage: str | None = None
    clearance_stage_started_at_s: float | None = None
    clearance_return_phase: int | None = None
    intended_target_phase: int | None = None
    yellow_state: str | None = None
    all_red_state: str | None = None


class SafeSignalActuator:
    """Hold a target green, or reach it through yellow and all-red.

    A conflicting green is never replaced by another green directly. After the
    configured minimum green, the actuator derives yellow, holds it, holds
    all-red, restores the original SUMO program, and only then selects the
    target phase. ``set_signal_state`` puts SUMO in the online program, so
    every clearance path restores the saved program before returning.
    """

    YELLOW_HOLD_S = 3.0
    ALL_RED_HOLD_S = 2.0

    def __init__(
        self,
        controller: SignalControllerInterface,
        maximum_hold_s: float = 40.0,
        recovery_queue_threshold: int = 3,
        recovery_max_s: float = 90.0,
        minimum_green_s: float = 10.0,
    ) -> None:
        self._controller = controller
        self.maximum_hold_s = maximum_hold_s
        self.recovery_queue_threshold = recovery_queue_threshold
        self.recovery_max_s = recovery_max_s
        self.minimum_green_s = minimum_green_s
        self._states: dict[str, _TLSActuationState] = {}
        self.events: list[dict[str, object]] = []
        self._hold_durations: list[tuple[str, float]] = []
        self._recovery_durations: list[float] = []

    def update(
        self,
        *,
        agent_id: str,
        tls_id: str,
        observation: TLSSignalObservation,
        now_s: float,
        mode: str,
        target_phases: frozenset[int],
        target_link_indices: tuple[int, ...],
        held_queue_by_phase: Mapping[int, int],
        recovery_started_at_s: float | None,
        allow_recovery: bool = True,
    ) -> None:
        """Advance one TLS, including timed yellow and all-red clearance."""
        state = self._states.setdefault(tls_id, _TLSActuationState(held_phases=set()))
        if observation.program_id and observation.program_id != "online":
            state.original_program_id = observation.program_id
        phase = next(
            (item for item in observation.phases if item.index == observation.phase_index),
            None,
        )
        if phase is None:
            raise ValueError(f"Observed phase is absent from TLS {tls_id} program")

        if state.clearance_stage is not None:
            self._advance_clearance(
                agent_id,
                tls_id,
                state,
                observation,
                now_s,
                mode,
                target_phases,
                target_link_indices,
            )
            return

        if state.phase_index != observation.phase_index:
            if state.recovery_phase is not None:
                previous_phase = next(
                    item
                    for item in observation.phases
                    if item.index == state.phase_index
                )
                self._finish_recovery_phase(
                    agent_id,
                    tls_id,
                    state,
                    now_s,
                    previous_phase,
                    max(0.0, now_s - state.phase_started_at_s)
                    if state.phase_started_at_s is not None
                    else 0.0,
                    restore_remaining=False,
                )
            state.phase_index = observation.phase_index
            state.phase_started_at_s = now_s - max(
                0.0, phase.duration_s - observation.phase_remaining_s
            )

        assert state.phase_started_at_s is not None
        phase_age_s = max(0.0, now_s - state.phase_started_at_s)
        if (
            state.preemption_started_at_s is not None
            and state.preemption_phase == observation.phase_index
            and phase_age_s >= phase.duration_s
        ):
            state.target_green_minimum_completed = True
        serves_target = (
            mode == "EMERGENCY"
            and observation.phase_index in target_phases
            and self._links_all_green(phase.state, target_link_indices)
        )

        if serves_target:
            if state.preemption_started_at_s is None:
                state.preemption_started_at_s = now_s
                state.preemption_phase = observation.phase_index
                state.target_green_minimum_completed = (
                    phase_age_s >= phase.duration_s
                )
                state.held_phases = set(
                    self._green_phases_after(
                        observation.phases,
                        observation.phase_index,
                    )
                )
                self.events.append(
                    {
                        "event": "preemption_start",
                        "time_s": now_s,
                        "agent_id": agent_id,
                        "tls_id": tls_id,
                        "phase_index": observation.phase_index,
                        "target_link_indices": list(target_link_indices),
                    }
                )
            elif phase_age_s >= phase.duration_s:
                state.target_green_minimum_completed = True
            hold_elapsed_s = now_s - state.preemption_started_at_s
            desired_remaining_s = max(
                observation.phase_remaining_s,
                self.maximum_hold_s - hold_elapsed_s,
            )
            self._extend_green(
                tls_id,
                phase,
                observation.phase_remaining_s,
                desired_remaining_s,
            )
            return

        if (
            mode == "EMERGENCY"
            and target_phases
            and self._phase_has_green(phase)
            and not self._links_all_green(phase.state, target_link_indices)
        ):
            if phase_age_s + 1e-9 < self.minimum_green_s:
                self._hold_until_minimum_green(
                    tls_id,
                    phase_age_s,
                    observation.phase_remaining_s,
                )
                return
            if state.preemption_started_at_s is not None:
                self._finish_preemption(
                    agent_id,
                    tls_id,
                    state,
                    now_s,
                    phase_age_s,
                    phase,
                )
            if self._begin_clearance(
                agent_id,
                tls_id,
                state,
                observation,
                phase,
                now_s,
                target_phases,
                target_link_indices,
            ):
                return

        if state.preemption_started_at_s is not None:
            self._finish_preemption(agent_id, tls_id, state, now_s, phase_age_s, phase)

        if mode == "RECOVERY" and allow_recovery:
            queue_len = held_queue_by_phase.get(observation.phase_index, 0)
            if (
                state.held_phases
                and observation.phase_index in state.held_phases
                and queue_len > self.recovery_queue_threshold
                and recovery_started_at_s is not None
                and now_s < recovery_started_at_s + self.recovery_max_s
            ):
                if state.recovery_phase != observation.phase_index:
                    state.recovery_phase = observation.phase_index
                    state.recovery_phase_started_at_s = now_s
                    state.recovery_extended = False
                    self.events.append(
                        {
                            "event": "recovery_approach_start",
                            "time_s": now_s,
                            "agent_id": agent_id,
                            "tls_id": tls_id,
                            "phase_index": observation.phase_index,
                            "queue_len": queue_len,
                        }
                    )
                assert recovery_started_at_s is not None
                desired_remaining_s = max(
                    observation.phase_remaining_s,
                    recovery_started_at_s
                    + self.recovery_max_s
                    - now_s,
                )
                extended = self._extend_green(
                    tls_id,
                    phase,
                    observation.phase_remaining_s,
                    desired_remaining_s,
                )
                state.recovery_extended = state.recovery_extended or extended
                return

        if state.recovery_phase is not None:
            self._finish_recovery_phase(
                agent_id,
                tls_id,
                state,
                now_s,
                phase,
                phase_age_s,
            )

    def held_queue_by_phase(
        self,
        tls_id: str,
        observation: TLSSignalObservation,
    ) -> dict[int, int]:
        """Return queue totals on each green phase previously delayed by preemption."""
        state = self._states.get(tls_id)
        if state is None or not state.held_phases:
            return {}
        incoming_lane_by_link: dict[int, set[str]] = {}
        for movement in observation.movements:
            incoming_lane_by_link.setdefault(movement.link_index, set()).add(
                movement.incoming_lane
            )
        phase_queues: dict[int, int] = {}
        for phase in observation.phases:
            if phase.index not in state.held_phases:
                continue
            lanes = {
                lane
                for link_index, state_char in enumerate(phase.state)
                if state_char in {"G", "g"}
                for lane in incoming_lane_by_link.get(link_index, ())
            }
            phase_queues[phase.index] = sum(
                observation.lane_halting_counts.get(lane, 0) for lane in lanes
            )
        return phase_queues

    def hold_times_by_agent(self) -> dict[str, float]:
        """Return mean measured preemption hold duration for each agent."""
        by_agent: dict[str, list[float]] = {}
        for agent_id, duration_s in self._hold_durations:
            by_agent.setdefault(agent_id, []).append(duration_s)
        return {
            agent_id: sum(values) / len(values)
            for agent_id, values in sorted(by_agent.items())
        }

    def held_duration_for_agent(self, agent_id: str, now_s: float) -> float:
        """Return elapsed green-hold time, excluding time waiting for target green."""
        starts = [
            state.preemption_started_at_s
            for tls_id, state in self._states.items()
            if state.preemption_started_at_s is not None
            and any(
                event["event"] == "preemption_start"
                and event["agent_id"] == agent_id
                and event["tls_id"] == tls_id
                and event["time_s"] == state.preemption_started_at_s
                for event in self.events
            )
        ]
        if not starts:
            return 0.0
        return max(now_s - start for start in starts)

    def mean_recovery_time_s(self) -> float | None:
        """Return mean duration of completed recovery approaches."""
        if not self._recovery_durations:
            return None
        return sum(self._recovery_durations) / len(self._recovery_durations)

    def preempted_agents(self) -> set[str]:
        """Return agents that served at least one emergency target phase."""
        return {
            str(event["agent_id"])
            for event in self.events
            if event["event"] == "preemption_start"
        }

    def _extend_green(
        self,
        tls_id: str,
        phase: SignalPhase,
        current_remaining_s: float,
        desired_remaining_s: float,
    ) -> bool:
        if (
            not self._phase_has_green(phase)
            or desired_remaining_s <= current_remaining_s + 1e-6
        ):
            return False
        self._controller.set_phase_duration(tls_id, desired_remaining_s)
        return True

    def _finish_preemption(
        self,
        agent_id: str,
        tls_id: str,
        state: _TLSActuationState,
        now_s: float,
        phase_age_s: float,
        phase: SignalPhase,
    ) -> None:
        assert state.preemption_started_at_s is not None
        hold_s = max(0.0, now_s - state.preemption_started_at_s)
        if not state.target_green_minimum_completed and state.held_phases is not None:
            state.held_phases.clear()
        self._hold_durations.append((agent_id, hold_s))
        self.events.append(
            {
                "event": "preemption_release",
                "time_s": now_s,
                "agent_id": agent_id,
                "tls_id": tls_id,
                "phase_index": state.preemption_phase,
                "held_time_s": hold_s,
                "held_phases": sorted(state.held_phases or ()),
            }
        )
        if (
            state.phase_index == state.preemption_phase
            and self._phase_has_green(phase)
        ):
            minimum_remaining_s = max(0.0, phase.duration_s - phase_age_s)
            observed_remaining_s = self._controller.remaining_phase_duration(tls_id)
            if (
                observed_remaining_s > minimum_remaining_s + 1e-6
                and (
                    not self._phase_has_clearance(phase)
                    or phase_age_s >= phase.duration_s
                )
            ):
                self._controller.set_phase_duration(
                    tls_id,
                    max(0.1, minimum_remaining_s),
                )
        state.preemption_started_at_s = None
        state.preemption_phase = None
        state.target_green_minimum_completed = False

    def _finish_recovery_phase(
        self,
        agent_id: str,
        tls_id: str,
        state: _TLSActuationState,
        now_s: float,
        phase: SignalPhase,
        phase_age_s: float,
        restore_remaining: bool = True,
    ) -> None:
        assert state.recovery_phase is not None
        started = state.recovery_phase_started_at_s
        duration_s = max(0.0, now_s - started) if started is not None else 0.0
        self._recovery_durations.append(duration_s)
        self.events.append(
            {
                "event": "recovery_approach_end",
                "time_s": now_s,
                "agent_id": agent_id,
                "tls_id": tls_id,
                "phase_index": state.recovery_phase,
                "recovery_duration_s": duration_s,
            }
        )
        if (
            restore_remaining
            and state.recovery_extended
            and self._phase_has_green(phase)
        ):
            minimum_remaining_s = max(0.0, phase.duration_s - phase_age_s)
            observed_remaining_s = self._controller.remaining_phase_duration(tls_id)
            if (
                observed_remaining_s > minimum_remaining_s + 1e-6
                and (
                    not self._phase_has_clearance(phase)
                    or phase_age_s >= phase.duration_s
                )
            ):
                self._controller.set_phase_duration(
                    tls_id,
                    max(0.1, minimum_remaining_s),
                )
        state.recovery_phase = None
        state.recovery_phase_started_at_s = None
        state.recovery_extended = False

    @staticmethod
    def _green_phases_after(
        phases: Sequence[SignalPhase],
        target_phase: int,
    ) -> set[int]:
        """Return later green phases deferred while the target green is extended."""
        green_phases = {
            phase.index
            for phase in phases
            if SafeSignalActuator._phase_has_green(phase)
        }
        deferred: set[int] = set()
        for offset in range(1, len(phases)):
            index = (target_phase + offset) % len(phases)
            if index == target_phase:
                break
            if index in green_phases:
                deferred.add(index)
        return deferred

    @staticmethod
    def _phase_has_green(phase: SignalPhase) -> bool:
        return any(char in {"G", "g"} for char in phase.state)

    @staticmethod
    def _phase_has_clearance(phase: SignalPhase) -> bool:
        return any(char in {"Y", "y"} for char in phase.state)

    @staticmethod
    def derive_yellow_state(current_state: str, target_state: str) -> str:
        """Yellow only the greens that the target phase does not keep."""
        if len(current_state) != len(target_state):
            raise ValueError(
                "current and target signal states must have equal length"
            )
        derived: list[str] = []
        for current, target in zip(current_state, target_state):
            if current in {"G", "g"} and target not in {"G", "g"}:
                derived.append("y" if current == "g" else "Y")
            else:
                derived.append(current)
        return "".join(derived)

    def _hold_until_minimum_green(
        self,
        tls_id: str,
        phase_age_s: float,
        phase_remaining_s: float,
    ) -> None:
        remaining_until_minimum = self.minimum_green_s - phase_age_s
        if phase_remaining_s + 1e-9 < remaining_until_minimum:
            self._controller.set_phase_duration(tls_id, remaining_until_minimum)

    def _begin_clearance(
        self,
        agent_id: str,
        tls_id: str,
        state: _TLSActuationState,
        observation: TLSSignalObservation,
        phase: SignalPhase,
        now_s: float,
        target_phases: frozenset[int],
        target_link_indices: tuple[int, ...],
    ) -> bool:
        target = self._intended_target_phase(
            observation,
            phase.index,
            target_phases,
            target_link_indices,
        )
        if target is None:
            return False
        program_id = state.original_program_id
        if not program_id or program_id == "online":
            raise RuntimeError(
                f"TLS {tls_id} has no original signal program to restore"
            )
        yellow_state = self.derive_yellow_state(phase.state, target.state)
        state.clearance_stage = "yellow"
        state.clearance_stage_started_at_s = now_s
        state.clearance_return_phase = phase.index
        state.intended_target_phase = target.index
        state.yellow_state = yellow_state
        state.all_red_state = "r" * len(phase.state)
        self._controller.set_signal_state(tls_id, yellow_state)
        self._controller.set_phase_duration(tls_id, self.YELLOW_HOLD_S)
        self.events.append(
            {
                "event": "preemption_yellow_start",
                "time_s": now_s,
                "agent_id": agent_id,
                "tls_id": tls_id,
                "from_phase": phase.index,
                "target_phase": target.index,
                "program_id": program_id,
                "signal_state": yellow_state,
            }
        )
        return True

    def _advance_clearance(
        self,
        agent_id: str,
        tls_id: str,
        state: _TLSActuationState,
        observation: TLSSignalObservation,
        now_s: float,
        mode: str,
        target_phases: frozenset[int],
        target_link_indices: tuple[int, ...],
    ) -> None:
        if mode != "EMERGENCY" or not target_phases:
            self._abort_clearance(agent_id, tls_id, state, now_s, mode)
            return
        started = state.clearance_stage_started_at_s
        if started is None:
            raise RuntimeError(f"TLS {tls_id} clearance is missing a start time")
        elapsed_s = max(0.0, now_s - started)
        if state.clearance_stage == "yellow":
            if elapsed_s + 1e-9 < self.YELLOW_HOLD_S:
                return
            if not state.all_red_state:
                raise RuntimeError(f"TLS {tls_id} is missing an all-red state")
            self._controller.set_signal_state(tls_id, state.all_red_state)
            self._controller.set_phase_duration(tls_id, self.ALL_RED_HOLD_S)
            state.clearance_stage = "all_red"
            state.clearance_stage_started_at_s = now_s
            self.events.append(
                {
                    "event": "preemption_all_red_start",
                    "time_s": now_s,
                    "agent_id": agent_id,
                    "tls_id": tls_id,
                    "signal_state": state.all_red_state,
                    "target_phase": state.intended_target_phase,
                }
            )
            return
        if state.clearance_stage != "all_red":
            raise RuntimeError(
                f"Unknown clearance stage {state.clearance_stage} for TLS {tls_id}"
            )
        if elapsed_s + 1e-9 < self.ALL_RED_HOLD_S:
            return
        refreshed = self._intended_target_phase(
            observation,
            state.clearance_return_phase
            if state.clearance_return_phase is not None
            else observation.phase_index,
            target_phases,
            target_link_indices,
        )
        if refreshed is not None:
            state.intended_target_phase = refreshed.index
        if (
            state.intended_target_phase is None
            or state.intended_target_phase not in target_phases
            or refreshed is None
            or not self._links_all_green(refreshed.state, target_link_indices)
        ):
            self._abort_clearance(agent_id, tls_id, state, now_s, mode)
            return
        self._restore_saved_program(
            tls_id,
            state,
            state.intended_target_phase,
        )
        self.events.append(
            {
                "event": "preemption_program_restored",
                "time_s": now_s,
                "agent_id": agent_id,
                "tls_id": tls_id,
                "program_id": state.original_program_id,
                "phase_index": state.intended_target_phase,
            }
        )
        state.clearance_stage = None
        state.clearance_stage_started_at_s = None
        state.yellow_state = None
        state.all_red_state = None

    def _abort_clearance(
        self,
        agent_id: str,
        tls_id: str,
        state: _TLSActuationState,
        now_s: float,
        mode: str,
    ) -> None:
        return_phase = (
            state.clearance_return_phase
            if state.clearance_return_phase is not None
            else state.phase_index
        )
        if return_phase is None:
            raise RuntimeError(
                f"TLS {tls_id} cannot leave the online program without a phase"
            )
        self._restore_saved_program(tls_id, state, return_phase)
        self.events.append(
            {
                "event": "preemption_clearance_interrupted",
                "time_s": now_s,
                "agent_id": agent_id,
                "tls_id": tls_id,
                "mode": mode,
                "program_id": state.original_program_id,
                "phase_index": return_phase,
            }
        )
        state.clearance_stage = None
        state.clearance_stage_started_at_s = None
        state.intended_target_phase = None
        state.yellow_state = None
        state.all_red_state = None

    def _restore_saved_program(
        self,
        tls_id: str,
        state: _TLSActuationState,
        phase_index: int,
    ) -> None:
        program_id = state.original_program_id
        if not program_id or program_id == "online":
            raise RuntimeError(
                f"TLS {tls_id} has no original signal program to restore"
            )
        self._controller.set_program(tls_id, program_id)
        self._controller.set_phase(tls_id, phase_index)

    def _intended_target_phase(
        self,
        observation: TLSSignalObservation,
        current_phase: int,
        target_phases: frozenset[int],
        target_link_indices: tuple[int, ...],
    ) -> SignalPhase | None:
        matches = [
            phase
            for phase in observation.phases
            if phase.index in target_phases
            and self._links_all_green(phase.state, target_link_indices)
        ]
        if not matches:
            return None
        cycle = len(observation.phases)
        return min(
            matches,
            key=lambda phase: (
                (phase.index - current_phase - 1) % cycle,
                phase.index,
            ),
        )

    @staticmethod
    def _links_all_green(state: str, link_indices: tuple[int, ...]) -> bool:
        if not link_indices:
            return False
        return all(
            0 <= index < len(state) and state[index] in {"G", "g"}
            for index in link_indices
        )
