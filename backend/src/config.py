"""Repository-relative configuration for Whitefield simulation runs."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
NETWORK_DIR = REPO_ROOT / "backend" / "network" / "whitefield"
NETWORK_FILE = NETWORK_DIR / "whitefield_v3.net.xml"
AGENTS_FILE = NETWORK_DIR / "agents.json"
AMBULANCE_ROUTES_FILE = NETWORK_DIR / "ambulance_routes.json"
DEMAND_DIR = NETWORK_DIR / "demand"
RESULTS_DIR = REPO_ROOT / "results" / "simulations"

WARMUP_SECONDS = 300
DEMAND_DURATION_SECONDS = 1800
DRAIN_SECONDS = 3300
TOTAL_DURATION_SECONDS = WARMUP_SECONDS + DEMAND_DURATION_SECONDS + DRAIN_SECONDS
AMBULANCE_DEPARTURE_DELAY_SECONDS = 600
AMBULANCE_BASE_DEPARTURE_SECONDS = (
    WARMUP_SECONDS + AMBULANCE_DEPARTURE_DELAY_SECONDS
)
AMBULANCE_DEPARTURE_OFFSET_MIN_SECONDS = 0.0
AMBULANCE_DEPARTURE_OFFSET_MAX_SECONDS = 120.0
CORRIDOR_DEMAND_RATE_FACTOR = 0.10
SIMULATION_STEP_SECONDS = 1
TIME_TO_TELEPORT_SECONDS = 300
AMBULANCE_VEHICLE_ID = "ambulance"


@dataclass(frozen=True)
class Scenario:
    """Network-wide vehicle-class demand rates for a scenario."""

    name: str
    flow_rates_vehicles_per_hour: dict[str, int]

    @property
    def total_flow_rate(self) -> int:
        """Return the combined network-wide demand rate."""
        return sum(self.flow_rates_vehicles_per_hour.values())


SCENARIOS = {
    "offpeak": Scenario(
        "offpeak",
        {
            "car": 600,
            "motorcycle": 400,
            "bus": 50,
            "auto": 150,
        },
    ),
    "peak": Scenario(
        "peak",
        {
            "car": 1000,
            "motorcycle": 600,
            "bus": 100,
            "auto": 200,
        },
    ),
    "congested": Scenario(
        "congested",
        {
            "car": 1300,
            "motorcycle": 700,
            "bus": 100,
            "auto": 300,
        },
    ),
}

DEMAND_START_SECONDS = WARMUP_SECONDS
DEMAND_END_SECONDS = WARMUP_SECONDS + DEMAND_DURATION_SECONDS
