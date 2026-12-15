"""SUMO-backed sensors for junction agents and ambulance monitoring."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from .interfaces import (
    AgentPerception,
    SignalMovement,
    SignalPhase,
    TLSSignalObservation,
)


class SUMOSensor:
    """Read-only TraCI sensor for agent queues, signals and ambulance entries."""

    def __init__(
        self,
        connection: Any,
        agents_file: Path,
        ambulance_id: str,
    ) -> None:
        self._traci = connection
        self._ambulance_id = ambulance_id
        payload = json.loads(agents_file.read_text(encoding="utf-8"))
        self._agents = {
            agent["agent_id"]: agent for agent in payload["agents"]
        }
        self._tls_to_edges = {
            tls_id: tuple(edges)
            for agent in payload["agents"]
            for tls_id, edges in agent["incoming_approaches"].items()
        }
        self._tls_to_agent = {
            tls_id: agent["agent_id"]
            for agent in payload["agents"]
            for tls_id in agent["tls_ids"]
        }
        self._tls_phases = self._map_tls_phases()
        self._tls_movements = self._map_tls_movements()
        self._lane_capacities = self._map_lane_capacities()
        self._edge_lanes = self._map_edge_lanes()
        self._via_lane_signals = self._map_via_lane_signals()
        self._incoming_lane_signals = self._map_incoming_lane_signals()
        self._lane_pair_signals = self._map_lane_pair_signals()
        self._previous_ambulance_lane: str | None = None
        self._last_ambulance_lane_transition: dict[str, object] | None = None
        self._entered_agents: set[str] = set()
        self._approach_records: dict[
            tuple[str, str], dict[str, object]
        ] = {}
        self._last_entry_events: list[dict[str, object]] = []

    def _map_tls_phases(self) -> dict[str, tuple[SignalPhase, ...]]:
        phases_by_tls: dict[str, tuple[SignalPhase, ...]] = {}
        for tls_id in self._tls_to_edges:
            program_id = self._traci.trafficlight.getProgram(tls_id)
            logic = next(
                (
                    item
                    for item in self._traci.trafficlight.getAllProgramLogics(
                        tls_id
                    )
                    if item.programID == program_id
                ),
                None,
            )
            if logic is None:
                raise RuntimeError(
                    f"Active traffic-light program not found for TLS {tls_id}"
                )
            phases_by_tls[tls_id] = tuple(
                SignalPhase(index, str(phase.state), float(phase.duration))
                for index, phase in enumerate(logic.phases)
            )
        return phases_by_tls

    def _map_tls_movements(self) -> dict[str, tuple[SignalMovement, ...]]:
        movements_by_tls: dict[str, tuple[SignalMovement, ...]] = {}
        for tls_id in self._tls_to_edges:
            movements = []
            for link_index, connections in enumerate(
                self._traci.trafficlight.getControlledLinks(tls_id)
            ):
                for from_lane, to_lane, _via_lane in connections:
                    if from_lane and to_lane:
                        movements.append(
                            SignalMovement(
                                link_index,
                                str(from_lane),
                                str(to_lane),
                            )
                        )
            movements_by_tls[tls_id] = tuple(movements)
        return movements_by_tls

    def _map_lane_capacities(self) -> dict[str, float]:
        """Estimate lane storage in vehicles from loaded vehicle footprints."""
        vehicle_types = self._traci.vehicletype.getIDList()
        vehicle_spaces = [
            float(self._traci.vehicletype.getLength(vehicle_type))
            + float(self._traci.vehicletype.getMinGap(vehicle_type))
            for vehicle_type in vehicle_types
        ]
        if not vehicle_spaces or any(space <= 0 for space in vehicle_spaces):
            raise RuntimeError(
                "Cannot calculate lane capacities without valid SUMO vehicle "
                "lengths and minimum gaps"
            )
        average_vehicle_space = sum(vehicle_spaces) / len(vehicle_spaces)
        lane_ids = {
            lane_id
            for movements in self._tls_movements.values()
            for movement in movements
            for lane_id in (movement.incoming_lane, movement.outgoing_lane)
        }
        return {
            lane_id: float(self._traci.lane.getLength(lane_id))
            / average_vehicle_space
            for lane_id in lane_ids
        }

    def tls_signal_observation(self, tls_id: str) -> TLSSignalObservation:
        """Return program phases, movement queues, and lane storage capacity."""
        movement_lanes = {
            lane_id
            for movement in self._tls_movements[tls_id]
            for lane_id in (movement.incoming_lane, movement.outgoing_lane)
        }
        return TLSSignalObservation(
            phase_index=int(self._traci.trafficlight.getPhase(tls_id)),
            phase_remaining_s=max(
                0.0,
                float(
                    self._traci.trafficlight.getNextSwitch(tls_id)
                    - self._traci.simulation.getTime()
                ),
            ),
            phases=self._tls_phases[tls_id],
            movements=self._tls_movements[tls_id],
            lane_halting_counts={
                lane_id: int(
                    self._traci.lane.getLastStepHaltingNumber(lane_id)
                )
                for lane_id in movement_lanes
            },
            lane_capacities={
                lane_id: self._lane_capacities[lane_id]
                for lane_id in movement_lanes
            },
            program_id=str(self._traci.trafficlight.getProgram(tls_id)),
        )

    def _map_edge_lanes(self) -> dict[str, tuple[str, ...]]:
        lanes_by_edge: dict[str, list[str]] = defaultdict(list)
        for lane_id in self._traci.lane.getIDList():
            edge_id = self._traci.lane.getEdgeID(lane_id)
            lanes_by_edge[edge_id].append(lane_id)
        edge_ids = {
            edge_id for edges in self._tls_to_edges.values() for edge_id in edges
        }
        return {
            edge_id: tuple(lanes_by_edge.get(edge_id, ()))
            for edge_id in edge_ids
        }

    def _map_via_lane_signals(self) -> dict[str, list[tuple[str, int, str]]]:
        via_signals: dict[str, list[tuple[str, int, str]]] = defaultdict(list)
        for tls_id in self._tls_to_edges:
            links = self._traci.trafficlight.getControlledLinks(tls_id)
            for link_index, connections in enumerate(links):
                for from_lane, _to_lane, via_lane in connections:
                    if via_lane:
                        via_signals[via_lane].append(
                            (tls_id, link_index, from_lane)
                        )
        return via_signals

    def _map_incoming_lane_signals(
        self,
    ) -> dict[str, list[tuple[str, int]]]:
        signals_by_lane: dict[str, list[tuple[str, int]]] = defaultdict(list)
        for tls_id in self._tls_to_edges:
            links = self._traci.trafficlight.getControlledLinks(tls_id)
            for link_index, connections in enumerate(links):
                for from_lane, _to_lane, _via_lane in connections:
                    if from_lane:
                        signals_by_lane[from_lane].append((tls_id, link_index))
        return signals_by_lane

    def _map_lane_pair_signals(
        self,
    ) -> dict[tuple[str, str], list[tuple[str, int, str]]]:
        signals_by_lane_pair: dict[
            tuple[str, str], list[tuple[str, int, str]]
        ] = defaultdict(list)
        for tls_id in self._tls_to_edges:
            links = self._traci.trafficlight.getControlledLinks(tls_id)
            for link_index, connections in enumerate(links):
                for from_lane, to_lane, via_lane in connections:
                    if from_lane and to_lane:
                        signals_by_lane_pair[(from_lane, to_lane)].append(
                            (tls_id, link_index, via_lane)
                        )
        return signals_by_lane_pair

    def approaching_vehicle_count(self, tls_id: str) -> int:
        """Count vehicles on a TLS's incoming lanes."""
        vehicles = {
            vehicle_id
            for edge_id in self._tls_to_edges.get(tls_id, ())
            for lane_id in self._edge_lanes.get(edge_id, ())
            for vehicle_id in self._traci.lane.getLastStepVehicleIDs(lane_id)
        }
        return len(vehicles)

    def agent_perception(self, agent_id: str) -> AgentPerception:
        """Aggregate queue and waiting state across an agent's incoming edges."""
        agent = self._agents[agent_id]
        edge_ids = {
            edge_id
            for edges in agent["incoming_approaches"].values()
            for edge_id in edges
        }
        lane_ids = {
            lane_id
            for edge_id in edge_ids
            for lane_id in self._edge_lanes.get(edge_id, ())
        }
        vehicle_ids = {
            vehicle_id
            for lane_id in lane_ids
            for vehicle_id in self._traci.lane.getLastStepVehicleIDs(lane_id)
        }
        queue_length = sum(
            int(self._traci.lane.getLastStepHaltingNumber(lane_id))
            for lane_id in lane_ids
        )
        waiting_time_s = sum(
            float(self._traci.vehicle.getWaitingTime(vehicle_id))
            for vehicle_id in vehicle_ids
        )
        current_phases = {
            tls_id: int(self._traci.trafficlight.getPhase(tls_id))
            for tls_id in agent["tls_ids"]
        }
        phase_elapsed_s = {}
        current_time = float(self._traci.simulation.getTime())
        for tls_id in agent["tls_ids"]:
            phase_duration = float(
                self._traci.trafficlight.getPhaseDuration(tls_id)
            )
            next_switch = float(
                self._traci.trafficlight.getNextSwitch(tls_id)
            )
            phase_elapsed_s[tls_id] = max(
                0.0,
                phase_duration - max(0.0, next_switch - current_time),
            )
        return AgentPerception(
            agent_id=agent_id,
            queue_length=queue_length,
            waiting_time_s=waiting_time_s,
            current_phases=current_phases,
            phase_elapsed_s=phase_elapsed_s,
            ambulance_position=self.ambulance_position(),
        )

    def agent_queue_lengths(self) -> dict[str, int]:
        """Return queued vehicles across every agent's incoming approaches."""
        queue_lengths: dict[str, int] = {}
        for agent_id, agent in self._agents.items():
            edge_ids = {
                edge_id
                for edges in agent["incoming_approaches"].values()
                for edge_id in edges
            }
            lane_ids = {
                lane_id
                for edge_id in edge_ids
                for lane_id in self._edge_lanes.get(edge_id, ())
            }
            queue_lengths[agent_id] = sum(
                int(self._traci.lane.getLastStepHaltingNumber(lane_id))
                for lane_id in lane_ids
            )
        return queue_lengths

    def ambulance_position(self) -> dict[str, object] | None:
        """Return ambulance lane position and geographic coordinates if present."""
        if self._ambulance_id not in self._traci.vehicle.getIDList():
            return None
        x, y = self._traci.vehicle.getPosition(self._ambulance_id)
        lon, lat = self._traci.simulation.convertGeo(x, y)
        return {
            "vehicle_id": self._ambulance_id,
            "edge_id": self._traci.vehicle.getRoadID(self._ambulance_id),
            "lane_id": self._traci.vehicle.getLaneID(self._ambulance_id),
            "lane_position_m": float(
                self._traci.vehicle.getLanePosition(self._ambulance_id)
            ),
            "lat": float(lat),
            "lon": float(lon),
        }

    def ambulance_route_state(self) -> dict[str, object] | None:
        """Return route prediction inputs for the ambulance if it is present."""
        if self._ambulance_id not in self._traci.vehicle.getIDList():
            return None
        return {
            "edge_id": str(self._traci.vehicle.getRoadID(self._ambulance_id)),
            "lane_id": str(self._traci.vehicle.getLaneID(self._ambulance_id)),
            "lane_position_m": float(
                self._traci.vehicle.getLanePosition(self._ambulance_id)
            ),
            "speed_mps": float(self._traci.vehicle.getSpeed(self._ambulance_id)),
            "route_index": int(
                self._traci.vehicle.getRouteIndex(self._ambulance_id)
            ),
        }

    def record_ambulance_junction_entries(
        self,
    ) -> list[dict[str, object]]:
        """Record signal approach timing and transitions into internal lanes."""
        events: list[dict[str, object]] = []
        current_ids = set(self._traci.vehicle.getIDList())
        if self._ambulance_id not in current_ids:
            self._previous_ambulance_lane = None
            self._last_ambulance_lane_transition = None
            self._entered_agents.clear()
            self._approach_records.clear()
            self._last_entry_events = events
            return events

        lane_id = self._traci.vehicle.getLaneID(self._ambulance_id)
        now = float(self._traci.simulation.getTime())
        previous_lane = self._previous_ambulance_lane
        self._last_ambulance_lane_transition = None
        if previous_lane is not None and lane_id != previous_lane:
            self._last_ambulance_lane_transition = {
                "event": "ambulance_lane_transition",
                "time_s": now,
                "from_lane": previous_lane,
                "to_lane": lane_id,
                "from_edge": self._traci.lane.getEdgeID(previous_lane),
                "to_edge": self._traci.lane.getEdgeID(lane_id),
            }
        if not lane_id.startswith(":"):
            self._record_ambulance_approach(lane_id, now)
        if previous_lane is not None and lane_id != previous_lane:
            if lane_id.startswith(":"):
                for tls_id, link_index, from_lane in (
                    self._via_lane_signals.get(lane_id, ())
                ):
                    events.append(
                        self._junction_entry_event(
                            tls_id,
                            link_index,
                            from_lane,
                            lane_id,
                            now,
                            previous_lane,
                        )
                    )
            elif not lane_id.startswith(":") and not previous_lane.startswith(":"):
                for tls_id, link_index, via_lane in (
                    self._lane_pair_signals.get((previous_lane, lane_id), ())
                ):
                    events.append(
                        self._junction_entry_event(
                            tls_id,
                            link_index,
                            previous_lane,
                            via_lane,
                            now,
                            previous_lane,
                        )
                    )
        unique_events: list[dict[str, object]] = []
        for event in events:
            agent_id = event["agent_id"]
            if agent_id is None or agent_id not in self._entered_agents:
                unique_events.append(event)
                if isinstance(agent_id, str):
                    self._entered_agents.add(agent_id)
        events = unique_events
        self._previous_ambulance_lane = lane_id
        self._last_entry_events = events
        return events

    def ambulance_lane_transition(self) -> dict[str, object] | None:
        """Return the ambulance lane transition detected on the latest step."""
        return self._last_ambulance_lane_transition

    def _junction_entry_event(
        self,
        tls_id: str,
        link_index: int,
        from_lane: str,
        via_lane: str,
        now: float,
        observed_previous_lane: str,
    ) -> dict[str, object]:
        """Build a junction event for an observed controlled lane transition."""
        state = self._traci.trafficlight.getRedYellowGreenState(tls_id)[
            link_index
        ]
        approach = self._approach_records.pop((tls_id, from_lane), None)
        timing_source = "incoming_lane"
        if approach is None:
            approach_key = next(
                (
                    key
                    for key in self._approach_records
                    if key[0] == tls_id
                ),
                None,
            )
            if approach_key is not None:
                approach = self._approach_records.pop(approach_key)
                timing_source = "earlier_tls_approach"
            else:
                approach = {
                    "approach_arrival_time_s": now,
                    "signal_state_on_approach_arrival": state,
                    "stop_line_arrival_time_s": None,
                    "signal_state_on_stop_line_arrival": None,
                    "stopped_wait_on_approach_s": 0.0,
                }
                timing_source = "entry_fallback"
        event: dict[str, object] = {
            "event": "junction_entry",
            "time_s": now,
            "vehicle_id": self._ambulance_id,
            "agent_id": self._tls_to_agent.get(tls_id),
            "tls_id": tls_id,
            "link_index": link_index,
            "from_lane": from_lane,
            "observed_previous_lane": observed_previous_lane,
            "via_lane": via_lane,
            "signal_state": state,
            "entered_on_red": state in {"r", "R"},
            "approach_timing_source": timing_source,
        }
        event.update(approach)
        return event

    def _record_ambulance_approach(self, lane_id: str, now: float) -> None:
        """Accumulate timing for the next controlled signal on this lane."""
        controlled = self._incoming_lane_signals.get(lane_id, ())
        if not controlled:
            return
        upcoming = {
            (tls_id, link_index): (float(distance), state)
            for tls_id, link_index, distance, state in self._traci.vehicle.getNextTLS(
                self._ambulance_id
            )
        }
        matches = [
            (upcoming[(tls_id, link_index)][0], tls_id, link_index,
             upcoming[(tls_id, link_index)][1])
            for tls_id, link_index in controlled
            if (tls_id, link_index) in upcoming
        ]
        if not matches:
            return
        distance, tls_id, link_index, state = min(matches)
        key = (tls_id, lane_id)
        record = self._approach_records.setdefault(
            key,
            {
                "approach_arrival_time_s": now,
                "signal_state_on_approach_arrival": state,
                "stop_line_arrival_time_s": None,
                "signal_state_on_stop_line_arrival": None,
                "stopped_wait_on_approach_s": 0.0,
            },
        )
        if distance <= 5.0 and record["stop_line_arrival_time_s"] is None:
            record["stop_line_arrival_time_s"] = now
            record["signal_state_on_stop_line_arrival"] = state
        if self._traci.vehicle.getSpeed(self._ambulance_id) < 0.1:
            record["stopped_wait_on_approach_s"] = (
                float(record["stopped_wait_on_approach_s"]) + 1.0
            )

    @property
    def last_entry_events(self) -> tuple[dict[str, object], ...]:
        """Return junction entries observed on the latest step."""
        return tuple(self._last_entry_events)

    def replay_snapshot(self) -> dict[str, object]:
        """Return a bounded state snapshot for optional replay logging."""
        agents = {}
        for agent_id in self._agents:
            state = self.agent_perception(agent_id)
            agents[agent_id] = {
                "queue_length": state.queue_length,
                "waiting_time_s": state.waiting_time_s,
                "current_phases": state.current_phases,
                "phase_elapsed_s": state.phase_elapsed_s,
            }
        amb_pos = self.ambulance_position()
        if amb_pos is not None and self._ambulance_id in self._traci.vehicle.getIDList():
            amb_pos = dict(amb_pos)
            amb_pos["speed_mps"] = float(
                self._traci.vehicle.getSpeed(self._ambulance_id)
            )
            # Collect ETA to the nearest upcoming agent TLS from getNextTLS.
            next_tls = self._traci.vehicle.getNextTLS(self._ambulance_id)
            tls_agent_set = set(self._tls_to_agent.keys())
            agent_next_tls = [
                entry for entry in next_tls if entry[0] in tls_agent_set
            ]
            if agent_next_tls:
                # entry: (tls_id, link_index, distance_m, state)
                nearest = min(agent_next_tls, key=lambda e: e[2])
                speed = amb_pos["speed_mps"]
                dist = float(nearest[2])
                amb_pos["eta_to_next_agent_s"] = (
                    round(dist / speed, 1) if speed > 0.5 else None
                )
            else:
                amb_pos["eta_to_next_agent_s"] = None
        return {
            "time_s": float(self._traci.simulation.getTime()),
            "agents": agents,
            "ambulance": amb_pos,
        }
