#!/usr/bin/env python3
"""Shortest path between two edges on the merged Whitefield network.

The path is sumolib's shortest path (Dijkstra on edge length) for the
SUMO vehicle class "emergency", so footways and other edges an ambulance
cannot use are excluded. Length is geometric distance, in kilometres.
"""

import argparse
import sys
from pathlib import Path

DEFAULT_NET = (
    Path(__file__).resolve().parents[1]
    / "network"
    / "whitefield"
    / "whitefield_v3.net.xml"
)
EMERGENCY = "emergency"


def load_sumolib():
    try:
        import sumolib
    except ImportError:
        sys.exit(
            "Could not import sumolib. SUMO 1.25 is required and "
            "SUMO_HOME/tools must be on PYTHONPATH "
            "(export PYTHONPATH=\"$SUMO_HOME/tools:$PYTHONPATH\")."
        )
    return sumolib


def load_net(net_path):
    sumolib = load_sumolib()
    path = Path(net_path)
    if not path.is_file():
        sys.exit(f"Network file not found: {path}")
    return sumolib.net.readNet(str(path))


def require_edge(net, edge_id, role, vclass):
    try:
        edge = net.getEdge(edge_id)
    except KeyError:
        sys.exit(
            f"Unknown {role} edge '{edge_id}'. "
            "Use an edge id from the merged Whitefield .net.xml (not a junction id)."
        )
    if edge.getFunction():
        sys.exit(
            f"{role.capitalize()} edge '{edge_id}' is an internal edge "
            f"(function={edge.getFunction()}). Pass a normal road edge."
        )
    if not edge.allows(vclass):
        sys.exit(
            f"{role.capitalize()} edge '{edge_id}' does not allow "
            f"vehicle class '{vclass}'."
        )
    return edge


def traffic_lights_crossed(edges):
    """Signal ids in the order the route drives through them.

    A light is crossed at the junction between two consecutive edges,
    when the connection used there has a tl id on a traffic_light node.
    Rail crossings are omitted. The destination edge is not left, so a
    signal beyond its far end is not counted.
    """
    ordered = []
    previous = None
    for current, nxt in zip(edges, edges[1:]):
        hop_ids = []
        for conn in current.getConnections(nxt):
            tls_id = conn.getTLSID()
            if not tls_id or tls_id in hop_ids:
                continue
            if not conn.getJunction().getType().startswith("traffic_light"):
                continue
            hop_ids.append(tls_id)
        for tls_id in hop_ids:
            if tls_id != previous:
                ordered.append(tls_id)
                previous = tls_id
        if not hop_ids:
            previous = None
    return ordered


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Shortest emergency-vehicle path between two edges. "
            "Prints length in km and the traffic lights crossed, in order."
        )
    )
    parser.add_argument(
        "--origin",
        "-o",
        required=True,
        help="Origin edge id",
    )
    parser.add_argument(
        "--destination",
        "-d",
        required=True,
        help="Destination edge id",
    )
    parser.add_argument(
        "--net",
        default=str(DEFAULT_NET),
        help=f"SUMO .net.xml file (default: {DEFAULT_NET})",
    )
    parser.add_argument(
        "--vclass",
        default=EMERGENCY,
        help=f"SUMO vehicle class used for routing (default: {EMERGENCY})",
    )
    args = parser.parse_args()

    net = load_net(args.net)
    origin = require_edge(net, args.origin, "origin", args.vclass)
    destination = require_edge(net, args.destination, "destination", args.vclass)

    route, cost_m = net.getShortestPath(origin, destination, vClass=args.vclass)
    if not route:
        sys.exit(
            f"No path for vehicle class '{args.vclass}' from '{args.origin}' "
            f"to '{args.destination}'."
        )

    # getShortestPath's cost is the sum of edge lengths, in metres.
    length_m = cost_m

    lights = traffic_lights_crossed(route)
    print(f"Network: {Path(args.net).resolve()}")
    print(f"Vehicle class: {args.vclass}")
    print(f"Origin: {origin.getID()}")
    print(f"Destination: {destination.getID()}")
    print(f"Length: {length_m / 1000:.3f} km")
    print(f"Traffic lights crossed: {len(lights)}")
    if lights:
        for index, tls_id in enumerate(lights, start=1):
            print(f"{index}. {tls_id}")
    else:
        print("(none)")


if __name__ == "__main__":
    main()
