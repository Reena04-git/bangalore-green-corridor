"""Multi-TLS agent for one real SUMO junction."""

from dataclasses import dataclass
from .interfaces import SensorInterface, SignalControllerInterface


@dataclass(frozen=True)
class JunctionAgent:
    """An agent that coordinates several traffic lights at one real junction."""

    agent_id: str
    tls_ids: tuple[str, ...]
    lat: float
    lon: float
    sensor: SensorInterface
    controller: SignalControllerInterface

    @classmethod
    def from_config(
        cls,
        config: dict,
        sensor: SensorInterface,
        controller: SignalControllerInterface,
    ) -> "JunctionAgent":
        """Create an agent from an entry in network/whitefield/agents.json."""
        return cls(
            agent_id=config["agent_id"],
            tls_ids=tuple(config["tls_ids"]),
            lat=float(config["lat"]),
            lon=float(config["lon"]),
            sensor=sensor,
            controller=controller,
        )

    def approaching_vehicle_counts(self) -> dict[str, int]:
        """Read approaching vehicle counts for every controlled TLS."""
        return {
            tls_id: self.sensor.approaching_vehicle_count(tls_id)
            for tls_id in self.tls_ids
        }

    def set_phase_all(self, phase_index: int) -> None:
        """Set the same phase index on every controlled traffic light."""
        for tls_id in self.tls_ids:
            self.controller.set_phase(tls_id, phase_index)

    def get_phases(self) -> dict[str, int]:
        """Return current phases for every controlled TLS."""
        return {
            tls_id: self.controller.get_phase(tls_id)
            for tls_id in self.tls_ids
        }
