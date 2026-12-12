"""Unit tests for SUMO-independent emergency coordination."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest

from backend.app.messaging import (
    MessageBus,
    MessageBusConfig,
    load_agent_neighbours,
)
from backend.app.mode_manager import ModeManager, ModeManagerConfig
from backend.app.planner import ETAPredictor


AGENT_IDS = {"A1", "A2", "A3"}
NEIGHBOURS = {"A1": {"A2"}, "A2": {"A1", "A3"}, "A3": {"A2"}}


def make_message(
    *,
    msg_id: str = "m1",
    message_type: str = "AMBULANCE_ALERT",
    amb_id: str = "amb1",
    route: list[str] | None = None,
    hop_index: int = 0,
    eta_s: dict[str, float] | None = None,
    sent_time: float = 0.0,
    sender: str = "A1",
) -> dict[str, object]:
    return {
        "msg_id": msg_id,
        "type": message_type,
        "amb_id": amb_id,
        "route": route or ["A2", "A3"],
        "hop_index": hop_index,
        "eta_s": eta_s or {"A2": 2.0, "A3": 8.0},
        "sent_time": sent_time,
        "sender": sender,
    }


def test_bus_validates_schema_and_rejects_non_neighbours():
    bus = MessageBus(NEIGHBOURS)
    invalid = make_message()
    invalid.pop("eta_s")

    with pytest.raises(ValueError, match="fields"):
        bus.send("A1", "A2", invalid, 0)

    with pytest.raises(ValueError, match="non-neighbour"):
        bus.send("A1", "A3", make_message(), 0)
    assert bus.log[-1]["status"] == "rejected"


def test_bus_uses_neighbours_from_whitefield_agents_file():
    root = Path(__file__).resolve().parents[2]
    neighbours = load_agent_neighbours(root / "areas/whitefield/agents.json")
    bus = MessageBus(neighbours)
    sender = next(agent for agent, adjacent in neighbours.items() if adjacent)
    recipient = next(iter(neighbours[sender]))
    message = make_message(route=[recipient], eta_s={recipient: 1.0}, sender=sender)

    assert bus.send(sender, recipient, message, 0.0)
    non_neighbour = next(
        agent
        for agent in neighbours
        if agent != sender and agent not in neighbours[sender]
    )
    with pytest.raises(ValueError, match="non-neighbour"):
        bus.send(
            sender,
            non_neighbour,
            make_message(
                route=[non_neighbour],
                eta_s={non_neighbour: 1.0},
                sender=sender,
            ),
            0.0,
        )


def test_bus_latency_and_forwarding_preserve_hop_order():
    bus = MessageBus(NEIGHBOURS, MessageBusConfig(latency_s=1.0))
    alert = make_message()

    assert bus.send("A1", "A2", alert, 2.0)
    assert bus.receive("A2", 2.99) == []
    received = bus.receive("A2", 3.0)
    assert received == [alert]

    assert bus.forward_alert("A2", received[0], {"A3": 4.0}, 3.0)
    assert bus.receive("A3", 3.99) == []
    forwarded = bus.receive("A3", 4.0)[0]
    assert forwarded["hop_index"] == 1
    assert forwarded["sender"] == "A2"
    assert forwarded["eta_s"]["A3"] == 4.0
    assert [entry["event"] for entry in bus.log].count("send") == 2
    assert [entry["event"] for entry in bus.log].count("receive") == 2


def test_bus_loss_is_deterministic_for_the_same_seed():
    def outcomes(seed: int) -> list[tuple[str, str]]:
        bus = MessageBus(
            NEIGHBOURS,
            MessageBusConfig(loss_probability=0.5, seed=seed),
        )
        for index in range(20):
            message = make_message(msg_id=f"m{index}")
            bus.send("A1", "A2", message, float(index))
        return [
            (str(entry["event"]), str(entry.get("msg_id")))
            for entry in bus.log
            if entry["event"] == "drop"
        ]

    assert outcomes(44) == outcomes(44)
    assert outcomes(44) != outcomes(45)


def test_eta_decreases_as_ambulance_approaches_and_detects_deviation():
    predictor = ETAPredictor()
    kwargs = {
        "amb_id": "amb1",
        "current_edge": "e1",
        "current_speed_mps": 10.0,
        "route_edges": ["e1", "e2"],
        "edge_lengths_m": {"e1": 100.0, "e2": 100.0},
        "speed_limits_mps": {"e1": 12.0, "e2": 8.0},
        "controlled_junction_edges": {"A2": "e2"},
    }

    estimates = [
        predictor.predict(lane_position_m=position, **kwargs).eta_s["A2"]
        for position in (0.0, 20.0, 40.0)
    ]
    assert estimates[0] > estimates[1] > estimates[2]

    deviated = predictor.predict(
        **{**kwargs, "current_edge": "outside"},
        lane_position_m=0.0,
    )
    assert deviated.status == "replan"


def test_eta_large_change_requests_replan_and_lead_time_is_bounded():
    predictor = ETAPredictor()
    prediction = {
        "amb_id": "amb1",
        "current_edge": "e1",
        "lane_position_m": 0.0,
        "current_speed_mps": 10.0,
        "route_edges": ["e1", "e2"],
        "edge_lengths_m": {"e1": 300.0, "e2": 300.0},
        "speed_limits_mps": {"e1": 10.0, "e2": 10.0},
        "controlled_junction_edges": {"A2": "e2"},
    }
    predictor.predict(**prediction)
    changed = predictor.predict(**{**prediction, "current_speed_mps": 5.0})
    assert changed.status == "replan"

    assert predictor.lead_time_s(0) == 11.0
    assert predictor.lead_time_s(100) == 60.0


def test_mode_alert_duplicate_cancel_and_recovery_transitions():
    manager = ModeManager(AGENT_IDS)
    alert = make_message()

    state = manager.handle_message("A2", alert, now_s=0.0, lead_time_s=3.0)
    assert state.mode == manager.EMERGENCY
    manager.handle_message("A2", deepcopy(alert), now_s=0.1, lead_time_s=3.0)
    assert len(manager.transition_log) == 1

    cancel = make_message(
        msg_id="cancel1",
        message_type="CANCEL",
        sent_time=1.0,
        eta_s={},
    )
    state = manager.handle_message("A2", cancel, now_s=1.0)
    assert state.mode == manager.RECOVERY
    assert manager.transition_log[-1]["reason"] == "cancel"
    assert manager.update("A2", 2.0, held_approach_queue=3).mode == manager.NORMAL
    assert [entry["to"] for entry in manager.transition_log] == [
        manager.EMERGENCY,
        manager.RECOVERY,
        manager.NORMAL,
    ]


def test_mode_timeout_max_hold_and_passed_stop_line():
    timeout_manager = ModeManager(
        AGENT_IDS,
        ModeManagerConfig(max_hold_s=100.0, timeout_after_eta_s=5.0),
    )
    timeout_manager.handle_message(
        "A2",
        make_message(eta_s={"A2": 1.0}),
        now_s=0.0,
        lead_time_s=2.0,
    )
    timed_out = timeout_manager.update("A2", 6.0, held_approach_queue=10)
    assert timed_out.mode == timeout_manager.RECOVERY
    assert timeout_manager.transition_log[-1]["reason"] == "arrival_timeout"

    hold_manager = ModeManager(AGENT_IDS)
    hold_manager.handle_message(
        "A2",
        make_message(eta_s={"A2": 0.0}),
        now_s=0.0,
        lead_time_s=1.0,
    )
    held = hold_manager.update("A2", 40.0, held_approach_queue=10)
    assert held.mode == hold_manager.RECOVERY
    assert hold_manager.transition_log[-1]["reason"] == "max_hold"

    passed_manager = ModeManager(AGENT_IDS)
    passed_manager.local_detection("A2", "amb2", 20.0, 3.0, 0.0, 5.0)
    assert passed_manager.update(
        "A2",
        3.0,
        held_approach_queue=8,
        ambulance_passed_stop_line=True,
    ).mode == passed_manager.EMERGENCY
    assert passed_manager.update("A2", 6.0, held_approach_queue=8).mode == (
        passed_manager.RECOVERY
    )
    assert passed_manager.transition_log[-1]["reason"] == "ambulance_passed_stop_line"


def test_recovery_ends_after_its_maximum_duration():
    manager = ModeManager(AGENT_IDS)
    manager.local_detection("A2", "amb1", 10.0, 1.0, 0.0, 5.0)
    manager.handle_message(
        "A2",
        make_message(
            msg_id="cancel-recovery",
            message_type="CANCEL",
            eta_s={},
            sent_time=1.0,
        ),
        now_s=1.0,
    )

    assert manager.update("A2", 91.0, held_approach_queue=4).mode == manager.NORMAL
    assert manager.transition_log[-1]["reason"] == "recovery_complete"


def test_mode_queues_overlapping_alerts_and_ignores_out_of_order_updates():
    manager = ModeManager(AGENT_IDS)
    manager.handle_message(
        "A2",
        make_message(amb_id="first", eta_s={"A2": 1.0}, sent_time=10.0),
        now_s=10.0,
        lead_time_s=2.0,
    )
    manager.handle_message(
        "A2",
        make_message(
            msg_id="second",
            amb_id="second",
            eta_s={"A2": 5.0},
            sent_time=11.0,
        ),
        now_s=11.0,
        lead_time_s=2.0,
    )
    manager.handle_message(
        "A2",
        make_message(
            msg_id="third",
            amb_id="third",
            eta_s={"A2": 3.0},
            sent_time=12.0,
        ),
        now_s=12.0,
        lead_time_s=2.0,
    )
    assert manager.snapshot("A2").active_amb_id == "first"
    assert manager.snapshot("A2").queued_amb_ids == ("third", "second")

    stale_update = make_message(
        msg_id="stale",
        message_type="ETA_UPDATE",
        amb_id="second",
        eta_s={"A2": 0.0},
        sent_time=9.0,
    )
    manager.handle_message("A2", stale_update, now_s=13.0)
    assert manager.snapshot("A2").queued_amb_ids == ("third", "second")

    manager.handle_message(
        "A2",
        make_message(
            msg_id="cancel-first",
            message_type="CANCEL",
            amb_id="first",
            eta_s={},
            sent_time=13.0,
        ),
        now_s=13.0,
    )
    manager.update("A2", 14.0, held_approach_queue=0)
    assert manager.snapshot("A2").active_amb_id == "third"


def test_local_detection_radius_and_lead_time_bounds():
    manager = ModeManager(AGENT_IDS)
    assert manager.local_detection("A2", "far", 151.0, 1.0, 0.0, 5.0).mode == (
        manager.NORMAL
    )
    assert manager.local_detection("A2", "near", 150.0, 100.0, 1.0, 5.0).mode == (
        manager.EMERGENCY
    )
    assert manager.lead_time_s(0) == 11.0
    assert manager.lead_time_s(100) == 60.0
