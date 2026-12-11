"""Per-run civilian, ambulance, and signal-approach metrics."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any


def percentile(values: Sequence[float], quantile: float) -> float | None:
    """Return a linearly interpolated percentile, or None for no observations."""
    if not values:
        return None
    if not 0 <= quantile <= 1:
        raise ValueError("quantile must be between zero and one")
    ordered = sorted(values)
    position = (len(ordered) - 1) * quantile
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def compute_run_metrics(
    trips: Sequence[Mapping[str, Any]],
    queue_samples: Sequence[Mapping[str, int]],
    ambulance_entries: Sequence[Mapping[str, Any]],
    teleported_vehicle_ids: Iterable[str],
    agent_ids: Sequence[str],
    ambulance_id: str,
    ambulance_stops: int,
) -> dict[str, Any]:
    """Compute requested run metrics from tripinfo and sensor observations."""
    civilians = [trip for trip in trips if trip.get("id") != ambulance_id]
    completed = [trip for trip in civilians if trip.get("completed", False)]
    time_losses = [float(trip["time_loss"]) for trip in completed]
    waiting_times = [float(trip["waiting_time"]) for trip in completed]
    teleported_ids = set(teleported_vehicle_ids)

    queue_metrics: dict[str, dict[str, float | int | None]] = {}
    for agent_id in agent_ids:
        samples = [
            int(sample[agent_id])
            for sample in queue_samples
            if agent_id in sample
        ]
        queue_metrics[agent_id] = {
            "mean": sum(samples) / len(samples) if samples else None,
            "max": max(samples) if samples else None,
            "samples": len(samples),
        }

    ambulance_trip = next(
        (
            trip
            for trip in trips
            if trip.get("id") == ambulance_id and trip.get("completed", False)
        ),
        None,
    )
    wait_by_agent = {agent_id: 0.0 for agent_id in agent_ids}
    for event in ambulance_entries:
        agent_id = event.get("agent_id")
        if isinstance(agent_id, str):
            wait_by_agent[agent_id] = wait_by_agent.get(agent_id, 0.0) + float(
                event.get("stopped_wait_on_approach_s", 0.0)
            )

    ambulance_travel_time = None
    ambulance_waiting_time = None
    if ambulance_trip is not None:
        ambulance_travel_time = (
            float(ambulance_trip["arrival"]) - float(ambulance_trip["depart"])
        )
        ambulance_waiting_time = float(ambulance_trip["waiting_time"])

    return {
        "civilian_completed": len(completed),
        "civilian_unfinished": sum(
            not bool(trip.get("completed", False)) for trip in civilians
        ),
        "civilian_teleports": sum(
            vehicle_id != ambulance_id for vehicle_id in teleported_ids
        ),
        "civilian_mean_time_loss_s": (
            sum(time_losses) / len(time_losses) if time_losses else None
        ),
        "civilian_p95_time_loss_s": percentile(time_losses, 0.95),
        "civilian_mean_waiting_time_s": (
            sum(waiting_times) / len(waiting_times) if waiting_times else None
        ),
        "queue_length_by_agent": queue_metrics,
        "ambulance_travel_time_s": ambulance_travel_time,
        "ambulance_stops": ambulance_stops,
        "ambulance_waiting_time_s": ambulance_waiting_time,
        "ambulance_red_entries": sum(
            bool(event.get("entered_on_red", False))
            for event in ambulance_entries
        ),
        "ambulance_wait_by_agent_s": wait_by_agent,
    }
