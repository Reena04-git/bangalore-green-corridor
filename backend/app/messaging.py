"""In-memory, deterministic messaging for emergency corridor agents."""

from __future__ import annotations

import json
import math
import random
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


MESSAGE_TYPES = {"AMBULANCE_ALERT", "ETA_UPDATE", "CANCEL", "RELEASE"}
MESSAGE_FIELDS = {
    "msg_id",
    "type",
    "amb_id",
    "route",
    "hop_index",
    "eta_s",
    "sent_time",
    "sender",
}


def load_agent_neighbours(agents_file: Path) -> dict[str, set[str]]:
    """Load the undirected agent-neighbour graph from agents.json."""
    payload = json.loads(agents_file.read_text(encoding="utf-8"))
    agents = payload.get("agents")
    if not isinstance(agents, list):
        raise ValueError("agents.json must contain an agents list")

    neighbours: dict[str, set[str]] = {}
    for agent in agents:
        agent_id = agent.get("agent_id")
        if not isinstance(agent_id, str) or not agent_id:
            raise ValueError("each agent must have a non-empty agent_id")
        neighbours[agent_id] = {
            entry["agent_id"] for entry in agent.get("neighbours", [])
        }

    for agent_id, adjacent in neighbours.items():
        unknown = adjacent - neighbours.keys()
        if unknown:
            raise ValueError(
                f"agent {agent_id} has unknown neighbours: {sorted(unknown)}"
            )
    return neighbours


def validate_message(
    message: Mapping[str, object],
    agent_ids: set[str] | frozenset[str],
) -> None:
    """Validate the exact message shape and its JSON-compatible field values."""
    if not isinstance(message, Mapping) or set(message) != MESSAGE_FIELDS:
        raise ValueError(f"message fields must be exactly {sorted(MESSAGE_FIELDS)}")

    for field in ("msg_id", "amb_id", "sender"):
        value = message[field]
        if not isinstance(value, str) or not value:
            raise ValueError(f"{field} must be a non-empty string")
    if message["sender"] not in agent_ids:
        raise ValueError(f"unknown sender: {message['sender']}")

    message_type = message["type"]
    if not isinstance(message_type, str) or message_type not in MESSAGE_TYPES:
        raise ValueError(f"unsupported message type: {message['type']}")

    route = message["route"]
    if (
        not isinstance(route, list)
        or not route
        or any(not isinstance(agent_id, str) or agent_id not in agent_ids for agent_id in route)
        or len(route) != len(set(route))
    ):
        raise ValueError("route must be a non-empty list of unique known agent IDs")

    hop_index = message["hop_index"]
    if (
        isinstance(hop_index, bool)
        or not isinstance(hop_index, int)
        or not 0 <= hop_index < len(route)
    ):
        raise ValueError("hop_index must identify an agent in route")

    eta_s = message["eta_s"]
    if not isinstance(eta_s, Mapping):
        raise ValueError("eta_s must map agent IDs to seconds")
    for agent_id, eta in eta_s.items():
        if agent_id not in agent_ids:
            raise ValueError(f"unknown ETA agent: {agent_id}")
        if (
            isinstance(eta, bool)
            or not isinstance(eta, (int, float))
            or not math.isfinite(eta)
            or eta < 0
        ):
            raise ValueError(f"ETA for {agent_id} must be a finite non-negative number")

    sent_time = message["sent_time"]
    if (
        isinstance(sent_time, bool)
        or not isinstance(sent_time, (int, float))
        or not math.isfinite(sent_time)
        or sent_time < 0
    ):
        raise ValueError("sent_time must be a finite non-negative number")


@dataclass(frozen=True)
class MessageBusConfig:
    """Tuning parameters for a seeded in-memory message bus."""

    latency_s: float = 1.0
    loss_probability: float = 0.0
    seed: int = 0

    def __post_init__(self) -> None:
        if not math.isfinite(self.latency_s) or self.latency_s < 0:
            raise ValueError("latency_s must be finite and non-negative")
        if (
            not math.isfinite(self.loss_probability)
            or not 0 <= self.loss_probability <= 1
        ):
            raise ValueError("loss_probability must be between 0 and 1")


@dataclass(frozen=True)
class _Envelope:
    recipient: str
    message: dict[str, object]
    delivery_time_s: float
    sequence: int


class MessageBus:
    """Queue validated messages and deliver them after fixed latency."""

    def __init__(
        self,
        neighbours: Mapping[str, set[str] | frozenset[str]],
        config: MessageBusConfig | None = None,
    ) -> None:
        self.config = config or MessageBusConfig()
        self.neighbours = {
            agent_id: set(adjacent) for agent_id, adjacent in neighbours.items()
        }
        self.agent_ids = frozenset(self.neighbours)
        for agent_id, adjacent in self.neighbours.items():
            if agent_id in adjacent or not adjacent <= self.agent_ids:
                raise ValueError(f"invalid neighbour list for {agent_id}")
        self._rng = random.Random(self.config.seed)
        self._pending: deque[_Envelope] = deque()
        self._sequence = 0
        self.log: list[dict[str, object]] = []

    @classmethod
    def from_agents_file(
        cls,
        agents_file: Path,
        config: MessageBusConfig | None = None,
    ) -> MessageBus:
        """Create a bus using the graph in an agents.json file."""
        return cls(load_agent_neighbours(agents_file), config)

    def send(
        self,
        sender: str,
        recipient: str,
        message: Mapping[str, object],
        now_s: float,
    ) -> bool:
        """Validate and enqueue a neighbour message, returning whether it survived loss."""
        try:
            validate_message(message, self.agent_ids)
            if sender not in self.agent_ids or recipient not in self.agent_ids:
                raise ValueError("sender and recipient must be known agents")
            if message["sender"] != sender:
                raise ValueError("message sender does not match send() sender")
            if recipient not in self.neighbours[sender]:
                raise ValueError(f"{sender} cannot send to non-neighbour {recipient}")
            if (
                isinstance(now_s, bool)
                or not isinstance(now_s, (int, float))
                or not math.isfinite(now_s)
                or now_s < 0
            ):
                raise ValueError("now_s must be finite and non-negative")
        except ValueError as error:
            self.log.append(
                {
                    "event": "send",
                    "sender": sender,
                    "recipient": recipient,
                    "status": "rejected",
                    "error": str(error),
                }
            )
            raise

        payload = json.loads(json.dumps(message))
        self.log.append(
            {
                "event": "send",
                "sender": sender,
                "recipient": recipient,
                "msg_id": payload["msg_id"],
                "time_s": float(now_s),
                "status": "sent",
            }
        )
        if self._rng.random() < self.config.loss_probability:
            self.log.append(
                {
                    "event": "drop",
                    "sender": sender,
                    "recipient": recipient,
                    "msg_id": payload["msg_id"],
                    "time_s": float(now_s),
                }
            )
            return False

        self._pending.append(
            _Envelope(
                recipient=recipient,
                message=payload,
                delivery_time_s=float(now_s) + self.config.latency_s,
                sequence=self._sequence,
            )
        )
        self._sequence += 1
        return True

    def receive(self, agent_id: str, now_s: float) -> list[dict[str, object]]:
        """Return all messages for an agent whose latency has elapsed."""
        if agent_id not in self.agent_ids:
            raise ValueError(f"unknown receiving agent: {agent_id}")
        if (
            isinstance(now_s, bool)
            or not isinstance(now_s, (int, float))
            or not math.isfinite(now_s)
            or now_s < 0
        ):
            raise ValueError("now_s must be finite and non-negative")

        due = sorted(
            (
                envelope
                for envelope in self._pending
                if envelope.recipient == agent_id
                and envelope.delivery_time_s <= now_s
            ),
            key=lambda envelope: (envelope.delivery_time_s, envelope.sequence),
        )
        due_sequences = {envelope.sequence for envelope in due}
        self._pending = deque(
            envelope
            for envelope in self._pending
            if envelope.sequence not in due_sequences
        )
        received: list[dict[str, object]] = []
        for envelope in due:
            validate_message(envelope.message, self.agent_ids)
            received.append(json.loads(json.dumps(envelope.message)))
            self.log.append(
                {
                    "event": "receive",
                    "recipient": agent_id,
                    "sender": envelope.message["sender"],
                    "msg_id": envelope.message["msg_id"],
                    "time_s": float(now_s),
                }
            )
        return received

    def forward_alert(
        self,
        receiving_agent: str,
        message: Mapping[str, object],
        updated_eta_s: Mapping[str, float],
        now_s: float,
    ) -> bool:
        """Forward an alert to the next route agent, updating its ETA estimates."""
        validate_message(message, self.agent_ids)
        if message["type"] != "AMBULANCE_ALERT":
            raise ValueError("only AMBULANCE_ALERT messages may be forwarded")
        route = message["route"]
        hop_index = message["hop_index"]
        if route[hop_index] != receiving_agent:
            raise ValueError("receiving agent does not match the current route hop")
        next_index = hop_index + 1
        if next_index >= len(route):
            return False

        eta_s = dict(message["eta_s"])
        eta_s.update(updated_eta_s)
        forwarded = {
            **message,
            "msg_id": f"{message['msg_id']}:{receiving_agent}:{next_index}",
            "hop_index": next_index,
            "eta_s": eta_s,
            "sent_time": now_s,
            "sender": receiving_agent,
        }
        validate_message(forwarded, self.agent_ids)
        return self.send(receiving_agent, route[next_index], forwarded, now_s)
