#!/usr/bin/env python3
"""Search fast emergency routes from Whitefield road points to hospitals."""

from __future__ import annotations

import argparse
import gzip
import heapq
import json
import math
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
NETWORK_DIR = ROOT / "backend" / "network" / "whitefield"
OSM_FILE = NETWORK_DIR / "osm_bbox.osm.xml.gz"
NET_FILE = NETWORK_DIR / "whitefield_v3.net.xml"
AGENTS_FILE = NETWORK_DIR / "agents.json"
OUTPUT_FILE = NETWORK_DIR / "ambulance_routes.json"
VEHICLE_CLASS = "emergency"
ROAD_TYPES = {
    "highway.living_street",
    "highway.motorway",
    "highway.primary",
    "highway.residential",
    "highway.secondary",
    "highway.tertiary",
    "highway.trunk",
    "highway.unclassified",
}
HOSPITAL_IDS = {
    ("way", "598030834"),
    ("way", "1511814372"),
    ("way", "1072674743"),
    ("node", "3268435578"),
    ("relation", "4497967"),
    ("way", "124782791"),
    ("node", "1365797756"),
    ("way", "346449367"),
    ("way", "674106057"),
}


@dataclass(frozen=True)
class Hospital:
    osm_type: str
    osm_id: str
    name: str
    lat: float
    lon: float
    edge: Any
    x: float
    y: float
    edge_pos: float
    snap_distance_m: float


@dataclass(frozen=True)
class Origin:
    edge: Any
    x: float
    y: float
    lat: float
    lon: float
    edge_pos: float


def parse_hospitals(osm_path: Path) -> list[dict[str, Any]]:
    """Read only the nine explicitly selected OSM hospital objects."""
    nodes: dict[str, tuple[float, float]] = {}
    with gzip.open(osm_path, "rb") as source:
        for _, elem in ET.iterparse(source, events=("end",)):
            if elem.tag == "node":
                nodes[elem.attrib["id"]] = (
                    float(elem.attrib["lat"]),
                    float(elem.attrib["lon"]),
                )
            if elem.tag == "node":
                elem.clear()

    entities: dict[tuple[str, str], dict[str, Any]] = {}
    relation_way_refs: dict[tuple[str, str], list[str]] = {}
    with gzip.open(osm_path, "rb") as source:
        for _, elem in ET.iterparse(source, events=("end",)):
            key = (elem.tag, elem.attrib.get("id", ""))
            if elem.tag in {"node", "way", "relation"} and key in HOSPITAL_IDS:
                tags = {
                    child.attrib["k"]: child.attrib["v"]
                    for child in elem
                    if child.tag == "tag"
                }
                if tags.get("amenity") == "hospital" or tags.get("healthcare") == "hospital":
                    refs = [
                        child.attrib["ref"]
                        for child in elem
                        if child.tag == "nd"
                    ]
                    entity: dict[str, Any] = {
                        "osm_type": elem.tag,
                        "osm_id": key[1],
                        "name": tags.get("name", key[1]),
                        "refs": refs,
                    }
                    if elem.tag == "node":
                        entity["lat"], entity["lon"] = (
                            float(elem.attrib["lat"]),
                            float(elem.attrib["lon"]),
                        )
                    elif elem.tag == "relation":
                        relation_way_refs[key] = [
                            child.attrib["ref"]
                            for child in elem
                            if child.tag == "member"
                            and child.attrib.get("type") == "way"
                        ]
                    entities[key] = entity
            if elem.tag in {"node", "way", "relation"}:
                elem.clear()

    relation_members = {
        way_id
        for refs in relation_way_refs.values()
        for way_id in refs
    }
    if relation_members:
        with gzip.open(osm_path, "rb") as source:
            for _, elem in ET.iterparse(source, events=("end",)):
                if elem.tag == "way" and elem.attrib["id"] in relation_members:
                    refs = [
                        child.attrib["ref"]
                        for child in elem
                        if child.tag == "nd"
                    ]
                    for relation_key, members in relation_way_refs.items():
                        if elem.attrib["id"] in members:
                            entities[relation_key].setdefault("refs", []).extend(refs)
                if elem.tag == "way":
                    elem.clear()

    hospitals = []
    for key, entity in entities.items():
        if entity["osm_type"] == "node":
            lat, lon = entity["lat"], entity["lon"]
        else:
            coords = [nodes[ref] for ref in entity["refs"] if ref in nodes]
            if not coords:
                raise ValueError(f"No OSM nodes found for {key}")
            lat = sum(point[0] for point in coords) / len(coords)
            lon = sum(point[1] for point in coords) / len(coords)
        hospitals.append({**entity, "lat": lat, "lon": lon})
    missing = HOSPITAL_IDS - set(entities)
    if missing:
        raise ValueError(f"Selected hospital OSM objects missing: {sorted(missing)}")
    return sorted(hospitals, key=lambda hospital: hospital["name"])


def project_to_edge(edge: Any, x: float, y: float) -> tuple[float, float, float, float]:
    """Return distance, projected XY, and edge offset for the closest point."""
    shape = edge.getShape()
    best: tuple[float, float, float, float] | None = None
    traversed = 0.0
    geometric_length = sum(
        math.hypot(b[0] - a[0], b[1] - a[1])
        for a, b in zip(shape, shape[1:])
    )
    if not geometric_length:
        return math.hypot(shape[0][0] - x, shape[0][1] - y), shape[0][0], shape[0][1], 0.0
    for a, b in zip(shape, shape[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        segment_length = math.hypot(dx, dy)
        ratio = (
            max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / (segment_length**2)))
            if segment_length
            else 0.0
        )
        px, py = a[0] + ratio * dx, a[1] + ratio * dy
        distance = math.hypot(px - x, py - y)
        offset = edge.getLength() * (traversed + ratio * segment_length) / geometric_length
        if best is None or distance < best[0]:
            best = (distance, px, py, offset)
        traversed += segment_length
    assert best is not None
    return best


def point_at_edge_midpoint(edge: Any) -> tuple[float, float]:
    """Get XY at half the edge's geometric shape length."""
    shape = edge.getShape()
    lengths = [
        math.hypot(b[0] - a[0], b[1] - a[1])
        for a, b in zip(shape, shape[1:])
    ]
    target = sum(lengths) / 2
    traversed = 0.0
    for (ax, ay), (bx, by), segment_length in zip(shape, shape[1:], lengths):
        if traversed + segment_length >= target:
            ratio = (target - traversed) / segment_length if segment_length else 0.0
            return ax + ratio * (bx - ax), ay + ratio * (by - ay)
        traversed += segment_length
    return shape[-1]


def snap_hospitals(net: Any, osm_hospitals: list[dict[str, Any]]) -> list[Hospital]:
    emergency_edges = [
        edge
        for edge in net.getEdges(withInternal=False)
        if edge.allows(VEHICLE_CLASS) and edge.getSpeed() > 0
    ]
    snapped = []
    for hospital in osm_hospitals:
        x, y = net.convertLonLat2XY(hospital["lon"], hospital["lat"])
        best: tuple[float, Any, float, float, float] | None = None
        for edge in emergency_edges:
            distance, px, py, edge_pos = project_to_edge(edge, x, y)
            if best is None or distance < best[0]:
                best = (distance, edge, px, py, edge_pos)
        assert best is not None
        distance, edge, px, py, edge_pos = best
        snapped.append(
            Hospital(
                hospital["osm_type"],
                hospital["osm_id"],
                hospital["name"],
                hospital["lat"],
                hospital["lon"],
                edge,
                px,
                py,
                edge_pos,
                distance,
            )
        )
    return snapped


def build_origins(net: Any, agents: list[dict[str, Any]]) -> list[Origin]:
    """Use midpoint origins on allowed main-road edges, away from junctions."""
    agent_xy = [
        net.convertLonLat2XY(agent["lon"], agent["lat"])
        for agent in agents
    ]
    origins = []
    for edge in net.getEdges(withInternal=False):
        if (
            not edge.allows(VEHICLE_CLASS)
            or edge.getSpeed() <= 0
            or edge.getType() not in ROAD_TYPES
        ):
            continue
        x, y = point_at_edge_midpoint(edge)
        if any(math.hypot(x - ax, y - ay) < 150.0 for ax, ay in agent_xy):
            continue
        lon, lat = net.convertXY2LonLat(x, y)
        origins.append(Origin(edge, x, y, lat, lon, edge.getLength() / 2))
    return origins


def fastest_tree(net: Any, destination: Any) -> tuple[dict[Any, float], dict[Any, Any]]:
    """Compute free-flow travel times and next edges to one destination."""
    allowed = {
        edge
        for edge in net.getEdges(withInternal=False)
        if edge.allows(VEHICLE_CLASS) and edge.getSpeed() > 0
    }
    incoming: dict[Any, list[tuple[Any, float]]] = defaultdict(list)
    for edge in allowed:
        for next_edge, conns in edge.getAllowedOutgoing(VEHICLE_CLASS).items():
            if next_edge not in allowed:
                continue
            connector_cost = 0.0
            if net.hasInternal:
                costs = [
                    net.getInternalPath(conn, fastest=True)[1]
                    for conn in conns
                ]
                connector_cost = min(costs)
            incoming[next_edge].append((edge, connector_cost))

    times = {destination: destination.getLength() / destination.getSpeed()}
    next_edges: dict[Any, Any] = {}
    queue = [(times[destination], destination.getID(), destination)]
    while queue:
        cost, _, edge = heapq.heappop(queue)
        if cost != times.get(edge):
            continue
        for previous, connector_cost in incoming.get(edge, []):
            candidate = (
                previous.getLength() / previous.getSpeed()
                + connector_cost
                + cost
            )
            if candidate < times.get(previous, math.inf):
                times[previous] = candidate
                next_edges[previous] = edge
                heapq.heappush(queue, (candidate, previous.getID(), previous))
    return times, next_edges


def route_edges(origin: Any, destination: Any, next_edges: dict[Any, Any]) -> list[Any] | None:
    route = [origin]
    while route[-1] != destination:
        next_edge = next_edges.get(route[-1])
        if next_edge is None or len(route) > len(next_edges):
            return None
        route.append(next_edge)
    return route


def agents_on_route(route: list[Any], agents_by_tls: dict[str, str]) -> list[str]:
    result = []
    seen = set()
    for current, following in zip(route, route[1:]):
        for connection in current.getConnections(following):
            tls_id = connection.getTLSID()
            agent_id = agents_by_tls.get(tls_id)
            if agent_id and agent_id not in seen:
                seen.add(agent_id)
                result.append(agent_id)
    return result


def bearing_degrees(x1: float, y1: float, x2: float, y2: float) -> float:
    return math.degrees(math.atan2(y2 - y1, x2 - x1)) % 360


def angular_difference(left: float, right: float) -> float:
    return abs((left - right + 180) % 360 - 180)


def choose_routes(ranked: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not ranked:
        return []
    selected = [ranked[0]]
    for candidate in ranked[1:]:
        if len(selected) == 3:
            break
        if len(candidate["agents"]) < 3:
            continue
        diverse = True
        for previous in selected:
            if candidate["hospital"]["name"] == previous["hospital"]["name"]:
                if angular_difference(
                    candidate["bearing"], previous["bearing"]
                ) < 90:
                    diverse = False
                    break
        if diverse:
            selected.append(candidate)
    return selected


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--net", type=Path, default=NET_FILE)
    parser.add_argument("--osm", type=Path, default=OSM_FILE)
    parser.add_argument("--agents", type=Path, default=AGENTS_FILE)
    parser.add_argument("--output", type=Path, default=OUTPUT_FILE)
    args = parser.parse_args()

    try:
        import sumolib
    except ImportError:
        sys.exit(
            "Could not import sumolib. Set SUMO_HOME and add "
            "$SUMO_HOME/tools to PYTHONPATH."
        )

    net = sumolib.net.readNet(str(args.net))
    osm_hospitals = parse_hospitals(args.osm)
    agents_data = json.loads(args.agents.read_text(encoding="utf-8"))
    agents = agents_data["agents"]
    agents_by_tls = {
        tls_id: agent["agent_id"]
        for agent in agents
        for tls_id in agent["tls_ids"]
    }
    origins = build_origins(net, agents)
    hospitals = snap_hospitals(net, osm_hospitals)
    ranked: list[dict[str, Any]] = []
    pair_count = 0

    for hospital in hospitals:
        times, next_edges = fastest_tree(net, hospital.edge)
        for origin in origins:
            straight_distance = math.hypot(
                origin.x - hospital.x, origin.y - hospital.y
            )
            if not 2500 <= straight_distance <= 7000:
                continue
            if origin.edge not in times:
                continue
            route = route_edges(origin.edge, hospital.edge, next_edges)
            if not route:
                continue
            route_length = sum(edge.getLength() for edge in route)
            route_time = times[origin.edge]
            route_length -= origin.edge_pos
            route_time -= origin.edge_pos / origin.edge.getSpeed()
            destination_remainder = hospital.edge.getLength() - hospital.edge_pos
            route_length -= destination_remainder
            route_time -= destination_remainder / hospital.edge.getSpeed()
            ordered_agents = agents_on_route(route, agents_by_tls)
            bearing = bearing_degrees(
                hospital.x, hospital.y, origin.x, origin.y
            )
            ranked.append(
                {
                    "hospital": {
                        "osm_type": hospital.osm_type,
                        "osm_id": hospital.osm_id,
                        "name": hospital.name,
                    },
                    "origin_edge": origin.edge.getID(),
                    "destination_edge": hospital.edge.getID(),
                    "origin_lat": origin.lat,
                    "origin_lon": origin.lon,
                    "destination_lat": net.convertXY2LonLat(
                        hospital.x, hospital.y
                    )[1],
                    "destination_lon": net.convertXY2LonLat(
                        hospital.x, hospital.y
                    )[0],
                    "hospital_lat": hospital.lat,
                    "hospital_lon": hospital.lon,
                    "hospital_snap_distance_m": hospital.snap_distance_m,
                    "origin_straight_distance_km": straight_distance / 1000,
                    "length_km": route_length / 1000,
                    "travel_time_s": route_time,
                    "agents": ordered_agents,
                    "route_edges": [edge.getID() for edge in route],
                    "bearing": bearing,
                }
            )
            pair_count += 1

    ranked.sort(
        key=lambda route: (
            -len(route["agents"]),
            route["travel_time_s"],
            route["length_km"],
            route["hospital"]["name"],
            route["origin_edge"],
        )
    )
    selected = choose_routes(ranked)
    print(f"Candidate hospitals snapped: {len(hospitals)}")
    print(f"Eligible main-road origin edges: {len(origins)}")
    print(f"Reachable origin/hospital pairs in distance range: {pair_count}")
    print(f"Maximum distinct controlled agents: {len(ranked[0]['agents']) if ranked else 0}")
    top_ten = []
    for route in ranked:
        x, y = net.convertLonLat2XY(route["origin_lon"], route["origin_lat"])
        if all(
            math.hypot(
                x - net.convertLonLat2XY(
                    previous["origin_lon"], previous["origin_lat"]
                )[0],
                y - net.convertLonLat2XY(
                    previous["origin_lon"], previous["origin_lat"]
                )[1],
            )
            >= 500
            for previous in top_ten
        ):
            top_ten.append(route)
        if len(top_ten) == 10:
            break
    print(
        "Top 10 spatially spread pairs (ranked by distinct agent count "
        "descending, free-flow time ascending; origins >=500 m apart):"
    )
    for rank, route in enumerate(top_ten, start=1):
        print(
            f"{rank:2}. {route['hospital']['name']} | "
            f"origin={route['origin_edge']} "
            f"lat={route['origin_lat']:.6f} lon={route['origin_lon']:.6f} | "
            f"length={route['length_km']:.3f} km | "
            f"time={route['travel_time_s']:.1f} s | "
            f"agents={len(route['agents'])} [{', '.join(route['agents'])}]"
        )

    saved = []
    for index, route in enumerate(selected, start=1):
        saved.append(
            {
                "id": f"route_{index}",
                "origin_edge": route["origin_edge"],
                "origin_lat": round(route["origin_lat"], 7),
                "origin_lon": round(route["origin_lon"], 7),
                "destination_edge": route["destination_edge"],
                "destination_lat": round(route["destination_lat"], 7),
                "destination_lon": round(route["destination_lon"], 7),
                "hospital": route["hospital"],
                "hospital_lat": round(route["hospital_lat"], 7),
                "hospital_lon": round(route["hospital_lon"], 7),
                "hospital_snap_distance_m": round(
                    route["hospital_snap_distance_m"], 2
                ),
                "origin_straight_distance_km": round(
                    route["origin_straight_distance_km"], 3
                ),
                "ordered_agents": route["agents"],
                "agent_count": len(route["agents"]),
                "length_km": round(route["length_km"], 3),
                "travel_time_s": round(route["travel_time_s"], 1),
                "route_edges": route["route_edges"],
            }
        )
        print(
            f"SELECTED {index}: {route['hospital']['name']} "
            f"origin={route['origin_edge']} "
            f"agents={len(route['agents'])} [{', '.join(route['agents'])}]"
        )
    args.output.write_text(
        json.dumps(
            {
                "network": str(args.net.relative_to(ROOT)),
                "vehicle_class": VEHICLE_CLASS,
                "search": {
                    "origin_road_types": sorted(ROAD_TYPES),
                    "origin_agent_junction_clearance_m": 150,
                    "hospital_distance_range_km": [2.5, 7.0],
                    "travel_time_method": "SUMO edge length / free-flow speed",
                    "ranking": "distinct agents descending, then free-flow travel time ascending",
                },
                "routes": saved,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"Saved {len(saved)} routes to {args.output}")


if __name__ == "__main__":
    main()
