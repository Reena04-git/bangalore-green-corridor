"""SUMO implementation of the signal-controller interface."""

from typing import Any

from .interfaces import SignalControllerInterface


class SUMOSignalController(SignalControllerInterface):
    """TraCI-backed signal controller. This is the only class that imports TraCI."""

    def __init__(self, traci_module: Any) -> None:
        self._traci = traci_module

    def set_phase(self, tls_id: str, phase_index: int) -> None:
        self._traci.trafficlight.setPhase(tls_id, phase_index)

    def get_phase(self, tls_id: str) -> int:
        return int(self._traci.trafficlight.getPhase(tls_id))

    def remaining_phase_duration(self, tls_id: str) -> float:
        return float(self._traci.trafficlight.getNextSwitch(tls_id) -
                     self._traci.simulation.getTime())

    def set_phase_duration(self, tls_id: str, duration_s: float) -> None:
        self._traci.trafficlight.setPhaseDuration(tls_id, duration_s)

    def set_signal_state(self, tls_id: str, state: str) -> None:
        self._traci.trafficlight.setRedYellowGreenState(tls_id, state)

    def set_program(self, tls_id: str, program_id: str) -> None:
        self._traci.trafficlight.setProgram(tls_id, program_id)
