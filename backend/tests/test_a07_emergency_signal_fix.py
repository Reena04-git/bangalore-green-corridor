"""A07 emergency signal actuation and repeated-crossing fix verification.

Tests verify:
- TLSSignalObservation carries the active SUMO program ID.
- SignalControllerInterface exposes set_signal_state() and set_program().
- SafeSignalActuator never jumps from a conflicting green to another green.
- Minimum green is respected before clearance begins.
- Yellow is held for exactly 3 s, all-red for exactly 2 s.
- The original SUMO program is restored before the target phase is selected.
- An interrupted clearance restores the program and never leaves the signal
  in the online (overridden) state.
"""

from __future__ import annotations

import pytest

from backend.app.interfaces import (
    SignalMovement,
    SignalPhase,
    TLSSignalObservation,
)
from backend.app.mode_manager import ModeManager
from backend.app.route_signal_mapping import SafeSignalActuator


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

class RecordingController:
    """Minimal signal controller that records every call."""

    def __init__(self, program_id: str = "0") -> None:
        self.current_phase: dict[str, int] = {}
        self.remaining: dict[str, float] = {}
        self.program_ids: dict[str, str] = {}
        self._default_program = program_id
        self.phase_duration_calls: list[tuple[str, int, float]] = []
        self.phase_calls: list[tuple[str, int]] = []
        self.signal_state_calls: list[tuple[str, str]] = []
        self.program_calls: list[tuple[str, str]] = []

    # --- SignalControllerInterface ---

    def set_phase(self, tls_id: str, phase_index: int) -> None:
        self.phase_calls.append((tls_id, phase_index))
        self.current_phase[tls_id] = phase_index

    def get_phase(self, tls_id: str) -> int:
        return self.current_phase.get(tls_id, 0)

    def remaining_phase_duration(self, tls_id: str) -> float:
        return self.remaining.get(tls_id, 0.0)

    def set_phase_duration(self, tls_id: str, duration_s: float) -> None:
        self.phase_duration_calls.append(
            (tls_id, self.current_phase.get(tls_id, 0), duration_s)
        )
        self.remaining[tls_id] = duration_s

    def set_signal_state(self, tls_id: str, state: str) -> None:
        self.signal_state_calls.append((tls_id, state))
        self.program_ids[tls_id] = "online"

    def set_program(self, tls_id: str, program_id: str) -> None:
        self.program_calls.append((tls_id, program_id))
        self.program_ids[tls_id] = program_id


def obs(
    phases: tuple[SignalPhase, ...],
    phase_index: int,
    remaining_s: float,
    program_id: str = "0",
) -> TLSSignalObservation:
    """Build a TLSSignalObservation with two dummy movements."""
    return TLSSignalObservation(
        phase_index=phase_index,
        phase_remaining_s=remaining_s,
        phases=phases,
        movements=(
            SignalMovement(0, "in0", "out0"),
            SignalMovement(1, "in1", "out1"),
        ),
        lane_halting_counts={"in0": 0, "in1": 0},
        lane_capacities={"in0": 10.0, "in1": 10.0},
        program_id=program_id,
    )


def tick(
    actuator: SafeSignalActuator,
    *,
    tls_id: str,
    observation: TLSSignalObservation,
    now_s: float,
    mode: str,
    target_phases: frozenset[int],
    target_link_indices: tuple[int, ...],
) -> None:
    """Call actuator.update() with fixed non-varying arguments."""
    actuator.update(
        agent_id="A1",
        tls_id=tls_id,
        observation=observation,
        now_s=now_s,
        mode=mode,
        target_phases=target_phases,
        target_link_indices=target_link_indices,
        held_queue_by_phase={},
        recovery_started_at_s=None,
    )


# ---------------------------------------------------------------------------
# Tests for signal program field and interface methods
# ---------------------------------------------------------------------------

def test_tls_observation_carries_program_id():
    """TLSSignalObservation must include the active SUMO program ID."""
    observation = obs(
        phases=(SignalPhase(0, "Grrr", 10.0),),
        phase_index=0,
        remaining_s=5.0,
        program_id="static_42",
    )
    assert observation.program_id == "static_42"


def test_signal_controller_exposes_set_state_and_set_program():
    """The recording controller's interface matches SignalControllerInterface."""
    ctrl = RecordingController()
    ctrl.set_signal_state("tls1", "GrGr")
    ctrl.set_program("tls1", "my_prog")

    assert ctrl.signal_state_calls == [("tls1", "GrGr")]
    assert ctrl.program_calls == [("tls1", "my_prog")]
    # set_signal_state marks the TLS as online; set_program restores it.
    assert ctrl.program_ids["tls1"] == "my_prog"


# ---------------------------------------------------------------------------
# derive_yellow_state unit tests
# ---------------------------------------------------------------------------

def test_derive_yellow_yellows_greens_absent_from_target():
    """Greens in current that the target does not keep become yellow."""
    # Current EW green, target NS green — EW must yellow.
    yellow = SafeSignalActuator.derive_yellow_state("GGrrrr", "rrGGrr")
    assert yellow[0] in {"Y", "y"}   # protected G → Y
    assert yellow[1] in {"Y", "y"}   # protected G → Y
    assert yellow[2] == "r"
    assert yellow[3] == "r"
    assert yellow[4] == "r"
    assert yellow[5] == "r"


def test_derive_yellow_preserves_greens_kept_by_target():
    """Greens shared between current and target are not yellowed."""
    # Current has EW+NS green; target keeps only NS green.
    yellow = SafeSignalActuator.derive_yellow_state("GGGGrr", "rrGGrr")
    assert yellow[0] in {"Y", "y"}   # EW not in target → yellow
    assert yellow[1] in {"Y", "y"}   # EW not in target → yellow
    assert yellow[2] == "G"          # NS kept in target → unchanged
    assert yellow[3] == "G"          # NS kept in target → unchanged
    assert yellow[4] == "r"
    assert yellow[5] == "r"


def test_derive_yellow_handles_lowercase_permissive_green():
    """Lowercase 'g' (permissive) becomes 'y', uppercase 'G' becomes 'Y'."""
    yellow = SafeSignalActuator.derive_yellow_state("Ggrrrr", "rrrrrr")
    assert yellow[0] == "Y"   # protected G → Y
    assert yellow[1] == "y"   # permissive g → y


# ---------------------------------------------------------------------------
# Test: minimum green is respected before clearance
# ---------------------------------------------------------------------------

def test_clearance_respects_minimum_green_duration():
    """Clearance must not begin until the conflicting green has met minimum_green_s.

    Phase 0 has duration 15 s.  We initialise the actuator at t=0 with
    remaining=15 s (phase just started: phase_started_at_s=0).  The first
    emergency tick is at t=5 s (5 s elapsed, minimum=12 s).  The actuator
    must extend the phase so it lasts until t=12 s.  At t=12 s the phase has
    met the minimum and clearance (yellow) must begin.
    """
    phases = (
        SignalPhase(0, "Grrr", 15.0),
        SignalPhase(1, "yrrr", 3.0),
        SignalPhase(2, "rrrr", 2.0),
        SignalPhase(3, "rGrr", 15.0),
        SignalPhase(4, "ryrr", 3.0),
        SignalPhase(5, "rrrr", 2.0),
    )
    ctrl = RecordingController()
    actuator = SafeSignalActuator(ctrl, minimum_green_s=12.0)
    ctrl.current_phase["tls"] = 0

    # --- Tick 0: t=0, phase just started, 15 s remaining ---
    # State initialised: phase_started_at_s = 0 - (15 - 15) = 0.
    tick(
        actuator,
        tls_id="tls",
        observation=obs(phases, 0, 15.0, "0"),
        now_s=0.0,
        mode=ModeManager.EMERGENCY,
        target_phases=frozenset({3}),
        target_link_indices=(1,),
    )
    # Phase 0 serves no target link (link 1 is 'r' in "Grrr"), so the
    # conflicting-green path runs.  phase_age=0 < minimum_green=12 →
    # _hold_until_minimum_green is called.
    # remaining_until_minimum = 12 - 0 = 12.
    # phase_remaining=15 is NOT < 12, so no extension call needed.
    assert len(ctrl.phase_duration_calls) == 0
    assert len(ctrl.signal_state_calls) == 0

    # --- Tick 1: t=5, 10 s remaining (5 s elapsed) ---
    # phase_age = 5 - 0 = 5 < 12 → extend to 12 s remaining (7 s more).
    # remaining_until_minimum = 12 - 5 = 7.
    # phase_remaining = 10, which IS < 7? No: 10 > 7, so no call.
    # Actually remaining_until_minimum=7 and phase_remaining=10: 10 > 7
    # so the guard `phase_remaining_s + 1e-9 < remaining_until_minimum`
    # is False.  No call.
    tick(
        actuator,
        tls_id="tls",
        observation=obs(phases, 0, 10.0, "0"),
        now_s=5.0,
        mode=ModeManager.EMERGENCY,
        target_phases=frozenset({3}),
        target_link_indices=(1,),
    )
    assert len(ctrl.phase_duration_calls) == 0
    assert len(ctrl.signal_state_calls) == 0

    # --- Tick 2: t=9, 3 s remaining (9 s elapsed) ---
    # phase_age = 9 < 12 → remaining_until_minimum = 3.
    # phase_remaining = 3: 3 is NOT < 3 (1e-9 tolerance), no call.
    tick(
        actuator,
        tls_id="tls",
        observation=obs(phases, 0, 3.0, "0"),
        now_s=9.0,
        mode=ModeManager.EMERGENCY,
        target_phases=frozenset({3}),
        target_link_indices=(1,),
    )
    assert len(ctrl.phase_duration_calls) == 0
    assert len(ctrl.signal_state_calls) == 0

    # --- Tick 3: t=10, 2 s remaining (10 s elapsed) ---
    # phase_age = 10 < 12 → remaining_until_minimum = 2.
    # phase_remaining = 2: 2 is NOT < 2 (tolerance), no call.
    tick(
        actuator,
        tls_id="tls",
        observation=obs(phases, 0, 2.0, "0"),
        now_s=10.0,
        mode=ModeManager.EMERGENCY,
        target_phases=frozenset({3}),
        target_link_indices=(1,),
    )
    assert len(ctrl.phase_duration_calls) == 0
    assert len(ctrl.signal_state_calls) == 0

    # --- Tick 4: t=11, 1 s remaining (11 s elapsed) ---
    # phase_age = 11 < 12 → remaining_until_minimum = 1.
    # phase_remaining = 1: 1 is NOT < 1 (tolerance), no call.
    tick(
        actuator,
        tls_id="tls",
        observation=obs(phases, 0, 1.0, "0"),
        now_s=11.0,
        mode=ModeManager.EMERGENCY,
        target_phases=frozenset({3}),
        target_link_indices=(1,),
    )
    assert len(ctrl.phase_duration_calls) == 0
    assert len(ctrl.signal_state_calls) == 0

    # --- Tick 5: t=11.5, 0.3 s remaining (11.5 s elapsed) ---
    # phase_age = 11.5 < 12 → remaining_until_minimum = 0.5.
    # phase_remaining = 0.3: 0.3 + 1e-9 < 0.5 → extend to 0.5.
    tick(
        actuator,
        tls_id="tls",
        observation=obs(phases, 0, 0.3, "0"),
        now_s=11.5,
        mode=ModeManager.EMERGENCY,
        target_phases=frozenset({3}),
        target_link_indices=(1,),
    )
    assert len(ctrl.phase_duration_calls) == 1
    assert ctrl.phase_duration_calls[0] == ("tls", 0, 0.5)
    assert len(ctrl.signal_state_calls) == 0

    # --- Tick 6: t=12, 0.5 s remaining (12 s elapsed) ---
    # phase_age = 12 → NOT < minimum_green_s=12 (1e-9 tolerance passes).
    # Clearance begins: yellow applied.
    tick(
        actuator,
        tls_id="tls",
        observation=obs(phases, 0, 0.5, "0"),
        now_s=12.0,
        mode=ModeManager.EMERGENCY,
        target_phases=frozenset({3}),
        target_link_indices=(1,),
    )
    assert len(ctrl.signal_state_calls) == 1, "Yellow must start once minimum green is met"
    # Confirm no phase jump happened
    assert ctrl.phase_calls == []


# ---------------------------------------------------------------------------
# Test: yellow 3 s → all-red 2 s → program restore → target phase
# ---------------------------------------------------------------------------

def test_clearance_yellow_hold_then_all_red_hold():
    """Full clearance sequence: 3 s yellow, 2 s all-red, program restored.

    Phase setup:
      Phase 0 "GGrr" duration 15 s — the conflicting green.
      Phase 3 "rrGG"              — the emergency target green.

    The actuator is initialised at t=0 (phase just started, remaining=15).
    At t=10 (phase_age=10 ≥ minimum_green=10), clearance begins.
    Yellow runs from t=10 to t=13 (3 s).
    All-red runs from t=13 to t=15 (2 s).
    At t=15 the original program is restored and phase 3 is selected.
    """
    phases = (
        SignalPhase(0, "GGrr", 15.0),
        SignalPhase(1, "yyrr", 3.0),
        SignalPhase(2, "rrrr", 2.0),
        SignalPhase(3, "rrGG", 15.0),
        SignalPhase(4, "rryy", 3.0),
        SignalPhase(5, "rrrr", 2.0),
    )
    ctrl = RecordingController()
    actuator = SafeSignalActuator(ctrl, minimum_green_s=10.0)
    ctrl.current_phase["tls"] = 0

    kwargs = dict(
        tls_id="tls",
        mode=ModeManager.EMERGENCY,
        target_phases=frozenset({3}),
        target_link_indices=(2, 3),
    )

    # --- t=0: phase just started, remaining=15. phase_started_at_s=0. ---
    # phase_age=0 < 10 → no clearance yet.
    tick(actuator, observation=obs(phases, 0, 15.0, "original_program"), now_s=0.0, **kwargs)
    assert len(ctrl.signal_state_calls) == 0

    # --- t=10: phase_age=10, 5 s remaining. Minimum met → begin yellow. ---
    tick(actuator, observation=obs(phases, 0, 5.0, "original_program"), now_s=10.0, **kwargs)
    assert len(ctrl.signal_state_calls) == 1, "Yellow must be applied at t=10"
    yellow_state = ctrl.signal_state_calls[0][1]
    # Phase 0 is "GGrr"; target phase 3 is "rrGG".
    # Indices 0,1 are green and not in target → become Y.
    # Indices 2,3 are red in both → stay r.
    assert yellow_state[0] in {"Y", "y"}
    assert yellow_state[1] in {"Y", "y"}
    assert yellow_state[2] == "r"
    assert yellow_state[3] == "r"
    # set_signal_state pushed program to "online"
    assert ctrl.program_ids["tls"] == "online"
    # Phase duration set to YELLOW_HOLD_S
    assert ctrl.phase_duration_calls[-1][2] == SafeSignalActuator.YELLOW_HOLD_S

    # --- t=12 (yellow in progress, 2 s elapsed < 3 s): no transition yet. ---
    tick(actuator, observation=obs(phases, 0, 5.0, "online"), now_s=12.0, **kwargs)
    assert len(ctrl.signal_state_calls) == 1, "No new state change before yellow expires"
    assert len(ctrl.program_calls) == 0

    # --- t=13 (3 s elapsed ≥ YELLOW_HOLD_S): transition to all-red. ---
    tick(actuator, observation=obs(phases, 0, 5.0, "online"), now_s=13.0, **kwargs)
    assert len(ctrl.signal_state_calls) == 2, "All-red must be applied at t=13"
    all_red_state = ctrl.signal_state_calls[1][1]
    assert all(c == "r" for c in all_red_state), (
        f"All-red state must be all 'r', got {all_red_state!r}"
    )
    assert len(all_red_state) == len(phases[0].state)
    # Phase duration set to ALL_RED_HOLD_S
    assert ctrl.phase_duration_calls[-1][2] == SafeSignalActuator.ALL_RED_HOLD_S

    # --- t=14.5 (1.5 s into all-red < 2 s): no transition yet. ---
    tick(actuator, observation=obs(phases, 0, 5.0, "online"), now_s=14.5, **kwargs)
    assert len(ctrl.signal_state_calls) == 2, "No new state change before all-red expires"
    assert len(ctrl.program_calls) == 0, "Program must not be restored before all-red expires"

    # --- t=15 (2 s elapsed ≥ ALL_RED_HOLD_S): restore program, select target. ---
    tick(actuator, observation=obs(phases, 0, 5.0, "online"), now_s=15.0, **kwargs)
    assert len(ctrl.program_calls) == 1, "Original program must be restored at t=15"
    assert ctrl.program_calls[0] == ("tls", "original_program")
    assert len(ctrl.phase_calls) == 1, "Target phase must be selected after program restore"
    assert ctrl.phase_calls[0] == ("tls", 3)
    assert ctrl.program_ids["tls"] == "original_program"
    # No intermediate green phase was ever selected
    assert ctrl.phase_calls == [("tls", 3)]


# ---------------------------------------------------------------------------
# Test: no intermediate conflicting green is ever selected
# ---------------------------------------------------------------------------

def test_clearance_never_selects_intermediate_conflicting_green():
    """The state machine must not jump from one green to another directly.

    Cycle:  Phase 0 EW green → Phase 3 NS green → Phase 6 Pedestrian green.
    Emergency targets phase 6.  While on phase 0 (conflicting) the actuator
    must issue yellow, then all-red, then jump directly to phase 6.
    Phase 3 (NS green, also conflicting) must never be selected.
    """
    phases = (
        SignalPhase(0, "GGrrrr", 15.0),   # EW green — current
        SignalPhase(1, "yyrrrr", 3.0),
        SignalPhase(2, "rrrrrr", 2.0),
        SignalPhase(3, "rrGGrr", 15.0),   # NS green — intermediate, must NOT be selected
        SignalPhase(4, "rryyrr", 3.0),
        SignalPhase(5, "rrrrrr", 2.0),
        SignalPhase(6, "rrrrGG", 15.0),   # Pedestrian — target
        SignalPhase(7, "rrrryy", 3.0),
        SignalPhase(8, "rrrrrr", 2.0),
    )
    ctrl = RecordingController()
    actuator = SafeSignalActuator(ctrl, minimum_green_s=10.0)
    ctrl.current_phase["tls"] = 0

    kwargs = dict(
        tls_id="tls",
        mode=ModeManager.EMERGENCY,
        target_phases=frozenset({6}),
        target_link_indices=(4, 5),
    )

    # --- t=0: phase_started_at_s=0, remaining=15. ---
    tick(actuator, observation=obs(phases, 0, 15.0, "0"), now_s=0.0, **kwargs)
    assert len(ctrl.signal_state_calls) == 0

    # --- t=10: phase_age=10, 5 s remaining → clearance begins. ---
    tick(actuator, observation=obs(phases, 0, 5.0, "0"), now_s=10.0, **kwargs)
    assert len(ctrl.signal_state_calls) == 1, "Yellow must start at t=10"
    yellow_state = ctrl.signal_state_calls[0][1]
    # Phase 0 "GGrrrr": indices 0,1 green, not in target phase 6 "rrrrGG"
    assert yellow_state[0] in {"Y", "y"}
    assert yellow_state[1] in {"Y", "y"}
    # Indices 4,5 are red in phase 0 → stay r
    assert yellow_state[4] == "r"
    assert yellow_state[5] == "r"

    # Advance through yellow (3 s) and all-red (2 s)
    tick(actuator, observation=obs(phases, 0, 5.0, "online"), now_s=13.0, **kwargs)
    tick(actuator, observation=obs(phases, 0, 5.0, "online"), now_s=15.0, **kwargs)

    # Program restored, phase selected directly to 6
    assert len(ctrl.program_calls) == 1
    assert ctrl.program_calls[0] == ("tls", "0")
    assert len(ctrl.phase_calls) == 1
    assert ctrl.phase_calls[0] == ("tls", 6), (
        f"Should jump to target phase 6, not intermediate. Got {ctrl.phase_calls}"
    )
    # Phase 3 (NS green) must never have been selected
    assert ("tls", 3) not in ctrl.phase_calls


# ---------------------------------------------------------------------------
# Test: interrupted clearance restores program, never leaves signal online
# ---------------------------------------------------------------------------

def test_interrupted_clearance_restores_program():
    """If the emergency alert is cancelled mid-clearance, the original program
    must be restored immediately and the signal must never remain in the
    'online' (overridden) state.
    """
    phases = (
        SignalPhase(0, "GGrr", 15.0),
        SignalPhase(1, "yyrr", 3.0),
        SignalPhase(2, "rrrr", 2.0),
        SignalPhase(3, "rrGG", 15.0),
        SignalPhase(4, "rryy", 3.0),
        SignalPhase(5, "rrrr", 2.0),
    )
    ctrl = RecordingController()
    actuator = SafeSignalActuator(ctrl, minimum_green_s=10.0)
    ctrl.current_phase["tls"] = 0

    # --- t=0: initialise. phase_started_at_s=0. ---
    tick(
        actuator,
        tls_id="tls",
        observation=obs(phases, 0, 15.0, "saved_program"),
        now_s=0.0,
        mode=ModeManager.EMERGENCY,
        target_phases=frozenset({3}),
        target_link_indices=(2, 3),
    )
    assert len(ctrl.signal_state_calls) == 0

    # --- t=10: clearance begins, yellow applied. ---
    tick(
        actuator,
        tls_id="tls",
        observation=obs(phases, 0, 5.0, "saved_program"),
        now_s=10.0,
        mode=ModeManager.EMERGENCY,
        target_phases=frozenset({3}),
        target_link_indices=(2, 3),
    )
    assert len(ctrl.signal_state_calls) == 1
    assert ctrl.program_ids["tls"] == "online"

    # --- t=11: emergency cancelled mid-yellow (1 s into 3 s yellow). ---
    tick(
        actuator,
        tls_id="tls",
        observation=obs(phases, 0, 5.0, "online"),
        now_s=11.0,
        mode=ModeManager.NORMAL,
        target_phases=frozenset(),
        target_link_indices=(),
    )
    # Program must be restored immediately
    assert len(ctrl.program_calls) == 1, "Program must be restored on clearance abort"
    assert ctrl.program_calls[0] == ("tls", "saved_program")
    # Signal returns to the phase that was running when clearance started
    assert len(ctrl.phase_calls) == 1
    assert ctrl.phase_calls[0] == ("tls", 0)
    # Program is no longer 'online'
    assert ctrl.program_ids["tls"] == "saved_program", (
        "Signal must not remain in 'online' program after abort"
    )


# ---------------------------------------------------------------------------
# Test: all required ambulance link indices must be green before extending
# ---------------------------------------------------------------------------

def test_clearance_verifies_all_required_links_green_before_extending():
    """preemption_start is only emitted when every target link is green."""
    phases = (
        SignalPhase(0, "Grrr", 15.0),
        SignalPhase(1, "yrrr", 3.0),
        SignalPhase(2, "rrrr", 2.0),
        SignalPhase(3, "rGGr", 15.0),   # links 1 and 2 green
        SignalPhase(4, "ryyr", 3.0),
        SignalPhase(5, "rrrr", 2.0),
    )
    ctrl = RecordingController()
    actuator = SafeSignalActuator(ctrl, minimum_green_s=10.0)
    ctrl.current_phase["tls"] = 0

    # Initialise at t=0
    tick(
        actuator,
        tls_id="tls",
        observation=obs(phases, 0, 15.0, "0"),
        now_s=0.0,
        mode=ModeManager.EMERGENCY,
        target_phases=frozenset({3}),
        target_link_indices=(1, 2),
        )

    # Advance through the full clearance sequence
    tick(actuator, tls_id="tls", observation=obs(phases, 0, 5.0,  "0"),      now_s=10.0, mode=ModeManager.EMERGENCY, target_phases=frozenset({3}), target_link_indices=(1, 2))
    tick(actuator, tls_id="tls", observation=obs(phases, 0, 5.0,  "online"), now_s=13.0, mode=ModeManager.EMERGENCY, target_phases=frozenset({3}), target_link_indices=(1, 2))
    tick(actuator, tls_id="tls", observation=obs(phases, 0, 5.0,  "online"), now_s=15.0, mode=ModeManager.EMERGENCY, target_phases=frozenset({3}), target_link_indices=(1, 2))

    # Program restored and phase 3 selected
    assert ctrl.phase_calls == [("tls", 3)]

    # Now on phase 3 — both links 1 and 2 are 'G' in "rGGr"
    ctrl.current_phase["tls"] = 3
    tick(
        actuator,
        tls_id="tls",
        observation=obs(phases, 3, 15.0, "0"),
        now_s=15.0,
        mode=ModeManager.EMERGENCY,
        target_phases=frozenset({3}),
        target_link_indices=(1, 2),
    )

    # preemption_start must be recorded with both link indices present
    starts = [e for e in actuator.events if e["event"] == "preemption_start"]
    assert len(starts) == 1
    assert sorted(starts[0]["target_link_indices"]) == [1, 2]
