"""Area-scoped configuration for deterministic SUMO runs."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


REPO_ROOT = Path(__file__).resolve().parents[2]
AREAS_DIR = REPO_ROOT / "areas"
WARMUP_SECONDS = 300
DEMAND_DURATION_SECONDS = 1800
DRAIN_SECONDS = 3300
TOTAL_DURATION_SECONDS = WARMUP_SECONDS + DEMAND_DURATION_SECONDS + DRAIN_SECONDS
SIMULATION_STEP_SECONDS = 1
TIME_TO_TELEPORT_SECONDS = 300
AMBULANCE_VEHICLE_ID = "ambulance"
DEMAND_START_SECONDS = WARMUP_SECONDS
DEMAND_END_SECONDS = WARMUP_SECONDS + DEMAND_DURATION_SECONDS


@dataclass(frozen=True)
class Scenario:
    """Network-wide vehicle-class demand rates for a scenario."""

    name: str
    flow_rates_vehicles_per_hour: dict[str, int]

    @property
    def total_flow_rate(self) -> int:
        """Return the combined network-wide demand rate."""
        return sum(self.flow_rates_vehicles_per_hour.values())


@dataclass(frozen=True)
class AreaConfig:
    """Resolved paths and settings for one geographic study area."""

    area_id: str
    name: str
    root: Path
    bbox: tuple[float, float, float, float]
    network_file: Path
    source_network_file: Path
    osm_file: Path
    osm_config_file: Path
    agents_file: Path
    ambulance_routes_file: Path
    single_ambulance_route_file: Path
    demand_dir: Path
    hospitals: tuple[dict[str, str], ...]
    grouping_distance_m: float
    neighbour_distance_m: float
    corridor_demand_rate_factor: float
    demand_rates: dict[str, dict[str, int]]
    ambulance_departure_base_seconds: float
    ambulance_departure_offset_min_seconds: float
    ambulance_departure_offset_max_seconds: float
    netconvert_options: tuple[str, ...]


def available_areas() -> list[str]:
    """Return area directory names that contain an area.yaml file."""
    return sorted(
        directory.name
        for directory in AREAS_DIR.iterdir()
        if directory.is_dir() and (directory / "area.yaml").is_file()
    )


def resolve_area_id(area_id: str | None = None) -> str:
    """Resolve an explicit, environment-selected, or sole configured area."""
    requested = area_id or os.environ.get("GREEN_CORRIDOR_AREA")
    if requested:
        if Path(requested).name != requested or requested in {".", ".."}:
            raise ValueError(f"Invalid area name: {requested}")
        if not (AREAS_DIR / requested / "area.yaml").is_file():
            available = ", ".join(available_areas()) or "(none)"
            raise FileNotFoundError(
                f"Area configuration not found for '{requested}'. "
                f"Available areas: {available}"
            )
        return requested
    areas = available_areas()
    if len(areas) == 1:
        return areas[0]
    if not areas:
        raise FileNotFoundError(f"No area.yaml files found under {AREAS_DIR}")
    raise ValueError(
        "Select an area with --area or GREEN_CORRIDOR_AREA. "
        f"Available areas: {', '.join(areas)}"
    )


def load_area_config(area_id: str | None = None) -> AreaConfig:
    """Load and validate an area configuration and resolve its relative paths."""
    resolved_id = resolve_area_id(area_id)
    area_root = AREAS_DIR / resolved_id
    payload: Any = yaml.safe_load(
        (area_root / "area.yaml").read_text(encoding="utf-8")
    )
    if not isinstance(payload, dict):
        raise ValueError(f"Area configuration must be a mapping: {area_root / 'area.yaml'}")

    bbox_data = payload.get("bbox", {})
    try:
        bbox = tuple(
            float(bbox_data[key]) for key in ("south", "west", "north", "east")
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(
            "bbox must define numeric south, west, north, and east coordinates"
        ) from error
    south, west, north, east = bbox
    if (
        not all(math.isfinite(value) for value in bbox)
        or not -90 <= south < north <= 90
        or not -180 <= west < east <= 180
    ):
        raise ValueError(f"Invalid geographic bbox in {area_root / 'area.yaml'}")

    demand_rates = payload.get("demand_rates")
    if not isinstance(demand_rates, dict) or not demand_rates:
        raise ValueError("demand_rates must define at least one scenario")
    ambulance_window = payload.get("ambulance_departure_window", {})
    base_seconds = float(ambulance_window["base_seconds"])
    offset_min = float(ambulance_window["offset_min_seconds"])
    offset_max = float(ambulance_window["offset_max_seconds"])
    if (
        not all(math.isfinite(value) for value in (base_seconds, offset_min, offset_max))
        or offset_min < 0
        or offset_max < offset_min
    ):
        raise ValueError("ambulance departure window must be finite and non-negative")

    def area_path(key: str) -> Path:
        value = payload.get(key)
        if not isinstance(value, str) or not value:
            raise ValueError(f"Area configuration requires '{key}'")
        path = (area_root / value).resolve()
        if not path.is_relative_to(area_root.resolve()):
            raise ValueError(f"Area path '{key}' must stay inside {area_root}")
        return path

    hospitals = payload.get("hospitals")
    if not isinstance(hospitals, list):
        raise ValueError("hospitals must be a list of OSM type/id mappings")
    normalized_hospitals = []
    for hospital in hospitals:
        if not isinstance(hospital, dict) or hospital.get("type") not in {
            "node",
            "way",
            "relation",
        }:
            raise ValueError("Each hospital must have type node, way, or relation")
        if not str(hospital.get("id", "")).isdigit():
            raise ValueError("Each hospital must have a numeric OSM id")
        normalized_hospitals.append(
            {
                "type": str(hospital["type"]),
                "id": str(hospital["id"]),
                "name": str(hospital.get("name", hospital["id"])),
            }
        )

    rates: dict[str, dict[str, int]] = {}
    for scenario_name, scenario_rates in demand_rates.items():
        if not isinstance(scenario_rates, dict) or not scenario_rates:
            raise ValueError(f"Demand rates for '{scenario_name}' must be a mapping")
        rates[str(scenario_name)] = {
            str(vehicle_type): int(rate)
            for vehicle_type, rate in scenario_rates.items()
        }
        if any(rate < 0 for rate in rates[str(scenario_name)].values()):
            raise ValueError(f"Demand rates for '{scenario_name}' cannot be negative")

    return AreaConfig(
        area_id=resolved_id,
        name=str(payload.get("name", resolved_id)),
        root=area_root,
        bbox=bbox,
        network_file=area_path("network_file"),
        source_network_file=area_path("source_network_file"),
        osm_file=area_path("osm_file"),
        osm_config_file=area_root / "osm.ogcfg",
        agents_file=area_path("agents_file"),
        ambulance_routes_file=area_path("ambulance_routes_file"),
        single_ambulance_route_file=area_path("single_ambulance_route_file"),
        demand_dir=area_path("demand_directory"),
        hospitals=tuple(normalized_hospitals),
        grouping_distance_m=float(payload["grouping_distance_m"]),
        neighbour_distance_m=float(payload.get("neighbour_distance_m", 3000)),
        corridor_demand_rate_factor=float(
            payload.get("corridor_demand_rate_factor", 0.1)
        ),
        demand_rates=rates,
        ambulance_departure_base_seconds=base_seconds,
        ambulance_departure_offset_min_seconds=offset_min,
        ambulance_departure_offset_max_seconds=offset_max,
        netconvert_options=tuple(payload.get("netconvert_options", ())),
    )


AREA_CONFIG: AreaConfig | None = None
NETWORK_DIR: Path
NETWORK_FILE: Path
OSM_FILE: Path
AGENTS_FILE: Path
AMBULANCE_ROUTES_FILE: Path
SINGLE_AMBULANCE_ROUTE_FILE: Path
DEMAND_DIR: Path
RESULTS_DIR: Path
CORRIDOR_DEMAND_RATE_FACTOR: float
AMBULANCE_BASE_DEPARTURE_SECONDS: float
AMBULANCE_DEPARTURE_OFFSET_MIN_SECONDS: float
AMBULANCE_DEPARTURE_OFFSET_MAX_SECONDS: float
SCENARIOS: dict[str, Scenario]


def configure_area(area_id: str | None = None) -> AreaConfig:
    """Select an area and refresh compatibility constants used by run modules."""
    global AREA_CONFIG
    global NETWORK_DIR, NETWORK_FILE, OSM_FILE, AGENTS_FILE
    global AMBULANCE_ROUTES_FILE, SINGLE_AMBULANCE_ROUTE_FILE, DEMAND_DIR
    global RESULTS_DIR, CORRIDOR_DEMAND_RATE_FACTOR
    global AMBULANCE_BASE_DEPARTURE_SECONDS
    global AMBULANCE_DEPARTURE_OFFSET_MIN_SECONDS
    global AMBULANCE_DEPARTURE_OFFSET_MAX_SECONDS, SCENARIOS

    area = load_area_config(area_id)
    AREA_CONFIG = area
    NETWORK_DIR = area.root
    NETWORK_FILE = area.network_file
    OSM_FILE = area.osm_file
    AGENTS_FILE = area.agents_file
    AMBULANCE_ROUTES_FILE = area.ambulance_routes_file
    SINGLE_AMBULANCE_ROUTE_FILE = area.single_ambulance_route_file
    DEMAND_DIR = area.demand_dir
    RESULTS_DIR = REPO_ROOT / "results" / "simulations" / area.area_id
    CORRIDOR_DEMAND_RATE_FACTOR = area.corridor_demand_rate_factor
    AMBULANCE_BASE_DEPARTURE_SECONDS = area.ambulance_departure_base_seconds
    AMBULANCE_DEPARTURE_OFFSET_MIN_SECONDS = (
        area.ambulance_departure_offset_min_seconds
    )
    AMBULANCE_DEPARTURE_OFFSET_MAX_SECONDS = (
        area.ambulance_departure_offset_max_seconds
    )
    SCENARIOS = {
        name: Scenario(name, rates) for name, rates in area.demand_rates.items()
    }
    return area


def current_area() -> AreaConfig:
    """Return the active area, selecting the only configured area if needed."""
    if AREA_CONFIG is None:
        return configure_area()
    return AREA_CONFIG


current_area()
