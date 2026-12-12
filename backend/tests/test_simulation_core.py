"""Integration tests for the deterministic fixed-time simulation core."""

import json

import pytest

from backend.src import config
from backend.src.demand_generator import ambulance_departure_for_seed
from backend.src.runner import run_simulation


def test_ambulance_departure_is_seeded_and_within_configured_window():
    first = ambulance_departure_for_seed(17)
    second = ambulance_departure_for_seed(17)

    assert first == second
    assert (
        config.AMBULANCE_BASE_DEPARTURE_SECONDS
        <= first
        <= config.AMBULANCE_BASE_DEPARTURE_SECONDS
        + config.AMBULANCE_DEPARTURE_OFFSET_MAX_SECONDS
    )
    assert ambulance_departure_for_seed(18) != first


def test_signals_off_comparison_rejects_an_ambulance():
    with pytest.raises(ValueError, match="cannot include an ambulance"):
        run_simulation(
            scenario="offpeak",
            seed=1,
            controller="signals_off",
            ambulance=True,
        )


@pytest.mark.slow
def test_same_seed_reproduces_offpeak_output():
    first = run_simulation(
        scenario="offpeak",
        seed=17,
        controller="fixed",
        ambulance=False,
        max_steps=1500,
    )
    second = run_simulation(
        scenario="offpeak",
        seed=17,
        controller="fixed",
        ambulance=False,
        max_steps=1500,
    )

    assert first == second


@pytest.mark.slow
def test_same_seed_reproduces_adaptive_output():
    first = run_simulation(
        scenario="offpeak",
        seed=1,
        controller="adaptive",
        ambulance=False,
        max_steps=1500,
    )
    second = run_simulation(
        scenario="offpeak",
        seed=1,
        controller="adaptive",
        ambulance=False,
        max_steps=1500,
    )

    assert first == second


@pytest.mark.slow
def test_ambulance_junction_entries_are_not_on_red():
    result = run_simulation(
        scenario="offpeak",
        seed=23,
        controller="fixed",
        route_id=1,
        ambulance=True,
        max_steps=1800,
    )
    events_path = result["event_log_path"]
    with open(events_path, encoding="utf-8") as event_log:
        events = [json.loads(line) for line in event_log]
    entries = [
        event for event in events if event["event"] == "junction_entry"
    ]
    insertions = [
        event for event in events if event["event"] == "ambulance_inserted"
    ]

    assert entries
    route = json.loads(config.AMBULANCE_ROUTES_FILE.read_text(encoding="utf-8"))[
        "routes"
    ][0]
    assert [event["agent_id"] for event in entries] == route["ordered_agents"]
    assert len(insertions) == 1
    assert all(not event["entered_on_red"] for event in entries)
    assert all(
        event["approach_arrival_time_s"] <= event["time_s"]
        and event["stopped_wait_on_approach_s"] >= 0
        for event in entries
    )
    assert result["ambulance_red_entries"] == 0
    assert (
        result["ambulance_arrival_s"] - result["ambulance_actual_insertion_s"]
        == result["ambulance_travel_time_s"]
    )
