"""Interfaces shared by controllers and agents.

Only implementations may communicate with a SUMO process.
"""

from abc import ABC, abstractmethod
from typing import Protocol


class SensorInterface(Protocol):
    """Read-only network sensor interface."""

    def approaching_vehicle_count(self, tls_id: str) -> int:
        """Return the number of vehicles approaching a traffic light."""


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
