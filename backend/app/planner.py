"""SUMO-independent ambulance ETA and emergency lead-time calculations."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Sequence


@dataclass(frozen=True)
class PlannerConfig:
    """Parameters used by the pure-Python ETA predictor."""

    minimum_speed_mps: float = 5.0
    replan_delta_s: float = 20.0
    discharge_headway_s: float = 2.0
    clearance_s: float = 6.0
    buffer_s: float = 5.0
    minimum_lead_time_s: float = 10.0
    maximum_lead_time_s: float = 60.0

    def __post_init__(self) -> None:
        values = (
            self.minimum_speed_mps,
            self.replan_delta_s,
            self.discharge_headway_s,
            self.clearance_s,
            self.buffer_s,
            self.minimum_lead_time_s,
            self.maximum_lead_time_s,
        )
        if any(not math.isfinite(value) or value < 0 for value in values):
            raise ValueError("planner parameters must be finite and non-negative")
        if self.minimum_speed_mps == 0:
            raise ValueError("minimum_speed_mps must be positive")
        if self.minimum_lead_time_s > self.maximum_lead_time_s:
            raise ValueError("minimum lead time cannot exceed maximum lead time")


@dataclass(frozen=True)
class ETAPrediction:
    """Estimated seconds to each upcoming controlled stop line."""

    eta_s: dict[str, float]
    status: str
    reason: str | None = None


class ETAPredictor:
    """Estimate route ETAs and flag deviations requiring route replanning."""

    def __init__(self, config: PlannerConfig | None = None) -> None:
        self.config = config or PlannerConfig()
        self._previous_eta: dict[str, dict[str, float]] = {}

    def predict(
        self,
        *,
        amb_id: str,
        current_edge: str,
        lane_position_m: float,
        current_speed_mps: float,
        route_edges: Sequence[str],
        edge_lengths_m: Mapping[str, float],
        speed_limits_mps: Mapping[str, float],
        controlled_junction_edges: Mapping[str, str],
    ) -> ETAPrediction:
        """Estimate ETAs; return status ``replan`` on route/large-ETA deviation."""
        if not amb_id:
            raise ValueError("amb_id must be non-empty")
        if (
            not math.isfinite(lane_position_m)
            or not math.isfinite(current_speed_mps)
            or lane_position_m < 0
            or current_speed_mps < 0
        ):
            raise ValueError("lane position and speed must be finite and non-negative")
        if not route_edges or len(route_edges) != len(set(route_edges)):
            raise ValueError("route_edges must be a non-empty sequence without duplicates")
        if current_edge not in route_edges:
            return ETAPrediction({}, "replan", "ambulance is off the planned route")

        required_edges = set(route_edges)
        if not required_edges <= edge_lengths_m.keys():
            raise ValueError("edge_lengths_m is missing one or more route edges")
        if not required_edges <= speed_limits_mps.keys():
            raise ValueError("speed_limits_mps is missing one or more route edges")
        for edge in route_edges:
            length = edge_lengths_m[edge]
            limit = speed_limits_mps[edge]
            if (
                not math.isfinite(length)
                or not math.isfinite(limit)
                or length <= 0
                or limit <= 0
            ):
                raise ValueError("edge lengths and speed limits must be positive and finite")

        current_index = route_edges.index(current_edge)
        if lane_position_m > edge_lengths_m[current_edge]:
            raise ValueError("lane_position_m cannot exceed the current edge length")

        etas: dict[str, float] = {}
        for agent_id, approach_edge in controlled_junction_edges.items():
            if approach_edge not in route_edges:
                continue
            target_index = route_edges.index(approach_edge)
            if target_index < current_index:
                continue

            total_time_s = 0.0
            for index in range(current_index, target_index + 1):
                edge = route_edges[index]
                distance = (
                    edge_lengths_m[edge] - lane_position_m
                    if index == current_index
                    else edge_lengths_m[edge]
                )
                effective_speed = min(
                    max(current_speed_mps, self.config.minimum_speed_mps),
                    speed_limits_mps[edge],
                )
                total_time_s += distance / effective_speed
            etas[agent_id] = total_time_s

        previous = self._previous_eta.get(amb_id, {})
        self._previous_eta[amb_id] = etas.copy()
        changed_agents = [
            agent_id
            for agent_id, eta in etas.items()
            if agent_id in previous
            and abs(eta - previous[agent_id]) > self.config.replan_delta_s
        ]
        if changed_agents:
            return ETAPrediction(
                etas,
                "replan",
                f"ETA changed by more than {self.config.replan_delta_s:g} s "
                f"for {', '.join(sorted(changed_agents))}",
            )
        return ETAPrediction(etas, "ok")

    def lead_time_s(
        self,
        queue_len_on_ambulance_approach: int,
        clearance_s: float | None = None,
        buffer_s: float | None = None,
    ) -> float:
        """Calculate a clearance-aware lead time and clip it to configured bounds."""
        if (
            isinstance(queue_len_on_ambulance_approach, bool)
            or not isinstance(queue_len_on_ambulance_approach, int)
            or queue_len_on_ambulance_approach < 0
        ):
            raise ValueError("queue length must be a non-negative integer")
        clearance = self.config.clearance_s if clearance_s is None else clearance_s
        buffer = self.config.buffer_s if buffer_s is None else buffer_s
        if (
            not math.isfinite(clearance)
            or not math.isfinite(buffer)
            or clearance < 0
            or buffer < 0
        ):
            raise ValueError("clearance and buffer must be finite and non-negative")
        lead = (
            queue_len_on_ambulance_approach * self.config.discharge_headway_s
            + clearance
            + buffer
        )
        return min(
            self.config.maximum_lead_time_s,
            max(self.config.minimum_lead_time_s, lead),
        )
