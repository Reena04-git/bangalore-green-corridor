"""Replay recorder: accumulate simulation frames and write a self-contained JSON.

The recorder is **off by default** and operates entirely outside the
simulation loop guard-rails.  It never calls TraCI directly; it consumes
data already produced by the sensor and controller objects.

Output format
-------------
One JSON file per run::

    {
      "header": { ... },
      "frames": [ { "t": ..., "ambulance": ..., "agents": ...,
                    "vehicles": [...], "metrics": {...} }, ... ],
      "events": [ {"t": ..., "agent": ..., "from_mode": ...,
                   "to_mode": ..., "reason": ...}, ... ]
    }

Frames are recorded at 2 Hz (every 0.5 s of simulation time, i.e. every
second simulation step when step_length = 1 s) between ambulance dispatch
minus 30 s and arrival plus 30 s.

If the resulting file would exceed 3 MB the recorder falls back to 1 Hz
vehicle sampling capped at 120 vehicles per frame; this is flagged in the
header.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

# Recording window padding in seconds.
_PRE_DISPATCH_BUFFER_S: float = 30.0
_POST_ARRIVAL_BUFFER_S: float = 30.0

# 2 Hz = one frame every 0.5 s.  With a 1 s step, that means every step.
# We express this as a minimum inter-frame gap.
_FRAME_INTERVAL_S: float = 0.5

# Radius around the route for civilian vehicles in metres.
_VEHICLE_RADIUS_M: float = 400.0

# File-size budget in bytes; triggers vehicle downsampling if exceeded.
_SIZE_BUDGET_BYTES: int = 3 * 1024 * 1024  # 3 MB

# Fallback sampling interval and vehicle cap when file would exceed budget.
_FALLBACK_FRAME_INTERVAL_S: float = 1.0
_FALLBACK_VEHICLE_CAP: int = 120

# Coordinate decimal places.
_COORD_DECIMALS: int = 5


def _r(value: float, decimals: int = _COORD_DECIMALS) -> float:
    """Round a coordinate to the standard number of decimal places."""
    return round(value, decimals)


class ReplayRecorder:
    """Accumulate per-step observations and write a replay JSON on finalise().

    Parameters
    ----------
    area_name:
        Human-readable area label (from area.yaml ``name`` field).
    scenario, controller, seed, route_id:
        Run identifiers written verbatim into the header.
    agents_meta:
        List of agent dicts from agents.json (id, lat, lon, neighbours,
        tls_ids).
    route_polyline:
        Ambulance route as a list of ``[lat, lon]`` pairs.
    hospital_lat, hospital_lon:
        Destination hospital coordinates from the route file.
    output_path:
        Where the final replay JSON is written.
    ambulance_id:
        SUMO vehicle ID of the ambulance (used for annotation only).
    """

    def __init__(
        self,
        *,
        area_name: str,
        scenario: str,
        controller: str,
        seed: int,
        route_id: int,
        agents_meta: list[dict[str, Any]],
        route_polyline: list[list[float]],
        hospital_lat: float,
        hospital_lon: float,
        output_path: Path,
        ambulance_id: str,
    ) -> None:
        self._area_name = area_name
        self._scenario = scenario
        self._controller = controller
        self._seed = seed
        self._route_id = route_id
        self._agents_meta = agents_meta
        self._route_polyline = route_polyline
        self._hospital_lat = hospital_lat
        self._hospital_lon = hospital_lon
        self._output_path = output_path
        self._ambulance_id = ambulance_id

        # Timing state.
        self._dispatch_t: float | None = None  # time ambulance was inserted
        self._arrival_t: float | None = None   # time ambulance arrived
        self._recording_start: float | None = None
        self._recording_end: float | None = None
        self._last_frame_t: float = -math.inf

        # Accumulated data.
        self._frames: list[dict[str, Any]] = []
        self._events: list[dict[str, Any]] = []

        # Route bounding box for civilian-vehicle filtering (populated on first
        # frame that has ambulance position).
        self._route_lats = [pt[0] for pt in route_polyline]
        self._route_lons = [pt[1] for pt in route_polyline]

    # ------------------------------------------------------------------
    # Public API consumed by runner.py
    # ------------------------------------------------------------------

    def notify_ambulance_dispatched(self, t: float) -> None:
        """Call once when the ambulance is first inserted into the network."""
        self._dispatch_t = t
        self._recording_start = max(0.0, t - _PRE_DISPATCH_BUFFER_S)
        # Recording end will be set when the ambulance arrives.

    def notify_ambulance_arrived(self, t: float) -> None:
        """Call once when the ambulance reaches its destination."""
        self._arrival_t = t
        self._recording_end = t + _POST_ARRIVAL_BUFFER_S

    def add_mode_event(self, event: dict[str, Any]) -> None:
        """Append a mode-transition event (from full_controller events log)."""
        # We only capture mode transitions (from_mode / to_mode / agent).
        if event.get("event") != "mode_transition":
            return
        self._events.append(
            {
                "t": float(event["time"]),
                "agent": str(event["agent"]),
                "from_mode": str(event["from"]),
                "to_mode": str(event["to"]),
                "reason": str(event.get("reason", "")),
            }
        )

    def record_frame(
        self,
        t: float,
        sensor_snapshot: dict[str, Any],
        agent_modes: dict[str, str],
        agent_signals: dict[str, str],
        nearby_vehicles: list[tuple[float, float, str]],
        running_metrics: dict[str, Any],
    ) -> None:
        """Record one simulation-step snapshot.

        Parameters
        ----------
        t:
            Current simulation time in seconds.
        sensor_snapshot:
            Output of ``SUMOSensor.replay_snapshot()`` – contains
            ``ambulance`` and ``agents`` sub-dicts.
        agent_modes:
            Mapping from agent_id to current mode string
            (NORMAL / EMERGENCY / RECOVERY).
        agent_signals:
            Mapping from agent_id to summarised signal state for the
            ambulance approach ('G', 'y', 'r').
        nearby_vehicles:
            List of ``(lat, lon, type_code)`` for civilian vehicles within
            ``_VEHICLE_RADIUS_M`` of the route.
        running_metrics:
            Dict of running totals (ambulance_stops, red_entries,
            civilian_mean_time_loss_s, ambulance_travel_time_s).
        """
        if not self._should_record(t):
            return

        # ETA to next agent: derive from sensor snapshot if present.
        amb = sensor_snapshot.get("ambulance") or {}
        amb_frame: dict[str, Any] | None = None
        if amb:
            amb_frame = {
                "lat": _r(float(amb["lat"])),
                "lon": _r(float(amb["lon"])),
                "speed": round(float(amb.get("speed_mps", 0.0)), 2),
                "eta_to_next_agent_s": amb.get("eta_to_next_agent_s"),
                "stopped": bool(float(amb.get("speed_mps", 0.0)) < 0.1),
            }

        agents_frame: dict[str, dict[str, Any]] = {}
        for agent_id, agent_snap in (sensor_snapshot.get("agents") or {}).items():
            agents_frame[agent_id] = {
                "mode": agent_modes.get(agent_id, "NORMAL"),
                "signal": agent_signals.get(agent_id, "r"),
            }

        vehicles_frame = [
            [_r(lat), _r(lon), vtype]
            for lat, lon, vtype in nearby_vehicles
        ]

        self._frames.append(
            {
                "t": t,
                "ambulance": amb_frame,
                "agents": agents_frame,
                "vehicles": vehicles_frame,
                "metrics": running_metrics,
            }
        )
        self._last_frame_t = t

    def _should_record(self, t: float) -> bool:
        """Return True when t is within the recording window and due for a frame."""
        if self._recording_start is None:
            return False
        if t < self._recording_start:
            return False
        if self._recording_end is not None and t > self._recording_end:
            return False
        if t - self._last_frame_t < _FRAME_INTERVAL_S - 1e-9:
            return False
        return True

    def finalise(self, summary: dict[str, Any]) -> Path:
        """Write the replay JSON and return the output path.

        ``summary`` is the full result dict from ``run_simulation``; we pull
        the four key metrics from it.
        """
        header = self._build_header(summary)
        payload: dict[str, Any] = {
            "header": header,
            "frames": self._frames,
            "events": self._events,
        }

        # Estimate size with current frame data.
        raw = json.dumps(payload, separators=(",", ":"))
        size_bytes = len(raw.encode("utf-8"))

        downsampled = False
        if size_bytes > _SIZE_BUDGET_BYTES:
            # First pass: downsample to 1 Hz and cap vehicles per frame.
            # If still over budget, progressively double the frame interval
            # until the payload fits within the size limit.
            downsampled = True
            route_lat = sum(self._route_lats) / max(len(self._route_lats), 1)
            route_lon = sum(self._route_lons) / max(len(self._route_lons), 1)

            frame_interval = _FALLBACK_FRAME_INTERVAL_S  # start at 1 s
            while True:
                downsampled_frames: list[dict[str, Any]] = []
                last_kept_t: float = -math.inf
                for frame in self._frames:
                    if frame["t"] - last_kept_t < frame_interval - 1e-9:
                        continue
                    last_kept_t = frame["t"]
                    vehicles = frame["vehicles"]
                    if len(vehicles) > _FALLBACK_VEHICLE_CAP:
                        vehicles = sorted(
                            vehicles,
                            key=lambda v: (v[0] - route_lat) ** 2
                            + (v[1] - route_lon) ** 2,
                        )[:_FALLBACK_VEHICLE_CAP]
                    downsampled_frames.append({**frame, "vehicles": vehicles})
                payload["frames"] = downsampled_frames
                raw = json.dumps(payload, separators=(",", ":"))
                size_bytes = len(raw.encode("utf-8"))
                if size_bytes <= _SIZE_BUDGET_BYTES:
                    break
                # Still over budget — double the frame interval and retry.
                # Safety valve: if we have ≤ 2 frames left there's nothing
                # more to thin; write as-is (edge case with extremely large
                # per-frame payloads).
                if len(downsampled_frames) <= 2:
                    break
                frame_interval *= 2.0

        payload["header"]["downsampled"] = downsampled
        payload["header"]["size_bytes"] = size_bytes
        # Re-serialise with the final header.
        raw = json.dumps(payload, separators=(",", ":"))

        self._output_path.parent.mkdir(parents=True, exist_ok=True)
        self._output_path.write_text(raw, encoding="utf-8")
        return self._output_path

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _build_header(self, summary: dict[str, Any]) -> dict[str, Any]:
        agents_header = []
        for agent in self._agents_meta:
            agents_header.append(
                {
                    "id": agent["agent_id"],
                    "lat": _r(float(agent["lat"])),
                    "lon": _r(float(agent["lon"])),
                    "neighbours": [
                        n["agent_id"] for n in agent.get("neighbours", [])
                    ],
                    "tls_ids": list(agent["tls_ids"]),
                }
            )

        route_polyline = [
            [_r(pt[0]), _r(pt[1])] for pt in self._route_polyline
        ]

        return {
            "area": self._area_name,
            "scenario": self._scenario,
            "controller": self._controller,
            "seed": self._seed,
            "route_id": self._route_id,
            "agents": agents_header,
            "ambulance_route": route_polyline,
            "hospital_lat": _r(self._hospital_lat),
            "hospital_lon": _r(self._hospital_lon),
            "summary": {
                "ambulance_travel_time_s": summary.get("ambulance_travel_time_s"),
                "ambulance_stops": summary.get("ambulance_stops"),
                "red_entries": summary.get("ambulance_red_entries"),
                "civilian_mean_time_loss_s": summary.get("civilian_mean_time_loss_s"),
            },
        }


# ---------------------------------------------------------------------------
# Standalone helpers used by runner.py
# ---------------------------------------------------------------------------

def build_route_polyline(
    route_edges: list[str],
    network_file: Path,
) -> list[list[float]]:
    """Build an approximate lat/lon polyline for a list of route edges.

    We parse the SUMO .net.xml to extract the shape of each edge, convert
    Cartesian coordinates to WGS-84 via the netOffset and projParameter
    stored in the file, and return a de-duplicated polyline.

    This is a pure-Python implementation that avoids TraCI (which is not
    available outside a live simulation).
    """
    import xml.etree.ElementTree as ET
    import math as _math

    tree = ET.parse(network_file)
    root = tree.getroot()

    # Extract the projection location block so we can geo-convert.
    location = root.find("location")
    if location is None:
        return []
    offset_str = location.get("netOffset", "0,0")
    ox, oy = (float(v) for v in offset_str.split(","))

    # Try to use pyproj if available; otherwise fall back to a Mercator
    # approximation good enough for a ~10 km area.
    proj_param = location.get("projParameter", "")

    # Build a lookup: edge_id → list of (x, y) shape points.
    edge_shapes: dict[str, list[tuple[float, float]]] = {}
    for edge_elem in root.findall("edge"):
        edge_id = edge_elem.get("id", "")
        lane0 = edge_elem.find("lane")
        if lane0 is None:
            continue
        shape_str = lane0.get("shape", "")
        if not shape_str:
            continue
        pts: list[tuple[float, float]] = []
        for pair in shape_str.split():
            x_s, y_s = pair.split(",")
            pts.append((float(x_s), float(y_s)))
        edge_shapes[edge_id] = pts

    # Collect all shape points in route order.
    all_xy: list[tuple[float, float]] = []
    for edge_id in route_edges:
        pts = edge_shapes.get(edge_id)
        if pts:
            all_xy.extend(pts)

    if not all_xy:
        return []

    # Convert net-coordinates to WGS-84.
    # Net coordinates = projected coordinates - netOffset.
    # We add netOffset back to get projected, then invert the projection.
    polyline: list[list[float]] = []
    if "+proj=" in proj_param:
        try:
            from pyproj import Transformer, CRS  # type: ignore[import]
            crs_from = CRS.from_proj4(proj_param)
            crs_to = CRS.from_epsg(4326)
            transformer = Transformer.from_crs(crs_from, crs_to, always_xy=True)
            for x, y in all_xy:
                px, py = x - ox, y - oy
                lon, lat = transformer.transform(px, py)
                polyline.append([round(lat, _COORD_DECIMALS), round(lon, _COORD_DECIMALS)])
        except Exception:
            polyline = _fallback_latlon(all_xy, ox, oy)
    else:
        polyline = _fallback_latlon(all_xy, ox, oy)

    # De-duplicate consecutive identical points.
    deduped: list[list[float]] = []
    prev: list[float] | None = None
    for pt in polyline:
        if pt != prev:
            deduped.append(pt)
            prev = pt
    return deduped


def _fallback_latlon(
    all_xy: list[tuple[float, float]],
    ox: float,
    oy: float,
) -> list[list[float]]:
    """Approximate WGS-84 from SUMO net coordinates using a Mercator inverse.

    This is used when pyproj is unavailable or the projection string is
    non-standard.  Good to ~10 m for the Whitefield area.
    """
    # SUMO net coordinates are (projected_x - netOffset_x, projected_y - netOffset_y).
    # Without the projection we cannot do better than a spherical approximation
    # around the centroid.  We use the first point as a local origin reference.
    if not all_xy:
        return []
    # Rough median to anchor the conversion.
    xs = [p[0] for p in all_xy]
    ys = [p[1] for p in all_xy]
    cx = sum(xs) / len(xs)
    cy = sum(ys) / len(ys)
    # Net offset defines the shift from projected to net coordinates.
    # projected = net + offset.
    proj_cx = cx - ox
    proj_cy = cy - oy
    # For Whitefield (~12.98°N, 77.73°E) 1 degree lat ≈ 111 320 m,
    # 1 degree lon ≈ 111 320 * cos(lat) m.
    lat_ref = 12.98
    lon_ref = 77.73
    DEG_PER_M_LAT = 1.0 / 111_320.0
    DEG_PER_M_LON = 1.0 / (111_320.0 * abs(math.cos(math.radians(lat_ref))))
    result: list[list[float]] = []
    for x, y in all_xy:
        px = x - ox
        py = y - oy
        lat = lat_ref + (py - proj_cy) * DEG_PER_M_LAT
        lon = lon_ref + (px - proj_cx) * DEG_PER_M_LON
        result.append([round(lat, _COORD_DECIMALS), round(lon, _COORD_DECIMALS)])
    return result


def replay_output_path(
    replays_dir: Path,
    area_name: str,
    scenario: str,
    controller: str,
    seed: int,
    route_id: int,
) -> Path:
    """Return the canonical output path for a replay file."""
    area_slug = area_name.lower().replace(" ", "_")
    filename = (
        f"{area_slug}_{scenario}_{controller}_seed{seed}_route{route_id}.json"
    )
    return replays_dir / filename


def update_index(
    replays_dir: Path,
    replay_path: Path,
    summary: dict[str, Any],
    area_name: str,
    scenario: str,
    controller: str,
    seed: int,
    route_id: int,
) -> Path:
    """Add or update this replay's entry in results/replays/index.json."""
    index_path = replays_dir / "index.json"
    if index_path.exists():
        try:
            entries: list[dict[str, Any]] = json.loads(
                index_path.read_text(encoding="utf-8")
            )
        except (json.JSONDecodeError, ValueError):
            entries = []
    else:
        entries = []

    size_kb = round(os.path.getsize(replay_path) / 1024, 1)
    new_entry: dict[str, Any] = {
        "file": replay_path.name,
        "area": area_name,
        "scenario": scenario,
        "controller": controller,
        "seed": seed,
        "route": route_id,
        "ambulance_time_s": summary.get("ambulance_travel_time_s"),
        "ambulance_stops": summary.get("ambulance_stops"),
        "civilian_loss_s": summary.get("civilian_mean_time_loss_s"),
        "size_kb": size_kb,
    }

    # Replace existing entry with the same filename.
    entries = [e for e in entries if e.get("file") != replay_path.name]
    entries.append(new_entry)
    entries.sort(key=lambda e: e["file"])

    index_path.write_text(
        json.dumps(entries, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return index_path
