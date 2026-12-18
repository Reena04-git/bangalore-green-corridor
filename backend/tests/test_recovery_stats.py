"""Tests for replay recovery-transition accounting."""

from analysis.recovery_stats import pair_recovery_events


def test_one_completed_recovery() -> None:
    events = [
        {"t": 10.0, "agent": "A1", "from_mode": "EMERGENCY", "to_mode": "RECOVERY"},
        {"t": 25.0, "agent": "A1", "from_mode": "RECOVERY", "to_mode": "NORMAL"},
    ]

    completed, incomplete = pair_recovery_events(events, replay_id="replay-1")

    assert completed == [{"agent": "A1", "duration_s": 15.0}]
    assert incomplete == {}


def test_one_incomplete_recovery() -> None:
    events = [
        {"t": 10.0, "agent": "A1", "from_mode": "EMERGENCY", "to_mode": "RECOVERY"},
    ]

    completed, incomplete = pair_recovery_events(events, replay_id="replay-1")

    assert completed == []
    assert incomplete == {"A1": 1}


def test_multiple_sequential_recoveries_for_same_agent() -> None:
    events = [
        {"t": 10.0, "agent": "A1", "from_mode": "EMERGENCY", "to_mode": "RECOVERY"},
        {"t": 15.0, "agent": "A1", "from_mode": "RECOVERY", "to_mode": "NORMAL"},
        {"t": 30.0, "agent": "A1", "from_mode": "EMERGENCY", "to_mode": "RECOVERY"},
        {"t": 40.0, "agent": "A1", "from_mode": "RECOVERY", "to_mode": "NORMAL"},
    ]

    completed, incomplete = pair_recovery_events(events, replay_id="replay-1")

    assert completed == [
        {"agent": "A1", "duration_s": 5.0},
        {"agent": "A1", "duration_s": 10.0},
    ]
    assert incomplete == {}


def test_same_timestep_recovery_transitions() -> None:
    events = [
        {"t": 10.0, "agent": "A1", "from_mode": "EMERGENCY", "to_mode": "RECOVERY"},
        {"t": 10.0, "agent": "A1", "from_mode": "RECOVERY", "to_mode": "NORMAL"},
    ]

    completed, incomplete = pair_recovery_events(events, replay_id="replay-1")

    assert completed == [{"agent": "A1", "duration_s": 0.0}]
    assert incomplete == {}


def test_recovery_is_not_paired_across_replays() -> None:
    start_events = [
        {"t": 10.0, "agent": "A1", "from_mode": "EMERGENCY", "to_mode": "RECOVERY"},
    ]
    end_events = [
        {"t": 20.0, "agent": "A1", "from_mode": "RECOVERY", "to_mode": "NORMAL"},
    ]

    first_completed, first_incomplete = pair_recovery_events(
        start_events,
        replay_id="replay-1",
    )
    second_completed, second_incomplete = pair_recovery_events(
        end_events,
        replay_id="replay-2",
    )

    assert first_completed == []
    assert first_incomplete == {"A1": 1}
    assert second_completed == []
    assert second_incomplete == {}
