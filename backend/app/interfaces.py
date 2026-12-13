"""Interfaces shared by controllers and agents.

Only implementations may communicate with a SUMO process.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class AgentPerception:
    """Read-only state observed for one controlled junction agent."""

    agent_id: str
    queue_length: int
    waiting_time_s: float
    current_phases: dict[str, int]
    phase_elapsed_s: dict[str, float]
    ambulance_position: dict[str, object] | None


@dataclass(frozen=True)
class SignalPhase:
    """One phase in the active SUMO traffic-light program."""

    index: int
    state: str
    duration_s: float


@dataclass(frozen=True)
class SignalMovement:
    """A controlled movement linking one incoming and outgoing lane."""

    link_index: int
    incoming_lane: str
    outgoing_lane: str


@dataclass(frozen=True)
class TLSSignalObservation:
    """Signal program and lane queues for one traffic light."""

    phase_index: int
    phase_remaining_s: float
    phases: tuple[SignalPhase, ...]
    movements: tuple[SignalMovement, ...]
    lane_halting_counts: dict[str, int]
    lane_capacities: dict[str, float]
    program_id: str


class SensorInterface(Protocol):
    """Read-only network sensor interface."""

    def approaching_vehicle_count(self, tls_id: str) -> int:
        """Return the number of vehicles approaching a traffic light."""

    def tls_signal_observation(self, tls_id: str) -> TLSSignalObservation:
        """Return the active program, controlled movements, and lane queues."""

    def agent_perception(self, agent_id: str) -> AgentPerception:
        """Return a queue, waiting-time, signal and ambulance snapshot."""

    def agent_queue_lengths(self) -> dict[str, int]:
        """Return queued vehicles on each agent's incoming approaches."""

    def record_ambulance_junction_entries(self) -> list[dict[str, object]]:
        """Return junction-entry events observed during the latest step."""

    def ambulance_lane_transition(self) -> dict[str, object] | None:
        """Return the ambulance's lane transition observed during the latest step."""

    def ambulance_position(self) -> dict[str, object] | None:
        """Return the ambulance's current position in geographic coordinates."""

    def ambulance_route_state(self) -> dict[str, object] | None:
        """Return the ambulance's current route edge, lane position and speed."""

    def replay_snapshot(self) -> dict[str, object]:
        """Return a timestamped observation for optional replay recording."""


class SignalControllerInterface(ABC):
    """Controls the fixed or emergency phases of one or more traffic lights."""

    @abstractmethod
    def set_phase(self, tls_id: str, phase_index: int) -> None:
        """Set one traffic-light phase."""

    @abstractmethod
    def get_phase(self, tls_id: str) -> int:
        """Return the current phase index."""

    @abstractmethod
    def remaining_phase_duration(self, tls_id: str) -> float:
        """Return the remaining phase duration in seconds."""

    @abstractmethod
    def set_phase_duration(self, tls_id: str, duration_s: float) -> None:
        """Set the remaining duration of the current phase in seconds."""

    @abstractmethod
    def set_signal_state(self, tls_id: str, state: str) -> None:
        """Override the current red-yellow-green state.

        SUMO assigns the ``online`` program while this override is active.
        Callers restore a loaded program with ``set_program`` before returning
        the signal to its scheduled phases.
        """

    @abstractmethod
    def set_program(self, tls_id: str, program_id: str) -> None:
        """Select a traffic-light program that is already loaded in SUMO."""
