"""Generate deterministic, network-wide SUMO route files."""

from __future__ import annotations

import json
import math
import os
import random
import sys
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.src import config


VEHICLE_CLASSES = {
    "car": "passenger",
    "motorcycle": "motorcycle",
    "bus": "bus",
    "auto": "taxi",
}
ROUTE_POOL_SIZE = 24
MIN_OD_DISTANCE_M = 1500.0
MAX_OD_DISTANCE_M = 9000.0


@dataclass(frozen=True)
class DemandFile:
    """Generated route file and its reproducible demand metadata."""

    path: Path
    planned_vehicle_count: int
    origin_destination_pairs: int
    ambulance_included: bool
    ambulance_departure_s: float | None
    planned_corridor_vehicle_count: int
    corridor_flow_rates_vehicles_per_hour: dict[str, float]


def ambulance_departure_for_seed(seed: int) -> float:
    """Return the deterministic ambulance departure for a simulation seed."""
    if seed < 0:
        raise ValueError("seed must be a non-negative integer")
    rng = random.Random(f"{seed}:ambulance-departure")
    return config.AMBULANCE_BASE_DEPARTURE_SECONDS + rng.uniform(
        config.AMBULANCE_DEPARTURE_OFFSET_MIN_SECONDS,
        config.AMBULANCE_DEPARTURE_OFFSET_MAX_SECONDS,
    )


def _sumolib() -> Any:
    """Load sumolib using the configured SUMO installation."""
    sumo_home = os.environ.get("SUMO_HOME")
    if sumo_home:
        tools = str(Path(sumo_home) / "tools")
        if tools not in sys.path:
            sys.path.insert(0, tools)
    try:
        import sumolib
    except ImportError as error:
        raise RuntimeError(
            "sumolib is unavailable. Set SUMO_HOME or install SUMO tools."
        ) from error

    return sumolib


def _position_on_edge(net: Any, edge: Any, lat: float, lon: float) -> float:
    """Project a geographic point onto an edge and return its longitudinal position."""
    target_x, target_y = net.convertLonLat2XY(lon, lat)
    shape = edge.getShape()
    best_distance = float("inf")
    best_position = 0.0
    distance_before_segment = 0.0
    for start, end in zip(shape, shape[1:]):
        segment_x = end[0] - start[0]
        segment_y = end[1] - start[1]
        segment_length = (segment_x**2 + segment_y**2) ** 0.5
        if segment_length == 0:
            continue
        fraction = max(
            0.0,
            min(
                1.0,
                (
                    (target_x - start[0]) * segment_x
                    + (target_y - start[1]) * segment_y
                )
                / (segment_length**2),
            ),
        )
        projected_x = start[0] + fraction * segment_x
        projected_y = start[1] + fraction * segment_y
        distance = (
            (target_x - projected_x) ** 2 + (target_y - projected_y) ** 2
        ) ** 0.5
        if distance < best_distance:
            best_distance = distance
            best_position = distance_before_segment + fraction * segment_length
        distance_before_segment += segment_length
    return min(best_position, float(edge.getLength()))


def _edge_midpoint(edge: Any) -> tuple[float, float]:
    shape = edge.getShape()
    middle = shape[len(shape) // 2]
    return float(middle[0]), float(middle[1])


def _candidate_edges(net: Any, vehicle_class: str) -> list[Any]:
    return [
        edge
        for edge in net.getEdges()
        if not edge.getID().startswith(":")
        and edge.allows(vehicle_class)
        and len(edge.getShape()) > 0
    ]


def _build_route_pool(
    net: Any,
    vehicle_class: str,
    rng: random.Random,
    count: int = ROUTE_POOL_SIZE,
) -> list[tuple[str, ...]]:
    candidates = _candidate_edges(net, vehicle_class)
    if len(candidates) < 2:
        raise ValueError(f"No usable edges for vehicle class {vehicle_class}")

    points = {edge.getID(): _edge_midpoint(edge) for edge in candidates}
    min_x = min(point[0] for point in points.values())
    max_x = max(point[0] for point in points.values())
    min_y = min(point[1] for point in points.values())
    max_y = max(point[1] for point in points.values())
    grid_size = 5
    cells: dict[tuple[int, int], list[Any]] = {}
    for edge in candidates:
        x, y = points[edge.getID()]
        cell_x = min(grid_size - 1, int((x - min_x) / max(max_x - min_x, 1) * grid_size))
        cell_y = min(grid_size - 1, int((y - min_y) / max(max_y - min_y, 1) * grid_size))
        cells.setdefault((cell_x, cell_y), []).append(edge)
    occupied_cells = list(cells)
    rng.shuffle(occupied_cells)
    routes: list[tuple[str, ...]] = []
    seen: set[tuple[str, ...]] = set()
    attempts = 0
    while len(routes) < count and attempts < count * 250:
        attempts += 1
        origin_cell = occupied_cells[(attempts - 1) % len(occupied_cells)]
        origin = rng.choice(cells[origin_cell])
        origin_x, origin_y = points[origin.getID()]
        possible_destinations = [
            edge
            for edge in candidates
            if MIN_OD_DISTANCE_M
            <= (
                (points[edge.getID()][0] - origin_x) ** 2
                + (points[edge.getID()][1] - origin_y) ** 2
            )
            ** 0.5
            <= MAX_OD_DISTANCE_M
        ]
        if not possible_destinations:
            continue
        destination = rng.choice(possible_destinations)
        if origin.getID() == destination.getID():
            continue
        path, _cost = net.getShortestPath(
            origin, destination, vClass=vehicle_class
        )
        if not path:
            continue
        route = tuple(edge.getID() for edge in path)
        if route not in seen and len(route) > 1:
            routes.append(route)
            seen.add(route)
    if len(routes) < 4:
        raise RuntimeError(
            f"Could only build {len(routes)} {vehicle_class} OD routes"
        )
    return routes


def _add_vehicle_types(root: ET.Element) -> None:
    definitions = (
        ("car", "passenger", "4.5", "1.8", "13.89", "passenger"),
        ("motorcycle", "motorcycle", "2.2", "2.5", "13.89", "motorcycle"),
        ("bus", "bus", "12.0", "1.0", "13.89", "bus"),
        ("auto", "taxi", "2.8", "1.8", "13.89", "taxi"),
    )
    for type_id, vclass, length, accel, max_speed, shape in definitions:
        ET.SubElement(
            root,
            "vType",
            {
                "id": type_id,
                "vClass": vclass,
                "length": length,
                "accel": accel,
                "decel": "4.5",
                "sigma": "0",
                "speedFactor": "1",
                "speedDev": "0",
                "maxSpeed": max_speed,
                "guiShape": shape,
            },
        )
    ET.SubElement(
        root,
        "vType",
        {
            "id": "ambulance_type",
            "vClass": "emergency",
            "length": "5.5",
            "accel": "2.5",
            "decel": "4.5",
            "emergencyDecel": "8",
            "sigma": "0",
            "speedFactor": "1",
            "speedDev": "0",
            "maxSpeed": "16.67",
            "guiShape": "emergency",
        },
    )


def _load_ambulance_route(route_id: int) -> dict[str, Any]:
    payload = json.loads(config.AMBULANCE_ROUTES_FILE.read_text(encoding="utf-8"))
    routes = payload["routes"]
    if route_id < 1 or route_id > len(routes):
        raise ValueError(f"Unknown ambulance route ID: {route_id}")
    return routes[route_id - 1]


def generate_demand_file(
    scenario_name: str,
    seed: int,
    ambulance: bool = False,
    route_id: int = 1,
    ambulance_departure_seconds: float | None = None,
) -> DemandFile:
    """Write deterministic scenario demand with a broad set of valid OD paths."""
    if scenario_name not in config.SCENARIOS:
        raise ValueError(f"Unknown scenario: {scenario_name}")
    if seed < 0:
        raise ValueError("seed must be a non-negative integer")
    if ambulance_departure_seconds is not None and (
        not math.isfinite(ambulance_departure_seconds)
        or ambulance_departure_seconds < 0
    ):
        raise ValueError(
            "ambulance_departure_seconds must be a finite non-negative value"
        )
    scenario = config.SCENARIOS[scenario_name]
    config.DEMAND_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{scenario_name}_seed_{seed}"
    if ambulance:
        filename += f"_route_{route_id}_ambulance"
        if ambulance_departure_seconds is not None:
            filename += f"_depart_{ambulance_departure_seconds:g}"
    destination_path = config.DEMAND_DIR / f"{filename}.rou.xml"

    sumolib = _sumolib()
    net = sumolib.net.readNet(str(config.NETWORK_FILE), withInternal=False)
    rng = random.Random(seed)
    route_root = ET.Element("routes")
    _add_vehicle_types(route_root)
    planned_vehicles: list[tuple[float, str, str, str]] = []
    total_pairs = 0
    route_index = 0
    depart_position = 0.0
    arrival_position = 0.0
    planned_ambulance_departure = None
    planned_corridor_vehicle_count = 0

    corridor_route = _load_ambulance_route(route_id)
    corridor_edges = tuple(corridor_route["route_edges"])
    corridor_origin = net.getEdge(corridor_route["origin_edge"])
    corridor_destination = net.getEdge(corridor_route["destination_edge"])
    corridor_depart_position = _position_on_edge(
        net,
        corridor_origin,
        float(corridor_route["origin_lat"]),
        float(corridor_route["origin_lon"]),
    )
    corridor_arrival_position = _position_on_edge(
        net,
        corridor_destination,
        float(corridor_route["destination_lat"]),
        float(corridor_route["destination_lon"]),
    )

    for demand_class, rate in scenario.flow_rates_vehicles_per_hour.items():
        sumo_class = VEHICLE_CLASSES[demand_class]
        routes = _build_route_pool(
            net,
            sumo_class,
            random.Random(f"{seed}:{demand_class}"),
        )
        total_pairs += len(routes)
        rate_per_route = rate / len(routes)
        for route in routes:
            route_id_xml = f"od_{demand_class}_{route_index}"
            route_index += 1
            ET.SubElement(
                route_root,
                "route",
                {"id": route_id_xml, "edges": " ".join(route)},
            )
            departure = config.DEMAND_START_SECONDS + rng.expovariate(
                rate_per_route / 3600.0
            )
            while departure < config.DEMAND_END_SECONDS:
                vehicle_id = f"{demand_class}_{len(planned_vehicles):06d}"
                planned_vehicles.append(
                    (departure, vehicle_id, demand_class, route_id_xml)
                )
                departure += rng.expovariate(rate_per_route / 3600.0)

    corridor_flow_rates = {
        demand_class: rate * config.CORRIDOR_DEMAND_RATE_FACTOR
        for demand_class, rate in scenario.flow_rates_vehicles_per_hour.items()
    }
    for demand_class, corridor_rate in corridor_flow_rates.items():
        sumo_class = VEHICLE_CLASSES[demand_class]
        if any(not net.getEdge(edge_id).allows(sumo_class) for edge_id in corridor_edges):
            raise ValueError(
                f"Ambulance route {route_id} contains edges not allowed for "
                f"vehicle class {sumo_class}"
            )
        for from_edge, to_edge in zip(corridor_edges, corridor_edges[1:]):
            outgoing = net.getEdge(from_edge).getOutgoing()
            connections = outgoing.get(net.getEdge(to_edge), [])
            if not any(
                connection.allows(sumo_class) for connection in connections
            ):
                raise ValueError(
                    f"Ambulance route {route_id} has a disconnected edge pair "
                    f"for vehicle class {sumo_class}: {from_edge} -> {to_edge}"
                )
        corridor_route_id = f"corridor_{demand_class}"
        ET.SubElement(
            route_root,
            "route",
            {"id": corridor_route_id, "edges": " ".join(corridor_edges)},
        )
        flow_rng = random.Random(f"{seed}:corridor:{demand_class}")
        departure = config.DEMAND_START_SECONDS + flow_rng.expovariate(
            corridor_rate / 3600.0
        )
        while departure < config.DEMAND_END_SECONDS:
            vehicle_id = (
                f"corridor_{demand_class}_{planned_corridor_vehicle_count:06d}"
            )
            planned_vehicles.append(
                (departure, vehicle_id, demand_class, corridor_route_id)
            )
            planned_corridor_vehicle_count += 1
            departure += flow_rng.expovariate(corridor_rate / 3600.0)
        total_pairs += 1

    if ambulance:
        planned_ambulance_departure = (
            ambulance_departure_for_seed(seed)
            if ambulance_departure_seconds is None
            else ambulance_departure_seconds
        )
        route = corridor_route
        edges = route["route_edges"]
        if edges[0] != route["origin_edge"] or edges[-1] != route["destination_edge"]:
            raise ValueError(
                f"Ambulance route {route_id} edges do not match its endpoints"
            )
        depart_position = corridor_depart_position
        arrival_position = corridor_arrival_position
        ET.SubElement(
            route_root,
            "route",
            {"id": f"ambulance_route_{route_id}", "edges": " ".join(edges)},
        )
        planned_vehicles.append(
            (
                float(planned_ambulance_departure),
                config.AMBULANCE_VEHICLE_ID,
                "ambulance_type",
                f"ambulance_route_{route_id}",
            )
        )

    for departure, vehicle_id, type_id, route_id_xml in sorted(planned_vehicles):
        attributes = {
            "id": vehicle_id,
            "type": type_id,
            "route": route_id_xml,
            "depart": (
                f"{departure:.6f}"
                if vehicle_id == config.AMBULANCE_VEHICLE_ID
                else f"{departure:.2f}"
            ),
            "departLane": "best",
            "departSpeed": "0",
        }
        if vehicle_id == config.AMBULANCE_VEHICLE_ID:
            attributes["departPos"] = f"{depart_position:.2f}"
            attributes["arrivalPos"] = f"{arrival_position:.2f}"
        elif vehicle_id.startswith("corridor_"):
            attributes["departPos"] = f"{corridor_depart_position:.2f}"
            attributes["arrivalPos"] = f"{corridor_arrival_position:.2f}"
        ET.SubElement(
            route_root,
            "vehicle",
            attributes,
        )

    ET.indent(route_root, space="  ")
    with tempfile.NamedTemporaryFile(
        dir=config.DEMAND_DIR,
        prefix=f"{filename}.",
        suffix=".tmp",
        delete=False,
    ) as temporary_file:
        temporary_path = Path(temporary_file.name)
    try:
        ET.ElementTree(route_root).write(
            temporary_path,
            encoding="utf-8",
            xml_declaration=True,
        )
        os.replace(temporary_path, destination_path)
    finally:
        temporary_path.unlink(missing_ok=True)
    return DemandFile(
        path=destination_path,
        planned_vehicle_count=len(planned_vehicles),
        origin_destination_pairs=total_pairs,
        ambulance_included=ambulance,
        ambulance_departure_s=planned_ambulance_departure,
        planned_corridor_vehicle_count=planned_corridor_vehicle_count,
        corridor_flow_rates_vehicles_per_hour=corridor_flow_rates,
    )
