#!/usr/bin/env python3
"""Build real-junction agents from the Whitefield SUMO network."""

import argparse
import heapq
import itertools
import json
import math
import sys
from pathlib import Path
from typing import Any


DEFAULT_NET = (
    Path(__file__).resolve().parents[1]
    / "network"
    / "whitefield"
    / "whitefield_v3.net.xml"
)
DEFAULT_OUTPUT = (
    Path(__file__).resolve().parents[1]
    / "network"
    / "whitefield"
    / "agents.json"
)


def load_sumolib() -> Any:
    try:
        import sumolib
    except ImportError:
        sys.exit(
            "Could not import sumolib. SUMO 1.25 is required and "
            "SUMO_HOME/tools must be on PYTHONPATH."
        )
    return sumolib


def load_net(net_path: str | Path) -> Any:
    sumolib = load_sumolib()
    path = Path(net_path)
    if not path.is_file():
        sys.exit(f"Network file not found: {path}")
    return sumolib.net.readNet(str(path), withPrograms=True)


def vehicle_connections(tls: Any) -> list[tuple[Any, Any, int]]:
    connections = []
    for in_lane, out_lane, link_no in tls.getConnections():
        edge = in_lane.getEdge()
        if edge.allows("passenger") or edge.allows("private"):
            connections.append((in_lane, out_lane, link_no))
    return connections


def controlled_nodes(tls: Any) -> dict[str, Any]:
    nodes = {}
    for in_lane, _out_lane, _link_no in vehicle_connections(tls):
        node = in_lane.getEdge().getToNode()
        nodes[node.getID()] = node
    return nodes


def default_phase_count(tls: Any) -> int:
    programs = tls.getPrograms()
    if not programs:
        return 0
    if "0" in programs:
        return len(programs["0"].getPhases())
    return len(next(iter(programs.values())).getPhases())


def incoming_edges(tls: Any) -> list[str]:
    return sorted({
        in_lane.getEdge().getID()
        for in_lane, _out_lane, _link_no in vehicle_connections(tls)
    })


def has_conflicting_movement(tls: Any) -> bool:
    """Return whether a TLS allows competing vehicle movements simultaneously."""
    connections = vehicle_connections(tls)
    movement_targets = set()
    for _in_lane, out_lane, _link_no in connections:
        if out_lane is not None:
            movement_targets.add(out_lane.getEdge().getID())
    if len(movement_targets) <= 1:
        return False

    programs = tls.getPrograms()
    if not programs:
        return True
    default_program = programs.get("0") or next(iter(programs.values()))
    for phase in default_program.getPhases():
        if phase.state.count("G") + phase.state.count("g") >= 2:
            return True
    return False


def group_approaches(group: dict[str, Any]) -> list[str]:
    """Return unique incoming vehicle edges for every TLS in a group."""
    return sorted({
        edge
        for tls in group["tls"]
        for edge in incoming_edges(tls)
    })


def group_has_conflicting_movement(group: dict[str, Any]) -> bool:
    """Check all member programs for conflicting simultaneous green movements."""
    return any(has_conflicting_movement(tls) for tls in group["tls"])


def coordinate(
    net: Any, nodes: dict[str, Any]
) -> tuple[float, float] | None:
    if not nodes:
        return None
    x = sum(node.getCoord()[0] for node in nodes.values()) / len(nodes)
    y = sum(node.getCoord()[1] for node in nodes.values()) / len(nodes)
    lon, lat = net.convertXY2LonLat(x, y)
    return round(lat, 6), round(lon, 6)


def euclidean_m(net: Any, node_a: Any, node_b: Any) -> float:
    ax, ay = node_a.getCoord()
    bx, by = node_b.getCoord()
    return math.hypot(ax - bx, ay - by)


def clustered_tls(net: Any, tls_objects: list[Any]) -> list[dict[str, Any]]:
    """Single-linkage cluster all vehicle-connected TLS positions at 80 m."""
    groups = []
    for tls in tls_objects:
        nodes = controlled_nodes(tls)
        nearby = set()
        for index, group in enumerate(groups):
            if any(
                euclidean_m(net, node_a, node_b) <= 80.0
                for node_a in nodes.values()
                for node_b in group["nodes"].values()
            ):
                nearby.add(index)
        if not nearby:
            groups.append({"tls": [tls], "nodes": nodes})
            continue
        first = min(nearby)
        groups[first]["tls"].append(tls)
        groups[first]["nodes"].update(nodes)
        for index in sorted(nearby - {first}, reverse=True):
            groups[first]["tls"].extend(groups[index]["tls"])
            groups[first]["nodes"].update(groups[index]["nodes"])
            groups.pop(index)
    return groups


def shortest_path_between_groups(
    net: Any,
    source_id: str,
    source_nodes: dict[str, Any],
    target_id: str,
    target_nodes: dict[str, Any],
    controlled_node_ids: set[str],
) -> dict[str, Any] | None:
    """Find a passenger route that avoids all third-agent junctions."""
    starts = set(source_nodes)
    goals = set(target_nodes)
    forbidden = controlled_node_ids - starts - goals
    distances = {node_id: 0.0 for node_id in starts}
    previous: dict[str, tuple[str, Any]] = {}
    queue = [(0.0, node_id) for node_id in sorted(starts)]
    heapq.heapify(queue)

    while queue:
        distance, node_id = heapq.heappop(queue)
        if distance != distances.get(node_id):
            continue
        if node_id in goals:
            edge_ids = []
            current = node_id
            while current in previous:
                previous_node, edge = previous[current]
                edge_ids.append(edge.getID())
                current = previous_node
            edge_ids.reverse()
            return {
                "distance_m": distance,
                "path_from_agent_id": source_id,
                "path_to_agent_id": target_id,
                "edge_ids": edge_ids,
            }
        if node_id in forbidden:
            continue

        for edge in net.getNode(node_id).getOutgoing():
            if edge.getFunction() or not edge.allows("passenger"):
                continue
            next_node = edge.getToNode().getID()
            if next_node in forbidden:
                continue
            next_distance = distance + edge.getLength()
            if next_distance < distances.get(next_node, float("inf")):
                distances[next_node] = next_distance
                previous[next_node] = (node_id, edge)
                heapq.heappush(queue, (next_distance, next_node))
    return None


def relation_record(neighbour_id: str, path: dict[str, Any]) -> dict[str, Any]:
    """Create the same path summary on both ends of a symmetric relation."""
    return {
        "agent_id": neighbour_id,
        "distance_m": round(path["distance_m"], 2),
        "path_from_agent_id": path["path_from_agent_id"],
        "path_to_agent_id": path["path_to_agent_id"],
        "edge_ids": path["edge_ids"],
    }


def connect_agents(
    net: Any,
    groups: list[dict[str, Any]],
    agents: list[dict[str, Any]],
    maximum_distance_m: float = 3000.0,
) -> None:
    """Assign symmetric neighbours and nearest-path diagnostics to isolated agents."""
    controlled_node_ids = {
        node_id for group in groups for node_id in group["nodes"]
    }
    all_paths: dict[tuple[int, int], dict[str, Any]] = {}
    for (index_a, group_a), (index_b, group_b) in itertools.combinations(
        enumerate(groups), 2
    ):
        routes = [
            shortest_path_between_groups(
                net,
                agents[index_a]["agent_id"],
                group_a["nodes"],
                agents[index_b]["agent_id"],
                group_b["nodes"],
                controlled_node_ids,
            ),
            shortest_path_between_groups(
                net,
                agents[index_b]["agent_id"],
                group_b["nodes"],
                agents[index_a]["agent_id"],
                group_a["nodes"],
                controlled_node_ids,
            ),
        ]
        routes = [route for route in routes if route is not None]
        if not routes:
            continue
        path = min(routes, key=lambda route: route["distance_m"])
        all_paths[(index_a, index_b)] = path
        if path["distance_m"] <= maximum_distance_m:
            agents[index_a]["neighbours"].append(
                relation_record(agents[index_b]["agent_id"], path)
            )
            agents[index_b]["neighbours"].append(
                relation_record(agents[index_a]["agent_id"], path)
            )

    for index, agent in enumerate(agents):
        agent["neighbours"].sort(key=lambda neighbour: neighbour["agent_id"])
        if agent["neighbours"]:
            continue
        candidates = [
            (path, other_index)
            for (index_a, index_b), path in all_paths.items()
            if index in (index_a, index_b)
            for other_index in ({index_a, index_b} - {index})
        ]
        if candidates:
            path, nearest_index = min(
                candidates, key=lambda item: item[0]["distance_m"]
            )
            agent["nearest_agent"] = relation_record(
                agents[nearest_index]["agent_id"], path
            )
        else:
            agent["nearest_agent"] = None


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build agents.json from real traffic-light junctions."
    )
    parser.add_argument("--net", default=str(DEFAULT_NET))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args()

    net = load_net(args.net)
    all_tls = sorted(net.getTrafficLights(), key=lambda tls: tls.getID())

    excluded = []
    vehicle_tls = []
    for tls in all_tls:
        connections = vehicle_connections(tls)
        if not connections:
            excluded.append({
                "tls_id": tls.getID(),
                "reason": "no vehicle connections; pedestrian-only or non-vehicular crossing",
            })
        else:
            vehicle_tls.append(tls)

    groups = clustered_tls(net, vehicle_tls)
    passive = []
    controlled_groups = []
    print("Group classification checks:")
    for group in groups:
        group["tls"].sort(key=lambda tls: tls.getID())
        approaches = group_approaches(group)
        group["approaches"] = approaches
        conflicts = group_has_conflicting_movement(group)
        tls_ids = [tls.getID() for tls in group["tls"]]
        if len(approaches) == 1 and not conflicts:
            classification = "passive"
            for tls in group["tls"]:
                passive.append({
                    "tls_id": tls.getID(),
                    "reason": "group has one vehicle approach and no conflicting movement",
                })
        else:
            classification = "controlled"
            controlled_groups.append(group)
        print(
            f"- tls_ids={tls_ids} approaches={approaches} "
            f"approach_count={len(approaches)} conflict={conflicts} "
            f"classification={classification}"
        )

    agents = []
    for index, group in enumerate(controlled_groups, start=1):
        tls_objects = sorted(group["tls"], key=lambda tls: tls.getID())
        lat, lon = coordinate(net, group["nodes"])
        tls_ids = [tls.getID() for tls in tls_objects]
        incoming = {}
        for tls in tls_objects:
            incoming[tls.getID()] = incoming_edges(tls)
        agents.append({
            "agent_id": f"A{index:02d}",
            "tls_ids": tls_ids,
            "lat": lat,
            "lon": lon,
            "number_of_phases": {
                tls.getID(): default_phase_count(tls) for tls in tls_objects
            },
            "incoming_approaches": incoming,
            "number_of_approaches": len(group["approaches"]),
            "neighbours": [],
        })

    connect_agents(net, controlled_groups, agents)

    payload = {
        "agents": agents,
        "excluded_tls": excluded,
        "passive_tls": passive,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    print(f"Network: {Path(args.net).resolve()}")
    print(f"Output: {output.resolve()}")
    print(f"Controlled agent count: {len(agents)}")
    print(f"Excluded TLS count: {len(excluded)}")
    print(f"Passive TLS count: {len(passive)}")
    print("Excluded TLS:")
    for item in excluded:
        print(f"- {item['tls_id']}: {item['reason']}")
    print("Passive TLS:")
    for item in passive:
        print(f"- {item['tls_id']}: {item['reason']}")
    print("Agents:")
    for agent in agents:
        print(
            f"- {agent['agent_id']} tls_ids={','.join(agent['tls_ids'])} "
            f"lat={agent['lat']} lon={agent['lon']} "
            f"neighbours={[(item['agent_id'], item['distance_m']) for item in agent['neighbours']]}"
        )
    print("Neighbour table (agent | neighbour | distance_m):")
    for agent in agents:
        for neighbour in agent["neighbours"]:
            print(
                f"- {agent['agent_id']} | {neighbour['agent_id']} | "
                f"{neighbour['distance_m']}"
            )
        if not agent["neighbours"]:
            nearest = agent["nearest_agent"]
            if nearest is None:
                print(f"- {agent['agent_id']} | none reachable | n/a")
            else:
                print(
                    f"- {agent['agent_id']} | nearest {nearest['agent_id']} "
                    f"(outside 3000 m) | {nearest['distance_m']}"
                )


if __name__ == "__main__":
    main()
