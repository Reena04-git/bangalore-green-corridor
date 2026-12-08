"""Tests for the documented Whitefield urban road-speed caps."""

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from collections import defaultdict
import xml.etree.ElementTree as ET

from patch_whitefield_speeds import (
    parse_maxspeed_kmh,
    patch_edge,
    patch_type,
    speed_cap_kmh,
)


def test_urban_road_class_caps():
    assert speed_cap_kmh("highway.primary", {"highway": "primary"}) == 45
    assert speed_cap_kmh("highway.secondary", {"highway": "secondary"}) == 40
    assert speed_cap_kmh("highway.tertiary", {"highway": "tertiary"}) == 30
    assert speed_cap_kmh("highway.residential", {"highway": "residential"}) == 30


def test_named_bridge_flyover_uses_60_kmh_exception():
    tags = {
        "highway": "secondary",
        "bridge": "yes",
        "layer": "1",
        "name": "Hoodi Main Road Flyover",
    }

    assert speed_cap_kmh("highway.secondary", tags) == 60
    assert speed_cap_kmh(
        "highway.secondary",
        {"highway": "secondary", "bridge": "yes", "name": "Hoodi Main Road"},
    ) == 40


def test_explicit_maxspeed_values_support_kmh_and_mph():
    assert parse_maxspeed_kmh("40") == 40
    assert parse_maxspeed_kmh("40 km/h") == 40
    assert parse_maxspeed_kmh("30 mph") == 48.28032
    assert parse_maxspeed_kmh("signals") is None
    assert parse_maxspeed_kmh("50;60") is None


def test_type_patch_never_raises_a_lower_existing_speed():
    element = ET.Element("type", {"id": "highway.living_street", "speed": "2.78"})

    assert patch_type(element) is False
    assert element.get("speed") == "2.78"


def test_edge_patch_applies_class_cap_and_lower_osm_maxspeed():
    edge = ET.fromstring(
        '<edge id="123" type="highway.residential">'
        '<lane id="123_0" speed="13.89" length="100"/>'
        "</edge>"
    )
    stats = defaultdict(float)

    patch_edge(
        edge,
        {"123": {"highway": "residential", "maxspeed": "20"}},
        defaultdict(float),
        defaultdict(float),
        defaultdict(float),
        defaultdict(set),
        stats,
    )

    assert edge.find("lane").get("speed") == "5.555555555"
