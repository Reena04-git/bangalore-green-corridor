"""Tests for the replay recorder.

Three test groups:
1. Schema validation of a short replay produced by run_simulation.
2. Identical summary metrics with and without --replay.
3. File-size cap logic (downsampling + vehicle cap).
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

import pytest

from backend.src import config
from backend.src.replay_recorder import (
    ReplayRecorder,
    replay_output_path,
    update_index,
)
from backend.src.runner import run_simulation


ROOT = Path(__file__).resolve().parents[2]
REPLAYS_DIR = ROOT / "results" / "replays"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _short_replay(tmp_path: Path) -> dict[str, Any]:
    """Run a minimal simulation with recording and return the parsed replay."""
    result = run_simulation(
        scenario="offpeak",
        seed=7,
        controller="full",
        route_id=1,
        ambulance=True,
        max_steps=1800,
        record_replay=True,
    )
    replay_json = ROOT / result["replay_json_path"]
    return json.loads(replay_json.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 1. Schema validation
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_replay_schema(tmp_path: Path) -> None:
    """Validate that the replay file conforms to the documented schema."""
    replay = _short_replay(tmp_path)

    # Top-level keys
    assert set(replay.keys()) >= {"header", "frames", "events"}

    # Header
    hdr = replay["header"]
    assert isinstance(hdr["area"], str) and hdr["area"]
    assert hdr["scenario"] == "offpeak"
    assert hdr["controller"] == "full"
    assert hdr["seed"] == 7
    assert hdr["route_id"] == 1
    assert isinstance(hdr["agents"], list) and hdr["agents"]
    assert isinstance(hdr["ambulance_route"], list) and hdr["ambulance_route"]
    assert isinstance(hdr["hospital_lat"], float)
    assert isinstance(hdr["hospital_lon"], float)
    # Coordinates rounded to 5 decimal places
    assert all(
        len(str(pt[0]).split(".")[-1]) <= 5 and len(str(pt[1]).split(".")[-1]) <= 5
        for pt in hdr["ambulance_route"]
    )

    # Summary in header
    s = hdr["summary"]
    assert set(s.keys()) >= {
        "ambulance_travel_time_s",
        "ambulance_stops",
        "red_entries",
        "civilian_mean_time_loss_s",
    }
    assert s["red_entries"] == 0  # safety invariant

    # Agent header entries
    for agent in hdr["agents"]:
        assert "id" in agent
        assert "lat" in agent and "lon" in agent
        assert "neighbours" in agent
        assert "tls_ids" in agent

    # Frames
    frames = replay["frames"]
    assert isinstance(frames, list)
    # At least one frame must exist (window = dispatch ± 30 s)
    assert len(frames) > 0, "No frames were recorded"

    prev_t = -math.inf
    for frame in frames:
        assert "t" in frame
        assert frame["t"] >= prev_t, "Frames must be non-decreasing in time"
        prev_t = frame["t"]

        # ambulance key (may be None if outside network)
        if frame["ambulance"] is not None:
            amb = frame["ambulance"]
            assert "lat" in amb and "lon" in amb
            assert "speed" in amb
            assert "stopped" in amb
            # Coordinates must be 5-decimal floats
            assert round(amb["lat"], 5) == amb["lat"]
            assert round(amb["lon"], 5) == amb["lon"]

        # agents key
        assert isinstance(frame["agents"], dict)
        for aid, astate in frame["agents"].items():
            assert "mode" in astate
            assert astate["mode"] in {"NORMAL", "EMERGENCY", "RECOVERY"}
            assert "signal" in astate
            assert astate["signal"] in {"G", "y", "r"}

        # vehicles key: list of [lat, lon, type_code]
        assert isinstance(frame["vehicles"], list)
        for v in frame["vehicles"]:
            assert len(v) == 3
            assert isinstance(v[0], float) and isinstance(v[1], float)
            assert isinstance(v[2], str)

        # metrics
        assert isinstance(frame["metrics"], dict)
        assert "ambulance_stops" in frame["metrics"]
        assert "red_entries" in frame["metrics"]

    # Events (may be empty for short runs)
    events = replay["events"]
    assert isinstance(events, list)
    for ev in events:
        assert set(ev.keys()) >= {"t", "agent", "from_mode", "to_mode", "reason"}
        assert ev["from_mode"] in {"NORMAL", "EMERGENCY", "RECOVERY"}
        assert ev["to_mode"] in {"NORMAL", "EMERGENCY", "RECOVERY"}


# ---------------------------------------------------------------------------
# 2. Identical metrics with and without recording
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_metrics_identical_with_and_without_replay() -> None:
    """Recording must not change simulation outcomes (same seed, same metrics)."""
    without = run_simulation(
        scenario="offpeak",
        seed=7,
        controller="full",
        route_id=1,
        ambulance=True,
        max_steps=1800,
        record_replay=False,
    )
    with_ = run_simulation(
        scenario="offpeak",
        seed=7,
        controller="full",
        route_id=1,
        ambulance=True,
        max_steps=1800,
        record_replay=True,
    )

    # Canonical summary metrics must be bitwise identical.
    keys = [
        "ambulance_travel_time_s",
        "ambulance_stops",
        "ambulance_red_entries",
        "civilian_mean_time_loss_s",
        "civilian_p95_time_loss_s",
        "mean_time_loss_s",
        "vehicles_inserted",
        "vehicles_completed",
    ]
    for key in keys:
        assert without[key] == with_[key], (
            f"Metric '{key}' differs: without={without[key]}, with={with_[key]}"
        )


# ---------------------------------------------------------------------------
# 3. File-size cap logic
# ---------------------------------------------------------------------------

def _make_fat_recorder(tmp_path: Path) -> ReplayRecorder:
    """Return a recorder pre-loaded with enough frames to exceed 3 MB."""
    agents_meta = [
        {
            "agent_id": "A01",
            "lat": 12.972,
            "lon": 77.711,
            "neighbours": [],
            "tls_ids": ["tls1"],
        }
    ]
    out_path = tmp_path / "fat_replay.json"
    rec = ReplayRecorder(
        area_name="Whitefield",
        scenario="peak",
        controller="full",
        seed=7,
        route_id=1,
        agents_meta=agents_meta,
        route_polyline=[[12.99, 77.72], [12.98, 77.73]],
        hospital_lat=12.966,
        hospital_lon=77.749,
        output_path=out_path,
        ambulance_id="ambulance",
    )
    rec.notify_ambulance_dispatched(900.0)
    # Inject many frames with large vehicle lists so the total exceeds 3 MB.
    # 200 vehicles × 60 bytes each × 2000 frames ≈ 24 MB before compression.
    vehicles = [
        (12.99 + i * 0.00001, 77.72 + i * 0.00001, "car")
        for i in range(200)
    ]
    for step in range(2000):
        t = 870.0 + step * 0.5
        snapshot: dict[str, Any] = {
            "time_s": t,
            "agents": {
                "A01": {"queue_length": 2, "approach_signal": "G"}
            },
            "ambulance": {
                "lat": 12.991,
                "lon": 77.714,
                "speed_mps": 10.0,
                "eta_to_next_agent_s": 30.0,
            },
        }
        rec.record_frame(
            t=t,
            sensor_snapshot=snapshot,
            agent_modes={"A01": "NORMAL"},
            agent_signals={"A01": "G"},
            nearby_vehicles=vehicles,
            running_metrics={"ambulance_stops": 0, "red_entries": 0},
        )
    return rec


def test_size_cap_triggers_downsampling(tmp_path: Path) -> None:
    """When the replay would exceed 3 MB the recorder must downsample."""
    rec = _make_fat_recorder(tmp_path)
    dummy_summary: dict[str, Any] = {
        "ambulance_travel_time_s": 400.0,
        "ambulance_stops": 2,
        "ambulance_red_entries": 0,
        "civilian_mean_time_loss_s": 120.0,
    }
    out = rec.finalise(dummy_summary)
    assert out.exists()
    size_bytes = os.path.getsize(out)
    assert size_bytes <= 3 * 1024 * 1024, (
        f"Replay file {size_bytes} B exceeds 3 MB budget"
    )
    replay = json.loads(out.read_text(encoding="utf-8"))
    assert replay["header"]["downsampled"] is True
    assert replay["header"]["size_bytes"] <= 3 * 1024 * 1024

    # Verify the vehicle cap: no frame should have more than 120 vehicles.
    for frame in replay["frames"]:
        assert len(frame["vehicles"]) <= 120, (
            f"Frame at t={frame['t']} has {len(frame['vehicles'])} vehicles > 120"
        )

    # Verify the inter-frame gap is at least 1 s after downsampling.
    times = [frame["t"] for frame in replay["frames"]]
    for a, b in zip(times, times[1:]):
        assert b - a >= 1.0 - 1e-9, (
            f"Downsampled frame gap {b - a:.3f} s is less than 1 s"
        )


def test_no_downsampling_for_small_replay(tmp_path: Path) -> None:
    """A tiny replay (single frame) must not be marked as downsampled."""
    agents_meta = [
        {
            "agent_id": "A01",
            "lat": 12.972,
            "lon": 77.711,
            "neighbours": [],
            "tls_ids": ["tls1"],
        }
    ]
    out_path = tmp_path / "small_replay.json"
    rec = ReplayRecorder(
        area_name="Whitefield",
        scenario="offpeak",
        controller="fixed",
        seed=1,
        route_id=1,
        agents_meta=agents_meta,
        route_polyline=[[12.99, 77.72], [12.98, 77.73]],
        hospital_lat=12.966,
        hospital_lon=77.749,
        output_path=out_path,
        ambulance_id="ambulance",
    )
    rec.notify_ambulance_dispatched(900.0)
    rec.record_frame(
        t=900.0,
        sensor_snapshot={
            "time_s": 900.0,
            "agents": {},
            "ambulance": {"lat": 12.99, "lon": 77.72, "speed_mps": 5.0},
        },
        agent_modes={},
        agent_signals={},
        nearby_vehicles=[],
        running_metrics={"ambulance_stops": 0, "red_entries": 0},
    )
    dummy_summary: dict[str, Any] = {
        "ambulance_travel_time_s": 400.0,
        "ambulance_stops": 0,
        "ambulance_red_entries": 0,
        "civilian_mean_time_loss_s": 100.0,
    }
    out = rec.finalise(dummy_summary)
    replay = json.loads(out.read_text(encoding="utf-8"))
    assert replay["header"]["downsampled"] is False


def test_index_json_is_created_and_updated(tmp_path: Path) -> None:
    """update_index must create index.json and accumulate entries."""
    dummy_summary: dict[str, Any] = {
        "ambulance_travel_time_s": 350.0,
        "ambulance_stops": 1,
        "civilian_mean_time_loss_s": 90.0,
    }
    replay_path = tmp_path / "whitefield_peak_full_seed7_route1.json"
    replay_path.write_text("{}", encoding="utf-8")

    index_path = update_index(
        replays_dir=tmp_path,
        replay_path=replay_path,
        summary=dummy_summary,
        area_name="Whitefield",
        scenario="peak",
        controller="full",
        seed=7,
        route_id=1,
    )
    assert index_path.exists()
    entries = json.loads(index_path.read_text(encoding="utf-8"))
    assert len(entries) == 1
    entry = entries[0]
    assert entry["scenario"] == "peak"
    assert entry["controller"] == "full"
    assert entry["seed"] == 7
    assert entry["route"] == 1
    assert entry["ambulance_time_s"] == 350.0

    # Second call with a different file should append.
    replay2 = tmp_path / "whitefield_offpeak_fixed_seed7_route1.json"
    replay2.write_text("{}", encoding="utf-8")
    update_index(
        replays_dir=tmp_path,
        replay_path=replay2,
        summary={
            "ambulance_travel_time_s": 420.0,
            "ambulance_stops": 3,
            "civilian_mean_time_loss_s": 110.0,
        },
        area_name="Whitefield",
        scenario="offpeak",
        controller="fixed",
        seed=7,
        route_id=1,
    )
    entries2 = json.loads(index_path.read_text(encoding="utf-8"))
    assert len(entries2) == 2

    # Re-running with the same filename should replace, not duplicate.
    update_index(
        replays_dir=tmp_path,
        replay_path=replay_path,
        summary={**dummy_summary, "ambulance_travel_time_s": 360.0},
        area_name="Whitefield",
        scenario="peak",
        controller="full",
        seed=7,
        route_id=1,
    )
    entries3 = json.loads(index_path.read_text(encoding="utf-8"))
    assert len(entries3) == 2
    peak_entry = next(e for e in entries3 if e["scenario"] == "peak")
    assert peak_entry["ambulance_time_s"] == 360.0
