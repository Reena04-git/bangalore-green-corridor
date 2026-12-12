"""Pure-Python emergency/recovery state machine for corridor agents."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping

from backend.app.messaging import validate_message


@dataclass(frozen=True)
class ModeManagerConfig:
    """All emergency-mode timing, detection, and queue thresholds."""

    clearance_s: float = 6.0
    buffer_s: float = 5.0
    discharge_headway_s: float = 2.0
    minimum_lead_time_s: float = 10.0
    maximum_lead_time_s: float = 60.0
    recovery_queue_threshold: int = 3
    recovery_max_s: float = 90.0
    timeout_after_eta_s: float = 60.0
    max_hold_s: float = 40.0
    passed_stop_line_clearance_s: float = 3.0
    detection_radius_m: float = 150.0

    def __post_init__(self) -> None:
        numeric_values = (
            self.clearance_s,
            self.buffer_s,
            self.discharge_headway_s,
            self.minimum_lead_time_s,
            self.maximum_lead_time_s,
            self.recovery_max_s,
            self.timeout_after_eta_s,
            self.max_hold_s,
            self.passed_stop_line_clearance_s,
            self.detection_radius_m,
        )
        if any(not math.isfinite(value) or value < 0 for value in numeric_values):
            raise ValueError("mode-manager timing parameters must be non-negative")
        if self.minimum_lead_time_s > self.maximum_lead_time_s:
            raise ValueError("minimum lead time cannot exceed maximum lead time")
        if self.recovery_queue_threshold < 0:
            raise ValueError("recovery_queue_threshold must be non-negative")


@dataclass
class _Alert:
    amb_id: str
    eta_s: float
    eta_updated_at_s: float
    lead_time_s: float
    expected_arrival_s: float
    active_since_s: float | None = None
    passed_at_s: float | None = None

    def remaining_eta(self, now_s: float) -> float:
        return max(0.0, self.eta_s - max(0.0, now_s - self.eta_updated_at_s))


@dataclass(frozen=True)
class AgentMode:
    """Snapshot of one agent's emergency mode and waiting ambulance IDs."""

    agent_id: str
    mode: str
    active_amb_id: str | None
    queued_amb_ids: tuple[str, ...]


class ModeManager:
    """Track one active ambulance per agent and queue competing alerts by ETA.

    When overlapping ambulances occur, only the earliest eligible one is active;
    other alerts wait until recovery completes before they can activate.
    """

    NORMAL = "NORMAL"
    EMERGENCY = "EMERGENCY"
    RECOVERY = "RECOVERY"

    def __init__(
        self,
        agent_ids: set[str] | frozenset[str],
        config: ModeManagerConfig | None = None,
    ) -> None:
        if not agent_ids:
            raise ValueError("at least one agent ID is required")
        self.agent_ids = frozenset(agent_ids)
        self.config = config or ModeManagerConfig()
        self._modes = {agent_id: self.NORMAL for agent_id in self.agent_ids}
        self._active: dict[str, str | None] = {
            agent_id: None for agent_id in self.agent_ids
        }
        self._alerts: dict[str, dict[str, _Alert]] = {
            agent_id: {} for agent_id in self.agent_ids
        }
        self._recovery_started: dict[str, float | None] = {
            agent_id: None for agent_id in self.agent_ids
        }
        self._processed_ids: dict[str, set[str]] = {
            agent_id: set() for agent_id in self.agent_ids
        }
        self._last_sent_time: dict[tuple[str, str], float] = {}
        self.transition_log: list[dict[str, object]] = []

    def handle_message(
        self,
        agent_id: str,
        message: Mapping[str, object],
        now_s: float,
        lead_time_s: float | None = None,
    ) -> AgentMode:
        """Handle a validated bus message, ignoring duplicates and stale updates."""
        self._check_agent_and_time(agent_id, now_s)
        validate_message(message, self.agent_ids)
        msg_id = message["msg_id"]
        amb_id = message["amb_id"]
        sent_time = float(message["sent_time"])
        if msg_id in self._processed_ids[agent_id]:
            return self.snapshot(agent_id)

        key = (agent_id, amb_id)
        previous_sent_time = self._last_sent_time.get(key, -math.inf)
        if sent_time < previous_sent_time:
            self._processed_ids[agent_id].add(msg_id)
            return self.snapshot(agent_id)

        self._processed_ids[agent_id].add(msg_id)
        self._last_sent_time[key] = sent_time
        message_type = message["type"]
        if message_type == "AMBULANCE_ALERT":
            eta = message["eta_s"].get(agent_id)
            if eta is None:
                return self.snapshot(agent_id)
            lead = self._validate_lead_time(lead_time_s)
            self._upsert_alert(agent_id, amb_id, float(eta), lead, now_s)
        elif message_type == "ETA_UPDATE":
            eta = message["eta_s"].get(agent_id)
            alert = self._alerts[agent_id].get(amb_id)
            if eta is not None and alert is not None:
                alert.eta_s = float(eta)
                alert.eta_updated_at_s = now_s
                alert.expected_arrival_s = now_s + float(eta)
                if lead_time_s is not None:
                    alert.lead_time_s = self._validate_lead_time(lead_time_s)
        elif message_type in {"CANCEL", "RELEASE"}:
            self._cancel(agent_id, amb_id, now_s, message_type.lower())

        self._try_activate(agent_id, now_s)
        return self.snapshot(agent_id)

    def local_detection(
        self,
        agent_id: str,
        amb_id: str,
        distance_m: float,
        eta_s: float,
        now_s: float,
        lead_time_s: float,
    ) -> AgentMode:
        """Activate locally when an ambulance is detected within the configured radius."""
        self._check_agent_and_time(agent_id, now_s)
        if (
            not math.isfinite(distance_m)
            or distance_m < 0
            or not math.isfinite(eta_s)
            or eta_s < 0
        ):
            raise ValueError("distance and ETA must be finite and non-negative")
        lead = self._validate_lead_time(lead_time_s)
        if distance_m <= self.config.detection_radius_m:
            self._upsert_alert(agent_id, amb_id, eta_s, lead, now_s)
            alert = self._alerts[agent_id][amb_id]
            if self._active[agent_id] is None and self._modes[agent_id] == self.NORMAL:
                self._enter_emergency(agent_id, alert, now_s, "local_detection")
        return self.snapshot(agent_id)

    def update(
        self,
        agent_id: str,
        now_s: float,
        held_approach_queue: int,
        ambulance_passed_stop_line: bool = False,
        held_duration_s: float | None = None,
    ) -> AgentMode:
        """Advance pass, timeout, max-hold, recovery, and queued-alert conditions."""
        self._check_agent_and_time(agent_id, now_s)
        if (
            isinstance(held_approach_queue, bool)
            or not isinstance(held_approach_queue, int)
            or held_approach_queue < 0
        ):
            raise ValueError("held_approach_queue must be a non-negative integer")
        if held_duration_s is not None and (
            not math.isfinite(held_duration_s) or held_duration_s < 0
        ):
            raise ValueError("held_duration_s must be finite and non-negative")

        if self._modes[agent_id] == self.EMERGENCY:
            amb_id = self._active[agent_id]
            assert amb_id is not None
            alert = self._alerts[agent_id][amb_id]
            if ambulance_passed_stop_line and alert.passed_at_s is None:
                alert.passed_at_s = now_s
            if alert.passed_at_s is not None:
                if (
                    now_s - alert.passed_at_s
                    >= self.config.passed_stop_line_clearance_s
                ):
                    self._leave_emergency(
                        agent_id,
                        now_s,
                        "ambulance_passed_stop_line",
                    )
            elif (
                (
                    held_duration_s
                    if held_duration_s is not None
                    else now_s - alert.active_since_s
                )
                >= self.config.max_hold_s
            ):
                self._leave_emergency(agent_id, now_s, "max_hold")
            elif (
                now_s >= alert.expected_arrival_s + self.config.timeout_after_eta_s
            ):
                self._leave_emergency(agent_id, now_s, "arrival_timeout")

        if self._modes[agent_id] == self.RECOVERY:
            recovery_started = self._recovery_started[agent_id]
            assert recovery_started is not None
            if (
                held_approach_queue <= self.config.recovery_queue_threshold
                or now_s - recovery_started >= self.config.recovery_max_s
            ):
                self._transition(agent_id, self.NORMAL, now_s, "recovery_complete")
                self._recovery_started[agent_id] = None

        self._try_activate(agent_id, now_s)
        return self.snapshot(agent_id)

    def lead_time_s(self, queue_len_on_ambulance_approach: int) -> float:
        """Return this manager's bounded clearance and queue lead time."""
        if (
            isinstance(queue_len_on_ambulance_approach, bool)
            or not isinstance(queue_len_on_ambulance_approach, int)
            or queue_len_on_ambulance_approach < 0
        ):
            raise ValueError("queue length must be a non-negative integer")
        lead = (
            queue_len_on_ambulance_approach * self.config.discharge_headway_s
            + self.config.clearance_s
            + self.config.buffer_s
        )
        return min(
            self.config.maximum_lead_time_s,
            max(self.config.minimum_lead_time_s, lead),
        )

    def snapshot(self, agent_id: str) -> AgentMode:
        """Return the current mode and pending alerts sorted by predicted ETA."""
        self._check_agent(agent_id)
        queued = sorted(
            (
                alert
                for alert in self._alerts[agent_id].values()
                if alert.amb_id != self._active[agent_id]
            ),
            key=lambda alert: (alert.expected_arrival_s, alert.amb_id),
        )
        return AgentMode(
            agent_id=agent_id,
            mode=self._modes[agent_id],
            active_amb_id=self._active[agent_id],
            queued_amb_ids=tuple(alert.amb_id for alert in queued),
        )

    def _upsert_alert(
        self,
        agent_id: str,
        amb_id: str,
        eta_s: float,
        lead_time_s: float,
        now_s: float,
    ) -> None:
        alert = self._alerts[agent_id].get(amb_id)
        if alert is None:
            self._alerts[agent_id][amb_id] = _Alert(
                amb_id=amb_id,
                eta_s=eta_s,
                eta_updated_at_s=now_s,
                lead_time_s=lead_time_s,
                expected_arrival_s=now_s + eta_s,
            )
        else:
            alert.eta_s = eta_s
            alert.eta_updated_at_s = now_s
            alert.lead_time_s = lead_time_s
            alert.expected_arrival_s = now_s + eta_s

    def _try_activate(self, agent_id: str, now_s: float) -> None:
        if self._modes[agent_id] != self.NORMAL or self._active[agent_id] is not None:
            return
        eligible = [
            alert
            for alert in self._alerts[agent_id].values()
            if alert.remaining_eta(now_s) <= alert.lead_time_s
        ]
        if eligible:
            alert = min(eligible, key=lambda item: (item.remaining_eta(now_s), item.amb_id))
            self._enter_emergency(agent_id, alert, now_s, "alert_eta_within_lead_time")

    def _enter_emergency(
        self,
        agent_id: str,
        alert: _Alert,
        now_s: float,
        reason: str,
    ) -> None:
        alert.active_since_s = now_s
        self._active[agent_id] = alert.amb_id
        self._transition(agent_id, self.EMERGENCY, now_s, reason)

    def _cancel(
        self,
        agent_id: str,
        amb_id: str,
        now_s: float,
        reason: str,
    ) -> None:
        if self._active[agent_id] == amb_id:
            self._leave_emergency(agent_id, now_s, reason)
        else:
            self._alerts[agent_id].pop(amb_id, None)

    def _leave_emergency(self, agent_id: str, now_s: float, reason: str) -> None:
        active_amb_id = self._active[agent_id]
        if active_amb_id is not None:
            self._alerts[agent_id].pop(active_amb_id, None)
        self._active[agent_id] = None
        self._recovery_started[agent_id] = now_s
        self._transition(agent_id, self.RECOVERY, now_s, reason)

    def _transition(self, agent_id: str, to_mode: str, now_s: float, reason: str) -> None:
        from_mode = self._modes[agent_id]
        if from_mode == to_mode:
            return
        self._modes[agent_id] = to_mode
        self.transition_log.append(
            {
                "time": now_s,
                "agent": agent_id,
                "from": from_mode,
                "to": to_mode,
                "reason": reason,
            }
        )

    def _validate_lead_time(self, lead_time_s: float | None) -> float:
        if lead_time_s is None:
            raise ValueError("lead_time_s is required for an ambulance alert")
        if (
            isinstance(lead_time_s, bool)
            or not math.isfinite(lead_time_s)
            or lead_time_s < 0
        ):
            raise ValueError("lead_time_s must be finite and non-negative")
        return lead_time_s

    def _check_agent_and_time(self, agent_id: str, now_s: float) -> None:
        self._check_agent(agent_id)
        if (
            isinstance(now_s, bool)
            or not math.isfinite(now_s)
            or now_s < 0
        ):
            raise ValueError("now_s must be finite and non-negative")

    def _check_agent(self, agent_id: str) -> None:
        if agent_id not in self.agent_ids:
            raise ValueError(f"unknown agent: {agent_id}")
