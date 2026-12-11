"""Focused tests for experiment run metric calculations."""

import pytest

from backend.experiments.metrics import compute_run_metrics, percentile


def test_percentile_interpolates_and_handles_empty_input():
    assert percentile([0.0, 10.0], 0.95) == pytest.approx(9.5)
    assert percentile([], 0.95) is None


def test_run_metrics_exclude_ambulance_from_civilian_metrics():
    trips = [
        {
            "id": "car_1",
            "completed": True,
            "time_loss": 10.0,
            "waiting_time": 4.0,
        },
        {
            "id": "car_2",
            "completed": False,
            "time_loss": 100.0,
            "waiting_time": 50.0,
        },
        {
            "id": "ambulance",
            "completed": True,
            "depart": 5.0,
            "arrival": 25.0,
            "time_loss": 200.0,
            "waiting_time": 8.0,
        },
    ]
    metrics = compute_run_metrics(
        trips=trips,
        queue_samples=[{"A01": 2}, {"A01": 4}],
        ambulance_entries=[
            {
                "agent_id": "A01",
                "entered_on_red": False,
                "stopped_wait_on_approach_s": 3.0,
            }
        ],
        teleported_vehicle_ids={"car_2", "ambulance"},
        agent_ids=["A01", "A02"],
        ambulance_id="ambulance",
        ambulance_stops=1,
    )

    assert metrics["civilian_completed"] == 1
    assert metrics["civilian_unfinished"] == 1
    assert metrics["civilian_teleports"] == 1
    assert metrics["civilian_mean_time_loss_s"] == 10.0
    assert metrics["civilian_p95_time_loss_s"] == 10.0
    assert metrics["civilian_mean_waiting_time_s"] == 4.0
    assert metrics["ambulance_travel_time_s"] == 20.0
    assert metrics["ambulance_waiting_time_s"] == 8.0
    assert metrics["ambulance_wait_by_agent_s"] == {"A01": 3.0, "A02": 0.0}
    assert metrics["queue_length_by_agent"]["A01"]["mean"] == 3.0
    assert metrics["queue_length_by_agent"]["A01"]["max"] == 4
    assert metrics["queue_length_by_agent"]["A02"]["max"] is None
