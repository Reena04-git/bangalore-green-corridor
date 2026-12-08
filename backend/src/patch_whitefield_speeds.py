#!/usr/bin/env python3
"""Apply documented urban speed caps to a copy of the Whitefield network."""

from __future__ import annotations

import argparse
import gzip
import math
import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from decimal import Decimal, ROUND_DOWN
from pathlib import Path
from typing import TextIO
from xml.sax.saxutils import quoteattr

ROOT = Path(__file__).resolve().parents[2]
NETWORK_DIR = ROOT / "backend" / "network" / "whitefield"
DEFAULT_SOURCE = NETWORK_DIR / "whitefield_v2.net.xml"
DEFAULT_OSM = NETWORK_DIR / "osm_bbox.osm.xml.gz"
DEFAULT_OUTPUT = NETWORK_DIR / "whitefield_v3.net.xml"
ROAD_SPEED_CAPS_KMH = {
    "highway.primary": 45,
    "highway.primary_link": 45,
    "highway.trunk": 50,
    "highway.trunk_link": 50,
    "highway.secondary": 40,
    "highway.secondary_link": 40,
    "highway.tertiary": 30,
    "highway.tertiary_link": 30,
    "highway.residential": 30,
    "highway.unclassified": 30,
    "highway.road": 30,
    "highway.living_street": 20,
}
EXPRESSWAY_CLASSES = {"motorway", "motorway_link"}
AFFIRMATIVE = {"yes", "true", "1"}
MAXSPEED_PATTERN = re.compile(
    r"^\s*(\d+(?:\.\d+)?)\s*([a-zA-Z/]+)?\s*$"
)
FLYOVER_PATTERN = re.compile(r"\b(flyover|expressway)\b", re.IGNORECASE)
XSI_NAMESPACE = "http://www.w3.org/2001/XMLSchema-instance"


def load_osm_ways(osm_path: Path) -> dict[str, dict[str, str]]:
    """Return OSM highway-way tags indexed by the OSM way id."""
    ways: dict[str, dict[str, str]] = {}
    with gzip.open(osm_path, "rb") as source:
        for _, element in ET.iterparse(source, events=("end",)):
            if element.tag == "way":
                tags = {
                    child.attrib["k"]: child.attrib["v"]
                    for child in element
                    if child.tag == "tag"
                }
                if "highway" in tags:
                    ways[element.attrib["id"]] = tags
            if element.tag in {"node", "way", "relation"}:
                element.clear()
    return ways


def edge_osm_way_id(edge_id: str) -> str:
    """Get the OSM way id from a normal SUMO edge id."""
    return edge_id.split("#", 1)[0].lstrip("-")


def parse_maxspeed_kmh(value: str | None) -> float | None:
    """Parse a numeric OSM maxspeed value, including mph values."""
    if not value:
        return None
    match = MAXSPEED_PATTERN.match(value)
    if not match:
        return None
    speed = float(match.group(1))
    unit = (match.group(2) or "").lower()
    if unit in {"mph", "mi/h"}:
        speed *= 1.609344
    elif unit not in {"", "km/h", "kmh", "kph"}:
        return None
    return speed


def is_genuine_expressway_or_flyover(
    highway: str, tags: dict[str, str]
) -> bool:
    """Identify explicitly tagged motorway or named elevated flyover segments."""
    if highway in EXPRESSWAY_CLASSES or tags.get("expressway", "").lower() in AFFIRMATIVE:
        return True
    names = " ".join(
        tags.get(key, "")
        for key in ("name", "official_name", "alt_name")
    )
    return (
        tags.get("bridge", "").lower() in AFFIRMATIVE
        and FLYOVER_PATTERN.search(names) is not None
    )


def speed_cap_kmh(
    edge_type: str, tags: dict[str, str] | None
) -> int | None:
    """Return the urban cap for an edge, including the 60 km/h exception."""
    highway = (
        tags.get("highway")
        if tags is not None
        else edge_type.removeprefix("highway.")
    )
    if highway is None:
        highway = edge_type.removeprefix("highway.")
    if is_genuine_expressway_or_flyover(highway, tags or {}):
        return 60
    return ROAD_SPEED_CAPS_KMH.get(f"highway.{highway}")


def kmh_to_mps_below_cap(speed_kmh: float) -> float:
    """Convert km/h to a decimal m/s value rounded down at nanosecond precision."""
    value = Decimal(str(speed_kmh)) / Decimal("3.6")
    return float(value.quantize(Decimal("0.000000001"), rounding=ROUND_DOWN))


def print_diagnostic(
    output: TextIO,
    source_lane_km: dict[str, float],
    high_speed_by_type: dict[str, float],
    top_roads: dict[tuple[str, str], float],
    high_speed_examples: dict[str, set[tuple[str, str, str, str, str]]],
) -> None:
    """Print speed-source attribution collected from the source network."""
    total = sum(source_lane_km.values())
    print("Source road lanes above 60 km/h (rail excluded):", file=output)
    for source, lane_km in sorted(
        source_lane_km.items(), key=lambda item: (-item[1], item[0])
    ):
        share = lane_km / total * 100 if total else 0
        print(f"- {source}: {lane_km:.3f} lane-km ({share:.2f}%)", file=output)
    print("Top OSM highway types above 60 km/h:", file=output)
    for highway, lane_km in sorted(
        high_speed_by_type.items(), key=lambda item: (-item[1], item[0])
    )[:10]:
        print(f"- {highway}: {lane_km:.3f} lane-km", file=output)
    print("Top named roads above 60 km/h:", file=output)
    for (name, highway), lane_km in sorted(
        top_roads.items(), key=lambda item: (-item[1], item[0])
    )[:10]:
        print(f"- {name} [{highway}]: {lane_km:.3f} lane-km", file=output)
    print("Example edges above 60 km/h:", file=output)
    for highway in sorted(high_speed_examples):
        for edge_id, name, speed, maxspeed, _source in sorted(
            high_speed_examples[highway]
        )[:2]:
            print(
                f"- {edge_id} | {highway} | {name} | "
                f"{speed} km/h | maxspeed={maxspeed}",
                file=output,
            )
    tagged_examples = sorted(
        (highway, *example)
        for highway, examples in high_speed_examples.items()
        for example in examples
    )
    for label, examples in (
        (
            "Flyover/expressway examples:",
            [
                example
                for example in tagged_examples
                if FLYOVER_PATTERN.search(example[2])
            ],
        ),
        (
            "Explicit maxspeed examples:",
            [example for example in tagged_examples if example[4] != "(none)"],
        ),
    ):
        print(label, file=output)
        for highway, edge_id, name, speed, maxspeed, _source in examples[:5]:
            print(
                f"- {edge_id} | {highway} | {name} | "
                f"{speed} km/h | maxspeed={maxspeed}",
                file=output,
            )


def patch_type(element: ET.Element) -> bool:
    """Set a road type's default speed to its urban cap when capped."""
    cap = ROAD_SPEED_CAPS_KMH.get(element.get("id", ""))
    if cap is None:
        return False
    old_speed_text = element.get("speed")
    if old_speed_text is None:
        return False
    old_speed = float(old_speed_text)
    new_speed = min(old_speed, kmh_to_mps_below_cap(cap))
    if new_speed >= old_speed:
        return False
    element.set("speed", f"{new_speed:.9f}")
    return True


def root_opening_tag(root: ET.Element) -> str:
    """Serialize a root start tag without buffering parsed child elements."""
    namespace_used = any(
        attribute.startswith(f"{{{XSI_NAMESPACE}}}")
        for attribute in root.attrib
    )
    attributes = []
    if namespace_used:
        attributes.append(f"xmlns:xsi={quoteattr(XSI_NAMESPACE)}")
    for key, value in root.attrib.items():
        if key.startswith(f"{{{XSI_NAMESPACE}}}"):
            key = f"xsi:{key.split('}', 1)[1]}"
        attributes.append(f"{key}={quoteattr(value)}")
    return f"<{root.tag} {' '.join(attributes)}>"


def patch_edge(
    element: ET.Element,
    ways: dict[str, dict[str, str]],
    source_lane_km: dict[str, float],
    high_speed_by_type: dict[str, float],
    top_roads: dict[tuple[str, str], float],
    high_speed_examples: dict[str, set[tuple[str, str, str, str, str]]],
    stats: dict[str, float],
) -> None:
    """Apply class, OSM maxspeed, and identified-flyover limits to an edge."""
    edge_id = element.get("id", "")
    edge_type = element.get("type", "")
    tags = ways.get(edge_osm_way_id(edge_id))
    cap = speed_cap_kmh(edge_type, tags)
    if cap is None:
        return

    highway = (
        tags.get("highway")
        if tags is not None
        else edge_type.removeprefix("highway.")
    )
    highway = highway or edge_type
    exception = is_genuine_expressway_or_flyover(highway, tags or {})
    explicit_speed = parse_maxspeed_kmh(tags.get("maxspeed")) if tags else None
    final_cap = kmh_to_mps_below_cap(cap)
    explicit_limit = (
        kmh_to_mps_below_cap(explicit_speed)
        if explicit_speed is not None
        else math.inf
    )
    for lane in element.findall("lane"):
        old_speed_text = lane.get("speed")
        old_speed = float(old_speed_text) if old_speed_text else None
        if old_speed is None:
            continue
        length = float(lane.get("length", "0"))
        if old_speed * 3.6 > 60.0:
            source = (
                "explicit OSM maxspeed"
                if tags is not None and tags.get("maxspeed")
                else "SUMO road-class/default"
            )
            if not edge_type.startswith("railway."):
                source_lane_km[source] += length / 1000
                high_speed_by_type[highway] += length / 1000
                name = (tags or {}).get("name", "(unnamed)")
                top_roads[(name, highway)] += length / 1000
                high_speed_examples[highway].add(
                    (
                        edge_id,
                        name,
                        f"{old_speed * 3.6:.2f}",
                        (tags or {}).get("maxspeed", "(none)"),
                        source,
                    )
                )
        cap_for_edge = min(final_cap, explicit_limit)
        new_speed = min(old_speed, cap_for_edge)
        if new_speed < old_speed - 1e-9:
            stats["changed_lanes"] += 1
            stats["changed_lane_km"] += length / 1000
            if exception:
                stats["exception_lane_km"] += length / 1000
        if old_speed * 3.6 > 60.0 and not edge_type.startswith("railway."):
            stats["road_lane_km_above_60_before"] += length / 1000
        if new_speed * 3.6 > 60.0 and not edge_type.startswith("railway."):
            stats["road_lane_km_above_60_after"] += length / 1000
        lane.set("speed", f"{new_speed:.9f}")


def write_patched_network(
    source_path: Path,
    output_path: Path,
    ways: dict[str, dict[str, str]],
) -> dict[str, float]:
    """Stream a patched XML copy, preserving network topology and controls."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        newline="\n",
        dir=output_path.parent,
        prefix=f"{output_path.name}.",
        suffix=".tmp",
        delete=False,
    )
    temporary_path = Path(handle.name)
    source_lane_km: dict[str, float] = defaultdict(float)
    high_speed_by_type: dict[str, float] = defaultdict(float)
    top_roads: dict[tuple[str, str], float] = defaultdict(float)
    high_speed_examples: dict[
        str, set[tuple[str, str, str, str, str]]
    ] = defaultdict(set)
    stats: dict[str, float] = defaultdict(float)
    ET.register_namespace("xsi", "http://www.w3.org/2001/XMLSchema-instance")

    try:
        with handle, source_path.open("rb") as source:
            depth = 0
            root: ET.Element | None = None
            for event, element in ET.iterparse(
                source, events=("start", "end")
            ):
                if event == "start":
                    if depth == 0:
                        root = element
                        handle.write('<?xml version="1.0" encoding="UTF-8"?>\n')
                        handle.write(root_opening_tag(root))
                        handle.write("\n")
                    depth += 1
                    continue

                depth -= 1
                if depth != 1:
                    continue
                if element.tag == "type":
                    if patch_type(element):
                        stats["patched_types"] += 1
                elif element.tag == "edge":
                    patch_edge(
                        element,
                        ways,
                        source_lane_km,
                        high_speed_by_type,
                        top_roads,
                        high_speed_examples,
                        stats,
                    )
                element.tail = None
                handle.write(ET.tostring(element, encoding="unicode"))
                handle.write("\n")
                if root is not None:
                    root.remove(element)
                element.clear()
            handle.write("</net>\n")
        os.replace(temporary_path, output_path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise

    print_diagnostic(
        sys.stdout,
        source_lane_km,
        high_speed_by_type,
        top_roads,
        high_speed_examples,
    )
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--osm", type=Path, default=DEFAULT_OSM)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--force",
        action="store_true",
        help="Replace the output file if it already exists.",
    )
    args = parser.parse_args()
    if args.output.exists() and not args.force:
        parser.error(f"Output already exists; pass --force to replace: {args.output}")
    if not args.source.is_file():
        parser.error(f"Source network not found: {args.source}")
    if not args.osm.is_file():
        parser.error(f"OSM input not found: {args.osm}")

    ways = load_osm_ways(args.osm)
    stats = write_patched_network(args.source, args.output, ways)
    print(f"Source: {args.source}")
    print(f"Output: {args.output}")
    print(f"Patched type defaults: {int(stats['patched_types'])}")
    print(f"Changed lanes: {int(stats['changed_lanes'])}")
    print(f"Changed lane length: {stats['changed_lane_km']:.3f} lane-km")
    print(
        "Changed expressway/flyover lane length (capped at 60 km/h): "
        f"{stats['exception_lane_km']:.3f} lane-km"
    )
    print(
        "Road lane length still above 60 km/h: "
        f"{stats['road_lane_km_above_60_after']:.3f} lane-km"
    )


if __name__ == "__main__":
    main()
