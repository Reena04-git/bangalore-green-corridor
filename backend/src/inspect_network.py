#!/usr/bin/env python3
"""Inspect the merged Whitefield SUMO network.

Prints every traffic light (one agent) and the five longest edges that
allow the SUMO vehicle class "emergency".
"""

import argparse
import sys
from pathlib import Path

DEFAULT_NET = (
    Path(__file__).resolve().parents[1]
    / "network"
    / "whitefield"
    / "whitefield_v2.net.xml"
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
    # withPrograms loads <tlLogic> phases. Connections are on by default,
    # which is what links each signal to its incoming edges.
    return sumolib.net.readNet(str(path), withPrograms=True)


def controlled_nodes(tls):
    nodes = {}
    for in_lane, _out_lane, _link_no in tls.getConnections():
        node = in_lane.getEdge().getToNode()
        nodes[node.getID()] = node
    return nodes


def is_traffic_light(tls):
    """True for intersection signals. Rail crossings also carry a tl id, but
    they have no program and are not agents in this project."""
    nodes = controlled_nodes(tls)
    if not nodes:
        return False
    return all(node.getType().startswith("traffic_light") for node in nodes.values())


def signal_coordinate(tls):
    """Mean junction coordinate of the nodes this signal controls.

    A joined signal (cluster_* / joinedS_*) can cover more than one node.
    """
    nodes = controlled_nodes(tls)
    if not nodes:
        return None
    x = sum(node.getCoord()[0] for node in nodes.values()) / len(nodes)
    y = sum(node.getCoord()[1] for node in nodes.values()) / len(nodes)
    return x, y


def phase_summary(tls):
    programs = tls.getPrograms()
    if not programs:
        return "0 (no program in the network file)"
    # programID "0" is the program netconvert writes and SUMO runs by default.
    if "0" in programs and len(programs) == 1:
        return str(len(programs["0"].getPhases()))
    parts = [
        f"{len(programs[pid].getPhases())} in program {pid}"
        for pid in sorted(programs)
    ]
    return "; ".join(parts)


def print_traffic_lights(net):
    all_signals = list(net.getTrafficLights())
    signals = sorted(
        (tls for tls in all_signals if is_traffic_light(tls)),
        key=lambda tls: tls.getID(),
    )
    rail = len(all_signals) - len(signals)
    print(f"Traffic lights: {len(signals)}")
    if rail:
        print(f"Rail crossings omitted (not traffic-light agents): {rail}")
    print()
    for tls in signals:
        coord = signal_coordinate(tls)
        if coord is None:
            latlon = "lat=n/a lon=n/a"
        else:
            lon, lat = net.convertXY2LonLat(coord[0], coord[1])
            latlon = f"lat={lat:.6f} lon={lon:.6f}"
        incoming = len(tls.getEdges())
        print(
            f"id={tls.getID()}  {latlon}  "
            f"incoming_edges={incoming}  phases={phase_summary(tls)}"
        )


def print_longest_emergency_edges(net, count=5):
    edges = [
        edge
        for edge in net.getEdges(withInternal=False)
        if edge.allows(EMERGENCY)
    ]
    edges.sort(key=lambda edge: edge.getLength(), reverse=True)
    shown = edges[:count]
    print()
    print(
        f"Longest edges allowing vehicle class '{EMERGENCY}': "
        f"{len(shown)} of {len(edges)}"
    )
    if not shown:
        print(f"No edge allows vehicle class '{EMERGENCY}'.")
        return
    for rank, edge in enumerate(shown, start=1):
        length_m = edge.getLength()
        print(
            f"{rank}. id={edge.getID()}  "
            f"length_m={length_m:.2f}  length_km={length_m / 1000:.3f}  "
            f"from={edge.getFromNode().getID()}  to={edge.getToNode().getID()}"
        )


def main():
    parser = argparse.ArgumentParser(
        description="List Whitefield traffic lights and the longest emergency edges."
    )
    parser.add_argument(
        "--net",
        default=str(DEFAULT_NET),
        help=f"SUMO .net.xml file (default: {DEFAULT_NET})",
    )
    args = parser.parse_args()

    net = load_net(args.net)
    print(f"Network: {Path(args.net).resolve()}")
    print_traffic_lights(net)
    print_longest_emergency_edges(net)


if __name__ == "__main__":
    main()
