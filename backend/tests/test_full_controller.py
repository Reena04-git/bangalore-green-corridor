"""Safety-focused tests for route-aware emergency signal actuation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.src.runner import run_simulation
from backend.app.full_controller import FullEmergencyController
from backend.app.interfaces import (
    SignalMovement,
    SignalPhase,
    TLSSignalObservation,
)
from backend.app.mode_manager import ModeManager
from backend.app.route_signal_mapping import (
    SafeSignalActuator,
    build_route_signal_context,
)


ROOT = Path(__file__).resolve().parents[2]
NETWORK_FILE = ROOT / "areas/whitefield/whitefield_v3.net.xml"
AGENTS_FILE = ROOT / "areas/whitefield/agents.json"
ROUTES_FILE = ROOT / "areas/whitefield/ambulance_routes.json"


class RecordingSignalController:
    """Record signal-controller interface calls with the current phase."""

    def __init__(self) -> None:
        self.current_phase = {"tls": 0}
        self.remaining = {"tls": 10.0}
        self.program_ids = {"tls": "0"}
        self.phase_duration_calls: list[tuple[str, int, float]] = []
        self.phase_calls: list[tuple[str, int]] = []
        self.signal_state_calls: list[tuple[str, str]] = []
        self.program_calls: list[tuple[str, str]] = []

    def set_phase(self, tls_id: str, phase_index: int) -> None:
        self.phase_calls.append((tls_id, phase_index))
        self.current_phase[tls_id] = phase_index

    def get_phase(self, tls_id: str) -> int:
        return self.current_phase.get(tls_id, 0)

    def remaining_phase_duration(self, tls_id: str) -> float:
        return self.remaining.get(tls_id, 0.0)

    def set_phase_duration(self, tls_id: str, duration_s: float) -> None:
        self.phase_duration_calls.append(
            (tls_id, self.current_phase.get(tls_id, 0), duration_s)
        )
        self.remaining[tls_id] = duration_s

    def set_signal_state(self, tls_id: str, state: str) -> None:
        self.signal_state_calls.append((tls_id, state))
        self.program_ids[tls_id] = "online"

    def set_program(self, tls_id: str, program_id: str) -> None:
        self.program_calls.append((tls_id, program_id))
        self.program_ids[tls_id] = program_id


def observation(
    phases: tuple[SignalPhase, ...],
    phase_index: int,
    remaining_s: float,
    queue: int = 0,
) -> TLSSignalObservation:
    return TLSSignalObservation(
        phase_index=phase_index,
        phase_remaining_s=remaining_s,
        phases=phases,
        movements=(
            SignalMovement(0, "in0", "out0"),
            SignalMovement(1, "in1", "out1"),
        ),
        lane_halting_counts={"in0": queue, "in1": queue},
        lane_capacities={"in0": 10.0, "in1": 10.0},
        program_id="0",
    )


def test_route_mapping_finds_only_route_tls_links_and_static_green_phases():
    route = json.loads(ROUTES_FILE.read_text(encoding="utf-8"))["routes"][0]
    context = build_route_signal_context(
        NETWORK_FILE,
        AGENTS_FILE,
        tuple(route["route_edges"]),
    )

    assert context.route_agents == tuple(route["ordered_agents"])
    assert len(context.plans_by_tls) == 4
    for plan in context.plans_by_tls.values():
        assert plan.movements
        assert all(
            movement.green_phases(plan.phases)
            for movement in plan.movements
        )


def test_emergency_waits_for_programmed_green_and_never_switches_phases():
    phases = (
        SignalPhase(0, "Grrr", 10.0),
        SignalPhase(1, "yrrr", 3.0),
        SignalPhase(2, "rrrr", 2.0),
        SignalPhase(3, "rGrr", 10.0),
        SignalPhase(4, "ryrr", 3.0),
        SignalPhase(5, "rrrr", 2.0),
    )
    controller = RecordingSignalController()
    actuator = SafeSignalActuator(controller)
    target_phases = frozenset({3})

    controller.current_phase["tls"] = 0
    actuator.update(
        agent_id="A1",
        tls_id="tls",
        observation=observation(phases, 0, 10.0),
        now_s=0.0,
        mode=ModeManager.EMERGENCY,
        target_phases=target_phases,
        target_link_indices=(1,),
        held_queue_by_phase={},
        recovery_started_at_s=None,
    )
    controller.current_phase["tls"] = 1
    actuator.update(
        agent_id="A1",
        tls_id="tls",
        observation=observation(phases, 1, 3.0),
        now_s=10.0,
        mode=ModeManager.EMERGENCY,
        target_phases=target_phases,
        target_link_indices=(1,),
        held_queue_by_phase={},
        recovery_started_at_s=None,
    )
    controller.current_phase["tls"] = 2
    actuator.update(
        agent_id="A1",
        tls_id="tls",
        observation=observation(phases, 2, 2.0),
        now_s=13.0,
        mode=ModeManager.EMERGENCY,
        target_phases=target_phases,
        target_link_indices=(1,),
        held_queue_by_phase={},
        recovery_started_at_s=None,
    )

    assert controller.phase_duration_calls == []
    assert controller.phase_calls == []

    controller.current_phase["tls"] = 3
    actuator.update(
        agent_id="A1",
        tls_id="tls",
        observation=observation(phases, 3, 10.0),
        now_s=15.0,
        mode=ModeManager.EMERGENCY,
        target_phases=target_phases,
        target_link_indices=(1,),
        held_queue_by_phase={},
        recovery_started_at_s=None,
    )
    assert controller.phase_duration_calls == [("tls", 3, 40.0)]

    controller.remaining["tls"] = 38.0
    actuator.update(
        agent_id="A1",
        tls_id="tls",
        observation=observation(phases, 3, 38.0),
        now_s=17.0,
        mode=ModeManager.RECOVERY,
        target_phases=target_phases,
        target_link_indices=(1,),
        held_queue_by_phase={},
        recovery_started_at_s=17.0,
    )
    assert controller.phase_duration_calls[-1] == ("tls", 3, 8.0)
    assert controller.phase_calls == []
    assert all(phase_index in {3} for _, phase_index, _ in controller.phase_duration_calls)


def test_recovery_extends_held_green_and_never_shortens_clearance():
    phases = (
        SignalPhase(0, "Grrr", 10.0),
        SignalPhase(1, "yrrr", 3.0),
        SignalPhase(2, "rrrr", 2.0),
        SignalPhase(3, "rGrr", 10.0),
        SignalPhase(4, "ryrr", 3.0),
        SignalPhase(5, "rrrr", 2.0),
    )
    controller = RecordingSignalController()
    actuator = SafeSignalActuator(controller)
    controller.current_phase["tls"] = 0
    actuator.update(
        agent_id="A1",
        tls_id="tls",
        observation=observation(phases, 0, 10.0),
        now_s=0.0,
        mode=ModeManager.EMERGENCY,
        target_phases=frozenset({0}),
        target_link_indices=(0,),
        held_queue_by_phase={},
        recovery_started_at_s=None,
    )

    controller.remaining["tls"] = 30.0
    actuator.update(
        agent_id="A1",
        tls_id="tls",
        observation=observation(phases, 0, 30.0),
        now_s=10.0,
        mode=ModeManager.RECOVERY,
        target_phases=frozenset({0}),
        target_link_indices=(0,),
        held_queue_by_phase={3: 8},
        recovery_started_at_s=10.0,
    )
    for phase_index, now_s, remaining_s in ((1, 11.0, 3.0), (2, 14.0, 2.0)):
        controller.current_phase["tls"] = phase_index
        actuator.update(
            agent_id="A1",
            tls_id="tls",
            observation=observation(phases, phase_index, remaining_s),
            now_s=now_s,
            mode=ModeManager.RECOVERY,
            target_phases=frozenset({0}),
            target_link_indices=(0,),
            held_queue_by_phase={3: 8},
            recovery_started_at_s=10.0,
        )

    controller.current_phase["tls"] = 3
    actuator.update(
        agent_id="A1",
        tls_id="tls",
        observation=observation(phases, 3, 10.0, queue=8),
        now_s=16.0,
        mode=ModeManager.RECOVERY,
        target_phases=frozenset({0}),
        target_link_indices=(0,),
        held_queue_by_phase={3: 8},
        recovery_started_at_s=10.0,
    )
    assert controller.phase_duration_calls[-1] == ("tls", 3, 84.0)

    controller.remaining["tls"] = 83.0
    actuator.update(
        agent_id="A1",
        tls_id="tls",
        observation=observation(phases, 3, 83.0, queue=2),
        now_s=17.0,
        mode=ModeManager.NORMAL,
        target_phases=frozenset({0}),
        target_link_indices=(0,),
        held_queue_by_phase={3: 2},
        recovery_started_at_s=10.0,
    )
    assert controller.phase_duration_calls[-1] == ("tls", 3, 9.0)
    assert controller.phase_calls == []
    assert all(
        phase_index in {0, 3}
        for _, phase_index, _ in controller.phase_duration_calls
    )


class RouteSensorStub:
    """Supply static program observations and a fixed ambulance snapshot."""

    def __init__(self, context):
        self.context = context

    def tls_signal_observation(self, tls_id: str) -> TLSSignalObservation:
        plan = self.context.plans_by_tls[tls_id]
        movements = []
        queues = {}
        capacities = {}
        for route_movement in plan.movements:
            for link_index, lane_ids in route_movement.link_lanes.items():
                for lane_id in lane_ids:
                    movements.append(
                        SignalMovement(
                            link_index,
                            lane_id,
                            f"{route_movement.to_edge}_0",
                        )
                    )
                    queues[lane_id] = 0
                    capacities[lane_id] = 10.0
        return TLSSignalObservation(
            phase_index=0,
            phase_remaining_s=plan.phases[0].duration_s,
            phases=plan.phases,
            movements=tuple(movements),
            lane_halting_counts=queues,
            lane_capacities=capacities,
            program_id="0",
        )


def test_recovery_reentry_retargets_the_next_route_movement():
    route = json.loads(ROUTES_FILE.read_text(encoding="utf-8"))["routes"][0]
    context = build_route_signal_context(
        NETWORK_FILE,
        AGENTS_FILE,
        tuple(route["route_edges"]),
    )
    coordinator = FullEmergencyController(
        variant="full",
        seed=1,
        ambulance_id="ambulance",
        route_edges=context.route_edges,
        network_file=NETWORK_FILE,
        agents_file=AGENTS_FILE,
        sensor=RouteSensorStub(context),
        signal_controller=RecordingSignalController(),
    )
    first, second = context.movements_by_agent["A07"]
    assert first.route_index == 52
    assert second.route_index == 70
    coordinator._active_targets["A07"] = first
    coordinator._manager.local_detection("A07", "first", 10.0, 2.0, 0.0, 10.0)
    cancel = {
        "msg_id": "cancel-first",
        "type": "CANCEL",
        "amb_id": "first",
        "route": list(context.route_agents),
        "hop_index": context.route_agents.index("A07"),
        "eta_s": {},
        "sent_time": 0.1,
        "sender": "A07",
    }
    coordinator._manager.handle_message("A07", cancel, 0.1)
    coordinator._manager.handle_message(
        "A07",
        {
            "msg_id": "alert-second",
            "type": "AMBULANCE_ALERT",
            "amb_id": "second",
            "route": list(context.route_agents),
            "hop_index": context.route_agents.index("A07"),
            "eta_s": {"A07": 0.0},
            "sent_time": 0.2,
            "sender": "A07",
        },
        0.2,
        lead_time_s=10.0,
    )
    previous_modes = {
        agent_id: coordinator._manager.snapshot(agent_id).mode
        for agent_id in context.route_agents
    }

    coordinator._manager.update("A07", 1.0, held_approach_queue=0)
    coordinator._select_emergency_targets(previous_modes, route_position=70)

    assert coordinator._manager.snapshot("A07").mode == ModeManager.EMERGENCY
    assert [transition["to"] for transition in coordinator._manager.transition_log[-3:]] == [
        ModeManager.RECOVERY,
        ModeManager.NORMAL,
        ModeManager.EMERGENCY,
    ]
    assert coordinator._active_targets["A07"] == second


def test_future_same_agent_movement_alert_is_queued_only_once():
    route = json.loads(ROUTES_FILE.read_text(encoding="utf-8"))["routes"][0]
    context = build_route_signal_context(
        NETWORK_FILE,
        AGENTS_FILE,
        tuple(route["route_edges"]),
    )
    coordinator = FullEmergencyController(
        variant="full",
        seed=1,
        ambulance_id="ambulance",
        route_edges=context.route_edges,
        network_file=NETWORK_FILE,
        agents_file=AGENTS_FILE,
        sensor=RouteSensorStub(context),
        signal_controller=RecordingSignalController(),
    )
    first, second = context.movements_by_agent["A07"]
    coordinator._active_targets["A07"] = first
    coordinator._manager.local_detection("A07", "ambulance", 10.0, 2.0, 0.0, 10.0)
    cancel = {
        "msg_id": "cancel-first",
        "type": "CANCEL",
        "amb_id": "ambulance",
        "route": list(context.route_agents),
        "hop_index": context.route_agents.index("A07"),
        "eta_s": {},
        "sent_time": 0.1,
        "sender": "A07",
    }
    coordinator._manager.handle_message("A07", cancel, 0.1)
    observations = {
        tls_id: coordinator._sensor.tls_signal_observation(tls_id)
        for tls_id in context.plans_by_tls
    }

    for now_s, eta in ((1.0, 20.0), (2.0, 19.0)):
        coordinator._update_deferred_movement_alerts(
            now_s,
            {"A07": eta},
            route_position=first.route_index + 1,
            observations=observations,
        )

    event_names = [event["event"] for event in coordinator._history]
    assert event_names.count("route_movement_alert_queued") == 1
    assert event_names.count("route_movement_alert_delivered") == 1
    assert coordinator._manager.snapshot("A07").queued_amb_ids == ("ambulance",)
    assert second.route_index == 70


def test_local_detection_does_not_preempt_before_eta_lead_time():
    route = json.loads(ROUTES_FILE.read_text(encoding="utf-8"))["routes"][0]
    context = build_route_signal_context(
        NETWORK_FILE,
        AGENTS_FILE,
        tuple(route["route_edges"]),
    )
    movement = context.movements_by_agent["A04"][0]
    upstream_index = next(
        index
        for index in range(movement.route_index - 1, -1, -1)
        if context.edge_lengths_m[context.route_edges[index]] >= 35.0
    )
    upstream_edge = context.route_edges[upstream_index]
    upstream_edge_length = context.edge_lengths_m[upstream_edge]
    upstream_lane = f"{upstream_edge}_0"
    controller = RecordingSignalController()
    coordinator = FullEmergencyController(
        variant="full_no_coordination",
        seed=1,
        ambulance_id="ambulance",
        route_edges=context.route_edges,
        network_file=NETWORK_FILE,
        agents_file=AGENTS_FILE,
        sensor=RouteSensorStub(context),
        signal_controller=controller,
    )

    first = coordinator.update(
        1.0,
        {
            "edge_id": upstream_edge,
            "lane_id": upstream_lane,
            "lane_position_m": upstream_edge_length - 35.0,
            "speed_mps": 5.0,
            "route_index": upstream_index,
        },
    )
    assert not any(event["event"] == "preemption_start" for event in first)
    assert controller.phase_duration_calls == []

    second = coordinator.update(
        2.0,
        {
            "edge_id": upstream_edge,
            "lane_id": upstream_lane,
            "lane_position_m": upstream_edge_length - 1.0,
            "speed_mps": 5.0,
            "route_index": upstream_index,
        },
    )
    eligible_index = next(
        index for index, event in enumerate(second)
        if event["event"] == "preemption_eligible"
    )
    preemption_index = next(
        index for index, event in enumerate(second)
        if event["event"] == "preemption_start"
    )
    assert eligible_index < preemption_index
    assert second[eligible_index]["eta_s"] <= second[eligible_index]["lead_time_s"]


def test_no_advance_variant_waits_until_detection_radius():
    route = json.loads(ROUTES_FILE.read_text(encoding="utf-8"))["routes"][0]
    context = build_route_signal_context(
        NETWORK_FILE,
        AGENTS_FILE,
        tuple(route["route_edges"]),
    )
    coordinator = FullEmergencyController(
        variant="full_no_advance",
        seed=1,
        ambulance_id="ambulance",
        route_edges=context.route_edges,
        network_file=NETWORK_FILE,
        agents_file=AGENTS_FILE,
        sensor=RouteSensorStub(context),
        signal_controller=RecordingSignalController(),
    )
    observations = {
        tls_id: coordinator._sensor.tls_signal_observation(tls_id)
        for tls_id in context.plans_by_tls
    }
    coordinator._manager.handle_message(
        "A04",
        {
            "msg_id": "early-alert",
            "type": "AMBULANCE_ALERT",
            "amb_id": "ambulance",
            "route": list(context.route_agents),
            "hop_index": 0,
            "eta_s": {"A04": 8.0},
            "sent_time": 1.0,
            "sender": "A04",
        },
        1.0,
        lead_time_s=10.0,
    )

    coordinator._update_preemption_gates(
        1.0,
        {"A04": 8.0},
        {"A04": 200.0},
        observations,
    )
    assert "A04" not in coordinator._preemption_gate_open

    coordinator._update_preemption_gates(
        2.0,
        {"A04": 8.0},
        {"A04": 150.0},
        observations,
    )
    assert "A04" in coordinator._preemption_gate_open


def test_lost_alert_uses_local_detection_and_arrival_recovers_all_agents():
    route = json.loads(ROUTES_FILE.read_text(encoding="utf-8"))["routes"][0]
    context = build_route_signal_context(
        NETWORK_FILE,
        AGENTS_FILE,
        tuple(route["route_edges"]),
    )
    controller = RecordingSignalController()
    sensor = RouteSensorStub(context)
    first_movement = context.movements_by_agent["A04"][0]
    edge_length = context.edge_lengths_m[first_movement.from_edge]
    lane_id = first_movement.link_lanes[first_movement.link_indices[0]][0]
    route_position = first_movement.route_index
    coordinator = FullEmergencyController(
        variant="full_loss100",
        seed=1,
        ambulance_id="ambulance",
        route_edges=context.route_edges,
        network_file=NETWORK_FILE,
        agents_file=AGENTS_FILE,
        sensor=sensor,
        signal_controller=controller,
    )

    events = coordinator.update(
        1.0,
        {
            "edge_id": first_movement.from_edge,
            "lane_id": lane_id,
            "lane_position_m": max(0.0, edge_length - 50.0),
            "speed_mps": 10.0,
            "route_index": route_position,
        },
    )
    assert any(event["event"] == "message_drop" for event in events)
    assert any(
        event["event"] == "preemption_start" and event["agent_id"] == "A04"
        for event in events
    )
    assert coordinator.summary_metrics()["messages_dropped"] > 0

    coordinator.update(2.0, None, ambulance_arrived=True)
    assert set(coordinator.summary_metrics()["mode_state_by_agent"].values()) == {
        ModeManager.NORMAL
    }


def _make_coordinator(variant: str = "full") -> tuple[FullEmergencyController, RecordingSignalController]:
    """Return a coordinator and its recording controller for route 1."""
    route = json.loads(ROUTES_FILE.read_text(encoding="utf-8"))["routes"][0]
    context = build_route_signal_context(
        NETWORK_FILE,
        AGENTS_FILE,
        tuple(route["route_edges"]),
    )
    ctrl = RecordingSignalController()
    coordinator = FullEmergencyController(
        variant=variant,
        seed=1,
        ambulance_id="ambulance",
        route_edges=context.route_edges,
        network_file=NETWORK_FILE,
        agents_file=AGENTS_FILE,
        sensor=RouteSensorStub(context),
        signal_controller=ctrl,
    )
    return coordinator, ctrl


def _a07_movements(coordinator: FullEmergencyController) -> tuple:
    """Return (first, second) RouteMovements for A07 on route 1."""
    return tuple(coordinator.context.movements_by_agent["A07"])


def _simulate_pass(
    coordinator: FullEmergencyController,
    movement,
    now_s: float,
    eta_to_agent: float,
    speed_mps: float = 10.0,
) -> list[dict]:
    """Feed one route-state update that places the ambulance approaching movement."""
    edge_length = coordinator.context.edge_lengths_m[movement.from_edge]
    distance_remaining = max(1.0, eta_to_agent * speed_mps)
    lane_pos = max(0.0, edge_length - distance_remaining)
    lane_id = movement.link_lanes[movement.link_indices[0]][0]
    return coordinator.update(
        now_s,
        {
            "edge_id": movement.from_edge,
            "lane_id": lane_id,
            "lane_position_m": lane_pos,
            "speed_mps": speed_mps,
            "route_index": movement.route_index,
        },
    )


def test_repeated_crossing_within_threshold_skips_recovery():
    """When the second A07 crossing ETA is ≤120 s, RECOVERY is skipped.

    After the skip the manager must not be in RECOVERY.  It may be NORMAL
    (with a queued alert) or EMERGENCY if ETA already falls within lead_time.
    """
    coordinator, _ = _make_coordinator()
    first, second = _a07_movements(coordinator)
    assert first.route_index == 52
    assert second.route_index == 70

    coordinator._manager.local_detection("A07", "ambulance", 10.0, 5.0, 0.0, 11.0)
    coordinator._active_targets["A07"] = first
    coordinator._last_eta_s["A07"] = 60.0

    # Flag as passed at t=1; drive past passed_stop_line_clearance_s (3 s)
    # at t=4 so the manager actually transitions EMERGENCY→RECOVERY.
    coordinator._manager.update(
        "A07", 1.0, held_approach_queue=0, ambulance_passed_stop_line=True
    )
    coordinator._manager.update("A07", 4.0, held_approach_queue=0)
    coordinator._collect_component_logs()

    snapshot = coordinator._manager.snapshot("A07")
    assert snapshot.mode != ModeManager.RECOVERY, (
        f"Expected NORMAL or EMERGENCY after skip, got {snapshot.mode}"
    )
    assert coordinator._active_targets.get("A07") == second

    skip_events = [
        e for e in coordinator._history
        if e["event"] == "repeat_crossing_recovery_skipped"
    ]
    assert len(skip_events) == 1
    assert skip_events[0]["agent_id"] == "A07"
    assert skip_events[0]["from_route_index"] == 52
    assert skip_events[0]["to_route_index"] == 70

    recovery_to_normal = [
        t for t in coordinator._manager.transition_log
        if t["agent"] == "A07"
        and t["from"] == ModeManager.RECOVERY
        and t["to"] == ModeManager.NORMAL
    ]
    assert all(t.get("reason") == "recovery_complete" for t in recovery_to_normal)


def test_repeated_crossing_beyond_threshold_runs_normal_recovery():
    """When the second A07 crossing ETA is >120 s, recovery runs as normal."""
    coordinator, _ = _make_coordinator()
    first, _ = _a07_movements(coordinator)

    coordinator._manager.local_detection("A07", "ambulance", 10.0, 5.0, 0.0, 11.0)
    coordinator._active_targets["A07"] = first
    coordinator._last_eta_s["A07"] = 200.0

    coordinator._manager.update(
        "A07", 1.0, held_approach_queue=0, ambulance_passed_stop_line=True
    )
    # Drive past clearance window to trigger EMERGENCY→RECOVERY.
    # Use held_approach_queue > recovery_queue_threshold (3) to keep it in RECOVERY.
    coordinator._manager.update("A07", 4.0, held_approach_queue=5)
    coordinator._collect_component_logs()

    assert coordinator._manager.snapshot("A07").mode == ModeManager.RECOVERY

    skip_events = [
        e for e in coordinator._history
        if e["event"] == "repeat_crossing_recovery_skipped"
    ]
    assert len(skip_events) == 0


def test_repeated_crossing_second_crossing_uses_safe_clearance():
    """After re-arming for the second A07 crossing, _active_targets points at
    the second movement with link indices 9 and 10, not 2 and 3 from the first.
    """
    coordinator, ctrl = _make_coordinator()
    first, second = _a07_movements(coordinator)

    coordinator._manager.local_detection("A07", "ambulance", 10.0, 5.0, 0.0, 11.0)
    coordinator._active_targets["A07"] = first
    coordinator._last_eta_s["A07"] = 60.0

    coordinator._manager.update(
        "A07", 1.0, held_approach_queue=0, ambulance_passed_stop_line=True
    )
    coordinator._manager.update("A07", 4.0, held_approach_queue=0)
    coordinator._collect_component_logs()

    assert coordinator._active_targets.get("A07") == second
    assert set(second.link_indices) == {9, 10}


def test_a08_repeated_crossing_adjacent_indices_skips_recovery():
    """A08 has two consecutive movements on the same TLS (indices 82, 83).
    Both are always within 120 s, so recovery is skipped.
    """
    coordinator, _ = _make_coordinator()
    a08_movements = coordinator.context.movements_by_agent.get("A08", ())
    assert len(a08_movements) == 2, "A08 expected to have 2 movements on route 1"
    first_a08, second_a08 = a08_movements
    assert first_a08.tls_id == second_a08.tls_id

    coordinator._manager.local_detection("A08", "ambulance", 10.0, 5.0, 0.0, 11.0)
    coordinator._active_targets["A08"] = first_a08
    coordinator._last_eta_s["A08"] = 20.0

    coordinator._manager.update(
        "A08", 1.0, held_approach_queue=0, ambulance_passed_stop_line=True
    )
    coordinator._manager.update("A08", 4.0, held_approach_queue=0)
    coordinator._collect_component_logs()

    assert coordinator._manager.snapshot("A08").mode != ModeManager.RECOVERY
    assert coordinator._active_targets.get("A08") == second_a08

    skip_events = [
        e for e in coordinator._history
        if e["event"] == "repeat_crossing_recovery_skipped"
        and e["agent_id"] == "A08"
    ]
    assert len(skip_events) == 1


@pytest.mark.slow
def test_full_simulation_is_deterministic_safe_and_idle_matches_fixed():
    first = run_simulation(
        scenario="offpeak",
        seed=1,
        controller="full",
        route_id=1,
        ambulance=True,
    )
    second = run_simulation(
        scenario="offpeak",
        seed=1,
        controller="full",
        route_id=1,
        ambulance=True,
    )
    assert first == second
    assert first["ambulance_red_entries"] == 0
    assert set(first["mode_state_by_agent"].values()) == {ModeManager.NORMAL}

    fixed_idle = run_simulation(
        scenario="offpeak",
        seed=1,
        controller="fixed",
        ambulance=False,
    )
    full_idle = run_simulation(
        scenario="offpeak",
        seed=1,
        controller="full",
        ambulance=False,
    )
    identical_metrics = (
        "vehicles_planned",
        "vehicles_inserted",
        "vehicles_completed",
        "vehicles_unfinished",
        "vehicles_not_inserted",
        "mean_time_loss_s",
        "mean_trip_length_m",
        "mean_trip_duration_s",
        "trip_metrics_by_vehicle_type",
        "civilian_mean_time_loss_s",
        "civilian_mean_waiting_time_s",
        "queue_length_by_agent",
    )
    assert {key: fixed_idle[key] for key in identical_metrics} == {
        key: full_idle[key] for key in identical_metrics
    }
