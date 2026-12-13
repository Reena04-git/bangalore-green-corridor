"""SUMO-independent emergency orchestration over sensor/controller interfaces."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Mapping

# If the ETA to the next crossing of the same TLS is at or below this value
# when the ambulance finishes the current crossing, skip RECOVERY and stay
# armed so the second green is prepared immediately with the same safe
# clearance (yellow → all-red → target green).
_REPEAT_CROSSING_ETA_THRESHOLD_S: float = 120.0

from backend.app.interfaces import SensorInterface, SignalControllerInterface
from backend.app.messaging import MessageBus, MessageBusConfig
from backend.app.mode_manager import ModeManager, ModeManagerConfig
from backend.app.planner import ETAPredictor
from backend.app.route_signal_mapping import (
    RouteMovement,
    RouteSignalContext,
    SafeSignalActuator,
    build_route_signal_context,
)


_VARIANTS: dict[str, tuple[bool, bool, bool, float]] = {
    "full": (True, True, True, 0.0),
    "full_no_coordination": (False, False, True, 0.0),
    "full_no_advance": (True, False, True, 0.0),
    "full_no_recovery": (True, True, False, 0.0),
    "full_loss30": (True, True, True, 0.3),
    "full_loss100": (True, True, True, 1.0),
}


class FullEmergencyController:
    """Coordinate route alerts, local detection, safe preemption, and recovery."""

    def __init__(
        self,
        *,
        variant: str,
        seed: int,
        ambulance_id: str,
        route_edges: tuple[str, ...],
        network_file: Path,
        agents_file: Path,
        sensor: SensorInterface,
        signal_controller: SignalControllerInterface,
    ) -> None:
        if variant not in _VARIANTS:
            raise ValueError(f"Unknown full-controller variant: {variant}")
        (
            self._coordination_enabled,
            self._advance_enabled,
            self._recovery_enabled,
            loss_probability,
        ) = _VARIANTS[variant]
        self.variant = variant
        self.ambulance_id = ambulance_id
        self.context: RouteSignalContext = build_route_signal_context(
            network_file,
            agents_file,
            route_edges,
        )
        self._sensor = sensor
        self._manager_config = ModeManagerConfig()
        self._manager = ModeManager(
            self._load_agent_ids(agents_file),
            self._manager_config,
        )
        self._planner = ETAPredictor()
        self._actuator = SafeSignalActuator(
            signal_controller,
            maximum_hold_s=self._manager_config.max_hold_s,
            recovery_queue_threshold=self._manager_config.recovery_queue_threshold,
            recovery_max_s=self._manager_config.recovery_max_s,
        )
        self._bus = (
            MessageBus.from_agents_file(
                agents_file,
                MessageBusConfig(
                    latency_s=1.0,
                    loss_probability=loss_probability,
                    seed=seed,
                ),
            )
            if self._coordination_enabled
            else None
        )
        self._route_index = {
            agent_id: index
            for index, agent_id in enumerate(self.context.route_agents)
        }
        self._pending_alerts: dict[str, Mapping[str, object]] = {}
        self._active_targets: dict[str, RouteMovement] = {}
        self._preemption_gate_open: set[str] = set()
        self._exhausted_crossings: set[tuple[str, int]] = set()
        self._deferred_movement_alerts: dict[
            str, tuple[int, dict[str, object]]
        ] = {}
        self._notified_crossings: set[tuple[str, int]] = set()
        self._current_route_position = -1
        self._dispatched = False
        self._message_sequence = 0
        self._manager_log_cursor = 0
        self._bus_log_cursor = 0
        self._actuator_log_cursor = 0
        self._events: list[dict[str, object]] = []
        self._history: list[dict[str, object]] = []
        self._recovery_started_at: dict[str, float] = {}
        # Maps agent_id → next RouteMovement on the same TLS when a
        # repeated-crossing fast-arm is pending (recovery skipped).
        self._repeat_crossing_pending: dict[str, RouteMovement] = {}
        # Latest ETA per agent, updated each step by _update_repeat_crossing_eta.
        self._last_eta_s: dict[str, float] = {}
        for tls_id, plan in self.context.plans_by_tls.items():
            self._record(
                {
                    "event": "route_signal_mapped",
                    "agent_id": plan.agent_id,
                    "tls_id": tls_id,
                    "route_movements": [
                        {
                            "route_index": movement.route_index,
                            "from_edge": movement.from_edge,
                            "to_edge": movement.to_edge,
                            "link_lanes": {
                                str(index): list(lanes)
                                for index, lanes in movement.link_lanes.items()
                            },
                        }
                        for movement in plan.movements
                    ],
                }
            )

    def update(
        self,
        now_s: float,
        route_state: Mapping[str, object] | None,
        *,
        ambulance_arrived: bool = False,
    ) -> list[dict[str, object]]:
        """Advance coordination and actuation once per simulation step."""
        self._last_now_s = now_s
        previous_modes = {
            agent_id: self._manager.snapshot(agent_id).mode
            for agent_id in self.context.route_agents
        }
        observations = {
            tls_id: self._sensor.tls_signal_observation(tls_id)
            for tls_id in self.context.plans_by_tls
        }
        normalized = self._normalize_route_state(route_state)
        prediction = None
        route_position = -1
        lane_id: str | None = None
        if normalized is not None:
            edge_id, lane_id, lane_position, speed_mps, route_position = normalized
            prediction = self._planner.predict(
                amb_id=self.ambulance_id,
                current_edge=edge_id,
                lane_position_m=lane_position,
                current_speed_mps=speed_mps,
                route_edges=self.context.route_edges,
                edge_lengths_m=self.context.edge_lengths_m,
                speed_limits_mps=self.context.speed_limits_mps,
                controlled_junction_edges=self.context.controlled_junction_edges,
                now_s=now_s,
            )
            if prediction.status == "replan":
                self._record(
                    {
                        "event": "route_replan",
                        "time_s": now_s,
                        "reason": prediction.reason,
                        "current_edge": edge_id,
                    }
                )
            self._current_route_position = route_position

        if prediction is not None and prediction.eta_s:
            self._last_eta_s.update(prediction.eta_s)
            self._dispatch_if_needed(now_s, prediction.eta_s, observations)
            if self._bus is not None:
                self._receive_messages(
                    now_s,
                    prediction.eta_s,
                    prediction.distance_m,
                    observations,
                )
                self._send_eta_updates(now_s, prediction.eta_s)

            self._run_local_detection(
                now_s,
                prediction.eta_s,
                prediction.distance_m,
                observations,
            )

        if ambulance_arrived:
            self._release_after_arrival(now_s)

        for agent_id in self.context.route_agents:
            target = self._active_targets.get(agent_id)
            passed = (
                target is not None and route_position > target.route_index
            )
            held_queue = self._held_queue_for_agent(
                agent_id,
                observations,
                allow_recovery=self._recovery_enabled,
            )
            self._manager.update(
                agent_id,
                now_s,
                held_approach_queue=held_queue,
                ambulance_passed_stop_line=passed,
                held_duration_s=self._actuator.held_duration_for_agent(
                    agent_id,
                    now_s,
                ),
            )

        if prediction is not None:
            self._update_deferred_movement_alerts(
                now_s,
                prediction.eta_s,
                route_position,
                observations,
            )
        self._select_emergency_targets(
            previous_modes,
            route_position,
            self._manager.transition_log[self._manager_log_cursor :],
        )
        if prediction is not None:
            self._update_preemption_gates(
                now_s,
                prediction.eta_s,
                prediction.distance_m,
                observations,
            )
        self._update_actuators(now_s, observations, lane_id)
        self._collect_component_logs()
        return self.drain_events()

    def drain_events(self) -> list[dict[str, object]]:
        """Return newly generated events for the run's JSONL event log."""
        events = self._events
        self._events = []
        return events

    def summary_metrics(self) -> dict[str, object]:
        """Return deterministic emergency, message, and recovery aggregates."""
        recovery_durations = [
            float(event["recovery_duration_s"])
            for event in self._history
            if event["event"] == "mode_recovery_complete"
        ]
        sent = sum(
            event.get("event") == "message_send"
            and event.get("status") == "sent"
            for event in self._history
        )
        dropped = sum(
            event.get("event") == "message_drop" for event in self._history
        )
        holds = self._actuator.hold_times_by_agent()
        return {
            "preempted_junction_count": len(self._actuator.preempted_agents()),
            "mean_hold_time_s_by_agent": {
                agent_id: round(holds.get(agent_id, 0.0), 3)
                for agent_id in sorted(self.context.route_agents)
            },
            "mean_recovery_time_s": (
                round(sum(recovery_durations) / len(recovery_durations), 3)
                if recovery_durations
                else 0.0
            ),
            "messages_sent": int(sent),
            "messages_dropped": int(dropped),
            "mode_state_by_agent": {
                agent_id: self._manager.snapshot(agent_id).mode
                for agent_id in sorted(self.context.route_agents)
            },
        }

    def _dispatch_if_needed(
        self,
        now_s: float,
        eta_s: Mapping[str, float],
        observations: Mapping[str, Any],
    ) -> None:
        if self._dispatched or not self.context.route_agents:
            return
        self._dispatched = True
        if not self._coordination_enabled:
            return
        first_agent = self.context.route_agents[0]
        message = self._new_message(
            message_type="AMBULANCE_ALERT",
            now_s=now_s,
            eta_s=eta_s,
            hop_index=0,
            sender=first_agent,
        )
        self._record(
            {
                "event": "ambulance_alert_dispatched",
                "time_s": now_s,
                "agent_id": first_agent,
                "eta_s": dict(eta_s),
            }
        )
        if self._advance_enabled:
            self._manager.handle_message(
                first_agent,
                message,
                now_s,
                self._lead_time(first_agent, observations),
            )
        else:
            self._pending_alerts[first_agent] = message
        if self._bus is not None:
            self._forward_alert(first_agent, message, eta_s, now_s)

    def _receive_messages(
        self,
        now_s: float,
        eta_s: Mapping[str, float],
        distance_m: Mapping[str, float],
        observations: Mapping[str, Any],
    ) -> None:
        assert self._bus is not None
        for agent_id in self.context.route_agents:
            for message in self._bus.receive(agent_id, now_s):
                if message["type"] == "AMBULANCE_ALERT":
                    self._pending_alerts[agent_id] = message
                    self._forward_alert(agent_id, message, eta_s, now_s)
                    if self._advance_enabled:
                        self._handle_alert(
                            agent_id,
                            message,
                            now_s,
                            observations,
                        )
                elif message["type"] == "ETA_UPDATE":
                    self._manager.handle_message(
                        agent_id,
                        message,
                        now_s,
                        self._lead_time(agent_id, observations),
                    )

            if (
                not self._advance_enabled
                and agent_id in self._pending_alerts
                and distance_m.get(agent_id, math.inf)
                <= self._manager_config.detection_radius_m
            ):
                self._handle_alert(
                    agent_id,
                    self._pending_alerts[agent_id],
                    now_s,
                    observations,
                )

    def _handle_alert(
        self,
        agent_id: str,
        message: Mapping[str, object],
        now_s: float,
        observations: Mapping[str, Any],
    ) -> None:
        movement = self._next_movement(
            agent_id,
            self._current_route_position,
        )
        if (
            movement is not None
            and self._crossing_key(movement) in self._exhausted_crossings
        ):
            return
        self._manager.handle_message(
            agent_id,
            message,
            now_s,
            self._lead_time(agent_id, observations),
        )

    def _forward_alert(
        self,
        receiving_agent: str,
        message: Mapping[str, object],
        eta_s: Mapping[str, float],
        now_s: float,
    ) -> None:
        if self._bus is None:
            return
        try:
            self._bus.forward_alert(
                receiving_agent,
                message,
                eta_s,
                now_s,
            )
        except ValueError as error:
            self._record(
                {
                    "event": "alert_forward_error",
                    "time_s": now_s,
                    "agent_id": receiving_agent,
                    "error": str(error),
                }
            )
            raise

    def _send_eta_updates(
        self,
        now_s: float,
        eta_s: Mapping[str, float],
    ) -> None:
        if not self._dispatched or self._bus is None:
            return
        for route_index, sender in enumerate(self.context.route_agents[:-1]):
            recipient = self.context.route_agents[route_index + 1]
            message = self._new_message(
                message_type="ETA_UPDATE",
                now_s=now_s,
                eta_s=eta_s,
                hop_index=route_index + 1,
                sender=sender,
            )
            self._bus.send(sender, recipient, message, now_s)

    def _run_local_detection(
        self,
        now_s: float,
        eta_s: Mapping[str, float],
        distance_m: Mapping[str, float],
        observations: Mapping[str, Any],
    ) -> None:
        for agent_id in self.context.route_agents:
            distance = distance_m.get(agent_id)
            eta = eta_s.get(agent_id)
            if distance is None or eta is None:
                continue
            movement = self._next_movement(
                agent_id,
                self._current_route_position,
            )
            if (
                movement is not None
                and self._crossing_key(movement) in self._exhausted_crossings
            ):
                continue
            if distance <= self._manager_config.detection_radius_m:
                self._manager.local_detection(
                    agent_id,
                    self.ambulance_id,
                    distance,
                    eta,
                    now_s,
                    self._lead_time(agent_id, observations),
                )

    def _release_after_arrival(self, now_s: float) -> None:
        for agent_id in self.context.route_agents:
            state = self._manager.snapshot(agent_id)
            if state.mode != ModeManager.EMERGENCY or state.active_amb_id is None:
                continue
            self._manager.handle_message(
                agent_id,
                self._new_message(
                    message_type="CANCEL",
                    now_s=now_s,
                    eta_s={},
                    hop_index=self._route_index[agent_id],
                    sender=agent_id,
                ),
                now_s,
            )

    def _select_emergency_targets(
        self,
        previous_modes: Mapping[str, str],
        route_position: int,
        new_transitions: list[Mapping[str, object]] | None = None,
    ) -> None:
        transitions = new_transitions or []
        for agent_id in self.context.route_agents:
            current_mode = self._manager.snapshot(agent_id).mode
            if (
                (
                    previous_modes[agent_id] != ModeManager.EMERGENCY
                    or any(
                        transition["agent"] == agent_id
                        and transition["to"] == ModeManager.EMERGENCY
                        for transition in transitions
                    )
                )
                and current_mode == ModeManager.EMERGENCY
            ):
                movement = self._next_movement(agent_id, route_position)
                if (
                    movement is not None
                    and self._crossing_key(movement)
                    not in self._exhausted_crossings
                ):
                    self._active_targets[agent_id] = movement
                else:
                    self._active_targets.pop(agent_id, None)
            if (
                previous_modes[agent_id] != ModeManager.NORMAL
                and current_mode == ModeManager.NORMAL
            ):
                self._active_targets.pop(agent_id, None)
            if current_mode != ModeManager.EMERGENCY:
                self._preemption_gate_open.discard(agent_id)

    def _update_deferred_movement_alerts(
        self,
        now_s: float,
        eta_s: Mapping[str, float],
        route_position: int,
        observations: Mapping[str, Any],
    ) -> None:
        for agent_id, target in self._active_targets.items():
            if route_position <= target.route_index:
                continue
            movement = self._next_movement(agent_id, route_position)
            eta = eta_s.get(agent_id)
            if (
                movement is None
                or movement.route_index <= target.route_index
                or eta is None
            ):
                continue
            crossing_key = self._crossing_key(movement)
            if crossing_key in self._notified_crossings:
                continue
            deferred = self._deferred_movement_alerts.get(agent_id)
            if deferred is None or deferred[0] != movement.route_index:
                message = self._new_message(
                    message_type="AMBULANCE_ALERT",
                    now_s=now_s,
                    eta_s=eta_s,
                    hop_index=self._route_index[agent_id],
                    sender=agent_id,
                )
                self._deferred_movement_alerts[agent_id] = (
                    movement.route_index,
                    message,
                )
                self._notified_crossings.add(crossing_key)
                self._record(
                    {
                        "event": "route_movement_alert_queued",
                        "time_s": now_s,
                        "agent_id": agent_id,
                        "route_index": movement.route_index,
                        "eta_s": eta,
                    }
                )
            else:
                message = deferred[1]
                message["eta_s"] = {
                    key: max(0.0, float(value))
                    for key, value in eta_s.items()
                    if key in self.context.route_agents
                }
                message["sent_time"] = now_s

        for agent_id, (route_index, message) in tuple(
            self._deferred_movement_alerts.items()
        ):
            if route_position > route_index:
                self._deferred_movement_alerts.pop(agent_id)
                self._record(
                    {
                        "event": "route_movement_alert_expired",
                        "time_s": now_s,
                        "agent_id": agent_id,
                        "route_index": route_index,
                    }
                )
                continue
            if self._manager.snapshot(agent_id).mode == ModeManager.EMERGENCY:
                continue
            self._manager.handle_message(
                agent_id,
                message,
                now_s,
                self._lead_time(agent_id, observations),
            )
            self._deferred_movement_alerts.pop(agent_id)
            self._record(
                {
                    "event": "route_movement_alert_delivered",
                    "time_s": now_s,
                    "agent_id": agent_id,
                    "route_index": route_index,
                    "eta_s": message["eta_s"].get(agent_id),
                }
            )

    def _update_preemption_gates(
        self,
        now_s: float,
        eta_s: Mapping[str, float],
        distance_m: Mapping[str, float],
        observations: Mapping[str, Any],
    ) -> None:
        for agent_id in self.context.route_agents:
            if self._manager.snapshot(agent_id).mode != ModeManager.EMERGENCY:
                continue
            eta = eta_s.get(agent_id)
            lead_time = self._lead_time(agent_id, observations)
            distance = distance_m.get(agent_id, math.inf)
            if (
                eta is not None
                and eta <= lead_time
                and (
                    self._advance_enabled
                    or distance <= self._manager_config.detection_radius_m
                )
                and agent_id not in self._preemption_gate_open
            ):
                self._preemption_gate_open.add(agent_id)
                self._record(
                    {
                        "event": "preemption_eligible",
                        "time_s": now_s,
                        "agent_id": agent_id,
                        "eta_s": eta,
                        "lead_time_s": lead_time,
                    }
                )

    def _update_actuators(
        self,
        now_s: float,
        observations: Mapping[str, Any],
        ambulance_lane_id: str | None,
    ) -> None:
        self._last_now_s = now_s
        for tls_id, plan in self.context.plans_by_tls.items():
            agent_id = plan.agent_id
            state = self._manager.snapshot(agent_id)
            target = self._active_targets.get(agent_id)
            if target is not None and target.tls_id == tls_id:
                target_phases = target.green_phases(
                    plan.phases,
                    ambulance_lane_id
                    if ambulance_lane_id is not None
                    and ambulance_lane_id.startswith(f"{target.from_edge}_")
                    else None,
                )
                target_link_indices = target.link_indices
            else:
                target_phases = frozenset()
                target_link_indices = ()
            observation = observations[tls_id]
            phase_queues = self._actuator.held_queue_by_phase(
                tls_id,
                observation,
            )
            self._actuator.update(
                agent_id=agent_id,
                tls_id=tls_id,
                observation=observation,
                now_s=now_s,
                mode=(
                    state.mode
                    if state.mode != ModeManager.EMERGENCY
                    or agent_id in self._preemption_gate_open
                    else ModeManager.NORMAL
                ),
                target_phases=target_phases,
                target_link_indices=target_link_indices,
                held_queue_by_phase=phase_queues,
                recovery_started_at_s=self._recovery_started_at.get(agent_id),
                allow_recovery=self._recovery_enabled,
            )

    def _held_queue_for_agent(
        self,
        agent_id: str,
        observations: Mapping[str, Any],
        *,
        allow_recovery: bool,
    ) -> int:
        if not allow_recovery:
            return 0
        total = 0
        for tls_id, plan in self.context.plans_by_tls.items():
            if plan.agent_id != agent_id:
                continue
            phase_queues = self._actuator.held_queue_by_phase(
                tls_id,
                observations[tls_id],
            )
            total += sum(phase_queues.values())
        return total

    def _lead_time(
        self,
        agent_id: str,
        observations: Mapping[str, Any],
    ) -> float:
        movement = self._next_movement(
            agent_id,
            self._current_route_position,
        )
        queue_len = 0
        if movement is not None:
            observation = observations[movement.tls_id]
            lanes = {
                lane
                for link_index, candidate_lanes in movement.link_lanes.items()
                for lane in candidate_lanes
                if any(
                    item.link_index == link_index
                    and item.incoming_lane == lane
                    for item in observation.movements
                )
            }
            queue_len = sum(
                observation.lane_halting_counts.get(lane, 0) for lane in lanes
            )
        return self._manager.lead_time_s(queue_len)

    def _next_movement(
        self,
        agent_id: str,
        route_position: int,
    ) -> RouteMovement | None:
        movements = self.context.movements_by_agent.get(agent_id, ())
        return next(
            (
                movement
                for movement in movements
                if movement.route_index >= route_position
            ),
            None,
        )

    @staticmethod
    def _crossing_key(movement: RouteMovement) -> tuple[str, int]:
        return movement.agent_id, movement.route_index

    def _next_same_tls_movement(
        self,
        agent_id: str,
        current_movement: RouteMovement,
    ) -> RouteMovement | None:
        """Return the next movement for *agent_id* that reuses the same TLS.

        Only returns a movement whose crossing key has not been exhausted.
        Returns ``None`` if no such movement exists.
        """
        movements = self.context.movements_by_agent.get(agent_id, ())
        return next(
            (
                m
                for m in movements
                if m.route_index > current_movement.route_index
                and m.tls_id == current_movement.tls_id
                and self._crossing_key(m) not in self._exhausted_crossings
            ),
            None,
        )

    def _normalize_route_state(
        self,
        route_state: Mapping[str, object] | None,
    ) -> tuple[str, str | None, float, float, int] | None:
        if route_state is None:
            return None
        edge_id = str(route_state["edge_id"])
        lane_id = str(route_state["lane_id"])
        lane_position = float(route_state["lane_position_m"])
        speed_mps = float(route_state["speed_mps"])
        route_index = int(route_state.get("route_index", -1))
        if edge_id.startswith(":"):
            route_index = min(max(route_index + 1, 0), len(self.context.route_edges) - 1)
            edge_id = self.context.route_edges[route_index]
            lane_position = 0.0
        elif edge_id in self.context.route_edges:
            route_index = self.context.route_edges.index(edge_id)
        if not math.isfinite(lane_position) or not math.isfinite(speed_mps):
            raise ValueError("ambulance route state contains non-finite values")
        return edge_id, lane_id, lane_position, speed_mps, route_index

    def _new_message(
        self,
        *,
        message_type: str,
        now_s: float,
        eta_s: Mapping[str, float],
        hop_index: int,
        sender: str,
    ) -> dict[str, object]:
        message = {
            "msg_id": f"{self.variant}:{self._message_sequence}",
            "type": message_type,
            "amb_id": self.ambulance_id,
            "route": list(self.context.route_agents),
            "hop_index": hop_index,
            "eta_s": {
                agent_id: max(0.0, float(eta))
                for agent_id, eta in eta_s.items()
                if agent_id in self.context.route_agents
            },
            "sent_time": now_s,
            "sender": sender,
        }
        self._message_sequence += 1
        return message

    def _collect_component_logs(self) -> None:
        while self._manager_log_cursor < len(self._manager.transition_log):
            transition = self._manager.transition_log[self._manager_log_cursor]
            self._manager_log_cursor += 1
            event = {"event": "mode_transition", **transition}
            self._record(event)
            agent_id = str(transition["agent"])
            now_s = float(transition["time"])
            if transition.get("reason") in {
                "max_hold",
                "arrival_timeout",
                "cancel",
                "release",
            }:
                target = self._active_targets.get(agent_id)
                if target is not None:
                    self._exhausted_crossings.add(self._crossing_key(target))
            if transition["to"] == ModeManager.RECOVERY:
                self._recovery_started_at[agent_id] = now_s
                # Check whether a same-TLS recrossing is within threshold.
                # If so, skip RECOVERY: exhaust the current target, arm the
                # next crossing, then immediately drive RECOVERY→NORMAL and
                # queue a fresh alert so the manager re-enters EMERGENCY once
                # the ETA falls within lead time.
                current_target = self._active_targets.get(agent_id)
                if current_target is not None:
                    next_same = self._next_same_tls_movement(
                        agent_id, current_target
                    )
                    eta_to_next = self._last_eta_s.get(agent_id, math.inf)
                    if (
                        next_same is not None
                        and eta_to_next <= _REPEAT_CROSSING_ETA_THRESHOLD_S
                    ):
                        # Exhaust the crossing just finished.
                        self._exhausted_crossings.add(
                            self._crossing_key(current_target)
                        )
                        # Record the skipped-recovery event.
                        self._record(
                            {
                                "event": "repeat_crossing_recovery_skipped",
                                "time_s": now_s,
                                "agent_id": agent_id,
                                "tls_id": next_same.tls_id,
                                "from_route_index": current_target.route_index,
                                "to_route_index": next_same.route_index,
                                "eta_to_next_s": round(eta_to_next, 3),
                            }
                        )
                        # Drive the manager RECOVERY→NORMAL immediately (by
                        # setting held_approach_queue=0, which satisfies the
                        # recovery-complete condition).
                        self._manager.update(
                            agent_id,
                            now_s,
                            held_approach_queue=0,
                        )
                        # Queue a fresh alert for the next crossing so the
                        # manager re-enters EMERGENCY once ETA ≤ lead_time.
                        rearm_message = self._new_message(
                            message_type="AMBULANCE_ALERT",
                            now_s=now_s,
                            eta_s=self._last_eta_s,
                            hop_index=self._route_index[agent_id],
                            sender=agent_id,
                        )
                        lead_time = self._manager.lead_time_s(0)
                        self._manager.handle_message(
                            agent_id,
                            rearm_message,
                            now_s,
                            lead_time_s=lead_time,
                        )
                        # Arm the next target; the preemption gate will
                        # re-open when ETA meets lead_time.
                        self._repeat_crossing_pending[agent_id] = next_same
                        self._active_targets[agent_id] = next_same
                        self._preemption_gate_open.discard(agent_id)
                        self._recovery_started_at.pop(agent_id, None)
                        # The loop continues and will collect the
                        # RECOVERY→NORMAL and (if ETA≤lead_time) the
                        # NORMAL→EMERGENCY transitions next.
                        continue

            elif (
                transition["from"] == ModeManager.RECOVERY
                and transition["to"] == ModeManager.NORMAL
            ):
                started = self._recovery_started_at.pop(agent_id, None)
                if started is not None:
                    self._record(
                        {
                            "event": "mode_recovery_complete",
                            "time_s": now_s,
                            "agent_id": agent_id,
                            "recovery_duration_s": now_s - started,
                        }
                    )
        if self._bus is not None:
            while self._bus_log_cursor < len(self._bus.log):
                event = dict(self._bus.log[self._bus_log_cursor])
                self._bus_log_cursor += 1
                event["event"] = f"message_{event['event']}"
                self._record(event)
        while self._actuator_log_cursor < len(self._actuator.events):
            event = dict(self._actuator.events[self._actuator_log_cursor])
            self._actuator_log_cursor += 1
            self._record(event)

    def _record(self, event: dict[str, object]) -> None:
        self._events.append(event)
        self._history.append(event)

    @staticmethod
    def _load_agent_ids(agents_file: Path) -> set[str]:
        payload = json.loads(agents_file.read_text(encoding="utf-8"))
        return {agent["agent_id"] for agent in payload["agents"]}
