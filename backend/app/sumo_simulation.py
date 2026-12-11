"""TraCI-backed SUMO process wrapper used by the simulation runner."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any


def load_traci() -> Any:
    """Load the TraCI tools shipped with the active SUMO installation."""
    sumo_home = os.environ.get("SUMO_HOME")
    if sumo_home:
        tools = str(Path(sumo_home) / "tools")
        if tools not in sys.path:
            sys.path.insert(0, tools)
    try:
        import traci
    except ImportError as error:
        raise RuntimeError(
            "TraCI is unavailable. Set SUMO_HOME and activate an environment "
            "with SUMO tools on PYTHONPATH."
        ) from error
    return traci


class SUMOSimulation:
    """Owns the TraCI connection and exposes operations needed by a run."""

    def __init__(
        self, command: list[str], label: str, port: int | None = None
    ) -> None:
        traci = load_traci()
        traci.start(
            command,
            port=port,
            label=label,
            numRetries=120,
            stdout=subprocess.DEVNULL,
        )
        self._connection = traci.getConnection(label)

    @property
    def connection(self) -> Any:
        """Expose the connection to SUMO implementation adapters only."""
        return self._connection

    @property
    def time(self) -> float:
        """Return current simulation time in seconds."""
        return float(self._connection.simulation.getTime())

    @property
    def min_expected_number(self) -> int:
        """Return active and not-yet-departed vehicle count."""
        return int(self._connection.simulation.getMinExpectedNumber())

    @property
    def vehicle_ids(self) -> tuple[str, ...]:
        """Return IDs currently present in the simulation."""
        return tuple(self._connection.vehicle.getIDList())

    def simulation_step(self) -> None:
        """Advance SUMO by one configured step."""
        self._connection.simulationStep()

    def departed_ids(self) -> tuple[str, ...]:
        """Return vehicles inserted during the latest simulation step."""
        return tuple(self._connection.simulation.getDepartedIDList())

    def arrived_ids(self) -> tuple[str, ...]:
        """Return vehicles completed during the latest simulation step."""
        return tuple(self._connection.simulation.getArrivedIDList())

    def starting_teleport_ids(self) -> tuple[str, ...]:
        """Return vehicles starting a teleport during the latest step."""
        return tuple(self._connection.simulation.getStartingTeleportIDList())

    def vehicle_speed(self, vehicle_id: str) -> float:
        """Return a vehicle's current speed in metres per second."""
        return float(self._connection.vehicle.getSpeed(vehicle_id))

    def vehicle_departure_time(self, vehicle_id: str) -> float:
        """Return the actual departure time reported by SUMO."""
        return float(self._connection.vehicle.getDeparture(vehicle_id))

    def close(self) -> None:
        """Close the TraCI session and its SUMO process."""
        self._connection.close()
