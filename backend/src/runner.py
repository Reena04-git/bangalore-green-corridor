"""Headless deterministic SUMO runner for Whitefield traffic scenarios."""

from __future__ import annotations

import argparse
import json
import logging
import math
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import yaml

from backend.app.agent import JunctionAgent
from backend.app.full_controller import FullEmergencyController
from backend.app.interfaces import SensorInterface
from backend.app.perception import SUMOSensor
from backend.app.sumo_signal_controller import SUMOSignalController
from backend.app.sumo_simulation import SUMOSimulation
from backend.src import config
from backend.src.demand_generator import generate_demand_file
from backend.experiments.metrics import compute_run_metrics


ADAPTIVE_CONFIG_FILE = (
    config.REPO_ROOT / "backend" / "experiments" / "config.yaml"
)
FULL_CONTROLLERS = {
    "full",
    "full_no_coordination",
    "full_no_advance",
    "full_no_recovery",
    "full_loss30",
    "full_loss100",
}


def _adaptive_settings() -> dict[str, Any]:
    """Load adaptive controller settings from the experiment configuration."""
    payload = yaml.safe_load(ADAPTIVE_CONFIG_FILE.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("adaptive"), dict):
        raise ValueError(
            f"Missing adaptive settings in experiment config: "
            f"{ADAPTIVE_CONFIG_FILE}"
        )
    settings = payload["adaptive"]
    required = {
        "min_green_s",
        "max_green_s",
        "decision_interval_s",
        "pressure_normalization",
    }
    missing = required - settings.keys()
    if missing:
        raise ValueError(
            f"Missing adaptive settings: {', '.join(sorted(missing))}"
        )
    return settings


def _read_tripinfo(path: Path) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    if not path.exists():
        raise FileNotFoundError(f"SUMO did not write tripinfo output: {path}")
    root = ET.parse(path).getroot()
    trips = [
        {
            "id": item.get("id", ""),
            "vehicle_type": item.get("vType", ""),
            "depart": float(item.get("depart", "0")),
            "arrival": float(item.get("arrival", "-1")),
            "depart_delay": float(item.get("departDelay", "0")),
            "duration": float(item.get("duration", "0")),
            "time_loss": float(item.get("timeLoss", "0")),
            "route_length_m": float(item.get("routeLength", "0")),
            "waiting_time": float(item.get("waitingTime", "0")),
            "completed": float(item.get("arrival", "-1")) >= 0,
        }
        for item in root.findall("tripinfo")
    ]
    ambulance_trip = next(
        (
            trip
            for trip in trips
            if trip["id"] == config.AMBULANCE_VEHICLE_ID and trip["completed"]
        ),
        None,
    )
    return trips, ambulance_trip


def _run_id(
    scenario: str,
    seed: int,
    controller: str,
    ambulance: bool,
    route_id: int,
    ambulance_departure_seconds: float | None,
) -> str:
    ambulance_suffix = f"ambulance_route{route_id}" if ambulance else "no_ambulance"
    if ambulance and ambulance_departure_seconds is not None:
        ambulance_suffix += f"_depart{ambulance_departure_seconds:g}"
    return f"{scenario}_seed{seed}_{controller}_{ambulance_suffix}"


def _trip_metrics_by_type(trips: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Summarize completed trips by SUMO vehicle type."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for trip in trips:
        if trip["completed"]:
            groups.setdefault(trip["vehicle_type"], []).append(trip)
    return {
        vehicle_type: {
            "completed": len(group),
            "mean_route_length_m": round(
                sum(trip["route_length_m"] for trip in group) / len(group), 3
            ),
            "mean_duration_s": round(
                sum(trip["duration"] for trip in group) / len(group), 3
            ),
            "mean_time_loss_s": round(
                sum(trip["time_loss"] for trip in group) / len(group), 3
            ),
            "mean_waiting_time_s": round(
                sum(trip["waiting_time"] for trip in group) / len(group), 3
            ),
            "mean_departure_delay_s": round(
                sum(trip["depart_delay"] for trip in group) / len(group), 3
            ),
        }
        for vehicle_type, group in sorted(groups.items())
    }


def run_simulation(
    scenario: str,
    seed: int,
    controller: str,
    route_id: int = 1,
    ambulance: bool = True,
    max_steps: int = config.TOTAL_DURATION_SECONDS,
    record_replay: bool = False,
    ambulance_departure_seconds: float | None = None,
    traci_port: int | None = None,
) -> dict[str, Any]:
    """Run one seeded simulation and return reproducible performance metrics."""
    if scenario not in config.SCENARIOS:
        raise ValueError(f"Unknown scenario: {scenario}")
    if controller not in {"fixed", "adaptive", "signals_off"} | FULL_CONTROLLERS:
        raise ValueError(
            "controller must be fixed, adaptive, signals_off, or a full variant."
        )
    if controller == "signals_off" and ambulance:
        raise ValueError(
            "The signals_off comparison cannot include an ambulance because "
            "the ambulance must obey traffic signals."
        )
    if seed < 0:
        raise ValueError("seed must be a non-negative integer")
    if ambulance_departure_seconds is not None and (
        not math.isfinite(ambulance_departure_seconds)
        or ambulance_departure_seconds < 0
    ):
        raise ValueError(
            "ambulance_departure_seconds must be a finite non-negative value"
        )
    if max_steps <= 0:
        raise ValueError("max_steps must be positive")
    if traci_port is not None and not 1 <= traci_port <= 65535:
        raise ValueError("traci_port must be between 1 and 65535")
    binary = shutil.which("sumo")
    if binary is None:
        raise FileNotFoundError("SUMO binary 'sumo' was not found on PATH")

    demand = generate_demand_file(
        scenario,
        seed,
        ambulance,
        route_id,
        ambulance_departure_seconds,
    )
    run_id = _run_id(
        scenario,
        seed,
        controller,
        ambulance,
        route_id,
        ambulance_departure_seconds,
    )
    run_dir = config.RESULTS_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    tripinfo_path = run_dir / "tripinfo.xml"
    sumo_log_path = run_dir / "sumo.log"
    event_log_path = run_dir / "events.jsonl"
    replay_path = run_dir / "replay.jsonl"
    fcd_path = run_dir / "fcd.xml"
    if record_replay:
        replay_path.write_text("", encoding="utf-8")

    command = [
        binary,
        "--net-file",
        str(config.NETWORK_FILE),
        "--route-files",
        str(demand.path),
        "--seed",
        str(seed),
        "--step-length",
        str(config.SIMULATION_STEP_SECONDS),
        "--end",
        str(max_steps * config.SIMULATION_STEP_SECONDS),
        "--time-to-teleport",
        str(config.TIME_TO_TELEPORT_SECONDS),
        "--tripinfo-output",
        str(tripinfo_path),
        "--tripinfo-output.write-unfinished",
        "true",
        "--no-step-log",
        "true",
        "--log",
        str(sumo_log_path),
    ]
    if controller == "signals_off":
        command.append("--tls.all-off")
    if record_replay:
        command.extend(["--fcd-output", str(fcd_path)])

    inserted_ids: set[str] = set()
    completed_ids: set[str] = set()
    teleported_ids: set[str] = set()
    entry_events: list[dict[str, object]] = []
    ambulance_actual_insertion_s: float | None = None
    ambulance_stops = 0
    previous_ambulance_speed: float | None = None
    replay_observations = 0
    queue_samples: list[dict[str, int]] = []
    label = f"whitefield_{run_id}"
    simulation: SUMOSimulation | None = None

    try:
        simulation = SUMOSimulation(command, label, port=traci_port)
        sensor: SensorInterface = SUMOSensor(
            simulation.connection,
            config.AGENTS_FILE,
            config.AMBULANCE_VEHICLE_ID,
        )
        adaptive_settings = (
            _adaptive_settings() if controller == "adaptive" else None
        )
        adaptive_agents: list[JunctionAgent] = []
        full_controller: FullEmergencyController | None = None
        signal_controller = (
            SUMOSignalController(simulation.connection)
            if adaptive_settings is not None
            or controller in FULL_CONTROLLERS and ambulance
            else None
        )
        if adaptive_settings is not None:
            assert signal_controller is not None
            agent_configurations = json.loads(
                config.AGENTS_FILE.read_text(encoding="utf-8")
            )["agents"]
            adaptive_agents = [
                JunctionAgent.from_config(
                    agent_configuration,
                    sensor,
                    signal_controller,
                )
                for agent_configuration in agent_configurations
            ]
        if controller in FULL_CONTROLLERS and ambulance:
            route_payload = json.loads(
                config.AMBULANCE_ROUTES_FILE.read_text(encoding="utf-8")
            )["routes"]
            if not 1 <= route_id <= len(route_payload):
                raise ValueError(f"Unknown ambulance route ID: {route_id}")
            assert signal_controller is not None
            full_controller = FullEmergencyController(
                variant=controller,
                seed=seed,
                ambulance_id=config.AMBULANCE_VEHICLE_ID,
                route_edges=tuple(route_payload[route_id - 1]["route_edges"]),
                network_file=config.NETWORK_FILE,
                agents_file=config.AGENTS_FILE,
                sensor=sensor,
                signal_controller=signal_controller,
            )
        with event_log_path.open("w", encoding="utf-8") as event_log:
            event_log.write(
                json.dumps(
                    {
                        "event": "run_configuration",
                        "run_id": run_id,
                        "scenario": scenario,
                        "seed": seed,
                        "controller": controller,
                        "ambulance": ambulance,
                        "route_id": route_id if ambulance else None,
                        "traffic_lights": (
                            "off"
                            if controller == "signals_off"
                            else "adaptive"
                            if controller == "adaptive"
                            else "emergency"
                            if controller in FULL_CONTROLLERS and ambulance
                            else "static"
                        ),
                        "adaptive_settings": adaptive_settings,
                        "warmup_s": config.WARMUP_SECONDS,
                        "demand_start_s": config.DEMAND_START_SECONDS,
                        "demand_end_s": config.DEMAND_END_SECONDS,
                        "max_steps": max_steps,
                        "step_length_s": config.SIMULATION_STEP_SECONDS,
                        "ambulance_departure_base_s": (
                            config.AMBULANCE_BASE_DEPARTURE_SECONDS
                            if ambulance
                            else None
                        ),
                        "ambulance_departure_s": demand.ambulance_departure_s,
                        "ambulance_departure_seed_offset_s": (
                            round(
                                demand.ambulance_departure_s
                                - config.AMBULANCE_BASE_DEPARTURE_SECONDS,
                                6,
                            )
                            if ambulance
                            and demand.ambulance_departure_s is not None
                            else None
                        ),
                        "time_to_teleport_s": config.TIME_TO_TELEPORT_SECONDS,
                    },
                    sort_keys=True,
                )
                + "\n"
            )
            for agent in adaptive_agents:
                tls_ids = list(agent.tls_ids)
                logging.getLogger(__name__).info(
                    "Adaptive agent %s controls TLS IDs %s",
                    agent.agent_id,
                    tls_ids,
                )
                event_log.write(
                    json.dumps(
                        {
                            "event": "adaptive_agent_initialized",
                            "agent_id": agent.agent_id,
                            "tls_ids": tls_ids,
                        },
                        sort_keys=True,
                    )
                    + "\n"
                )
            while (
                simulation.time < max_steps * config.SIMULATION_STEP_SECONDS
                and simulation.min_expected_number > 0
            ):
                if adaptive_settings is not None:
                    for agent in adaptive_agents:
                        adaptive_events = agent.update_adaptive(
                            simulation.time,
                            min_green_s=float(adaptive_settings["min_green_s"]),
                            max_green_s=float(adaptive_settings["max_green_s"]),
                            decision_interval_s=float(
                                adaptive_settings["decision_interval_s"]
                            ),
                            pressure_normalization=str(
                                adaptive_settings["pressure_normalization"]
                            ),
                        )
                        for event in adaptive_events:
                            event_log.write(
                                json.dumps(event, sort_keys=True) + "\n"
                            )
                simulation.simulation_step()
                now = simulation.time
                if round(now) % 10 == 0:
                    queue_samples.append(sensor.agent_queue_lengths())
                inserted_ids.update(simulation.departed_ids())
                arrived_this_step = simulation.arrived_ids()
                completed_ids.update(arrived_this_step)
                if (
                    ambulance
                    and config.AMBULANCE_VEHICLE_ID in simulation.departed_ids()
                ):
                    actual_departure = simulation.vehicle_departure_time(
                        config.AMBULANCE_VEHICLE_ID
                    )
                    ambulance_actual_insertion_s = actual_departure
                    event_log.write(
                        json.dumps(
                            {
                                "event": "ambulance_inserted",
                                "vehicle_id": config.AMBULANCE_VEHICLE_ID,
                                "time_s": actual_departure,
                                "planned_departure_s": demand.ambulance_departure_s,
                                "actual_insertion_time_s": actual_departure,
                                "pending_insertion_delay_s": (
                                    actual_departure
                                    - float(demand.ambulance_departure_s)
                                ),
                            },
                            sort_keys=True,
                        )
                        + "\n"
                    )
                for vehicle_id in simulation.starting_teleport_ids():
                    teleported_ids.add(vehicle_id)
                    event_log.write(
                        json.dumps(
                            {
                                "event": "teleport_started",
                                "time_s": now,
                                "vehicle_id": vehicle_id,
                            },
                            sort_keys=True,
                        )
                        + "\n"
                    )

                for event in sensor.record_ambulance_junction_entries():
                    entry_events.append(event)
                    event_log.write(
                        json.dumps(event, sort_keys=True) + "\n"
                    )
                lane_transition = sensor.ambulance_lane_transition()
                if lane_transition is not None:
                    event_log.write(
                        json.dumps(lane_transition, sort_keys=True) + "\n"
                    )

                if full_controller is not None:
                    for event in full_controller.update(
                        now,
                        sensor.ambulance_route_state(),
                        ambulance_arrived=(
                            config.AMBULANCE_VEHICLE_ID in arrived_this_step
                        ),
                    ):
                        event_log.write(json.dumps(event, sort_keys=True) + "\n")

                if (
                    ambulance
                    and config.AMBULANCE_VEHICLE_ID in simulation.vehicle_ids
                ):
                    speed = simulation.vehicle_speed(
                        config.AMBULANCE_VEHICLE_ID
                    )
                    if (
                        previous_ambulance_speed is not None
                        and previous_ambulance_speed >= 0.1
                        and speed < 0.1
                    ):
                        ambulance_stops += 1
                    previous_ambulance_speed = speed

                if record_replay and int(now) % 5 == 0:
                    with replay_path.open("a", encoding="utf-8") as replay_log:
                        replay_log.write(
                            json.dumps(
                                sensor.replay_snapshot(),
                                sort_keys=True,
                            )
                            + "\n"
                        )
                    replay_observations += 1
    finally:
        if simulation is not None:
            simulation.close()

    trips, ambulance_trip = _read_tripinfo(tripinfo_path)
    if not trips:
        raise RuntimeError(f"SUMO completed without writing any trips: {run_id}")
    if not inserted_ids:
        raise RuntimeError(f"No vehicles were inserted in simulation run {run_id}")
    finished_time_losses = [
        trip["time_loss"] for trip in trips if trip["completed"]
    ]
    if not finished_time_losses:
        raise RuntimeError(f"No vehicles completed in simulation run {run_id}")
    mean_time_loss = sum(finished_time_losses) / len(finished_time_losses)
    completed_trips = [trip for trip in trips if trip["completed"]]
    actual_ambulance_departure = (
        ambulance_trip["depart"]
        if ambulance_trip is not None
        else ambulance_actual_insertion_s
    )
    ambulance_pending_delay = (
        actual_ambulance_departure - demand.ambulance_departure_s
        if actual_ambulance_departure is not None
        and demand.ambulance_departure_s is not None
        else None
    )
    agent_ids = [
        agent["agent_id"]
        for agent in json.loads(config.AGENTS_FILE.read_text(encoding="utf-8"))[
            "agents"
        ]
    ]
    run_metrics = compute_run_metrics(
        trips=trips,
        queue_samples=queue_samples,
        ambulance_entries=entry_events,
        teleported_vehicle_ids=teleported_ids,
        agent_ids=agent_ids,
        ambulance_id=config.AMBULANCE_VEHICLE_ID,
        ambulance_stops=ambulance_stops,
    )
    adaptive_agent_stats = [
        agent.adaptive_statistics() for agent in adaptive_agents
    ]
    emergency_metrics: dict[str, object] = (
        full_controller.summary_metrics()
        if full_controller is not None
        else {
            "preempted_junction_count": 0,
            "mean_hold_time_s_by_agent": {},
            "mean_recovery_time_s": 0.0,
            "messages_sent": 0,
            "messages_dropped": 0,
            "mode_state_by_agent": {},
        }
    )
    result: dict[str, Any] = {
        "run_id": run_id,
        "scenario": scenario,
        "seed": seed,
        "controller": controller,
        "adaptive_agent_stats": (
            adaptive_agent_stats if controller == "adaptive" else None
        ),
        "route_id": route_id if ambulance else None,
        "ambulance": ambulance,
        "vehicles_planned": demand.planned_vehicle_count,
        "vehicles_inserted": len(inserted_ids),
        "vehicles_completed": len(completed_ids),
        "vehicles_unfinished": len(inserted_ids - completed_ids),
        "vehicles_not_inserted": demand.planned_vehicle_count - len(inserted_ids),
        "corridor_vehicles_planned": demand.planned_corridor_vehicle_count,
        "teleports": len(teleported_ids),
        "teleport_percentage": round(
            len(teleported_ids) / len(inserted_ids) * 100.0,
            3,
        ),
        "teleport_vehicle_ids": sorted(teleported_ids),
        "mean_time_loss_s": round(mean_time_loss, 3),
        "mean_trip_length_m": round(
            sum(trip["route_length_m"] for trip in completed_trips)
            / len(completed_trips),
            3,
        ),
        "mean_trip_duration_s": round(
            sum(trip["duration"] for trip in completed_trips)
            / len(completed_trips),
            3,
        ),
        "trip_metrics_by_vehicle_type": _trip_metrics_by_type(trips),
        "ambulance_planned_departure_s": (
            demand.ambulance_departure_s if ambulance else None
        ),
        "ambulance_actual_insertion_s": actual_ambulance_departure,
        "ambulance_pending_insertion_delay_s": (
            round(ambulance_pending_delay, 3)
            if ambulance_pending_delay is not None
            else None
        ),
        "ambulance_tripinfo_departure_delay_s": (
            ambulance_trip["depart_delay"] if ambulance_trip is not None else None
        ),
        "ambulance_arrival_s": (
            ambulance_trip["arrival"] if ambulance_trip is not None else None
        ),
        "ambulance_route_length_m": (
            ambulance_trip["route_length_m"] if ambulance_trip is not None else None
        ),
        "ambulance_travel_time_s": (
            round(ambulance_trip["duration"], 3)
            if ambulance_trip is not None
            else None
        ),
        "ambulance_stops": ambulance_stops if ambulance else None,
        "ambulance_junction_entries": len(entry_events),
        "ambulance_red_entries": sum(
            bool(event["entered_on_red"]) for event in entry_events
        ),
        "ambulance_junction_timeline": entry_events,
        **emergency_metrics,
        "time_to_teleport_s": config.TIME_TO_TELEPORT_SECONDS,
        "max_steps": max_steps,
        "base_demand_flow_rates_vehicles_per_hour": (
            config.SCENARIOS[scenario].flow_rates_vehicles_per_hour
        ),
        "corridor_flow_rates_vehicles_per_hour": {
            vehicle_type: round(rate, 3)
            for vehicle_type, rate in (
                demand.corridor_flow_rates_vehicles_per_hour.items()
            )
        },
        "demand_flow_rates_vehicles_per_hour": {
            vehicle_type: round(
                config.SCENARIOS[scenario].flow_rates_vehicles_per_hour[
                    vehicle_type
                ]
                + demand.corridor_flow_rates_vehicles_per_hour[vehicle_type],
                3,
            )
            for vehicle_type in config.SCENARIOS[
                scenario
            ].flow_rates_vehicles_per_hour
        },
        "od_pairs": demand.origin_destination_pairs,
        "tripinfo_path": str(tripinfo_path.relative_to(config.REPO_ROOT)),
        "event_log_path": str(event_log_path.relative_to(config.REPO_ROOT)),
        "sumo_log_path": str(sumo_log_path.relative_to(config.REPO_ROOT)),
        "replay_path": (
            str(replay_path.relative_to(config.REPO_ROOT))
            if record_replay
            else None
        ),
        "fcd_path": (
            str(fcd_path.relative_to(config.REPO_ROOT))
            if record_replay
            else None
        ),
        "replay_observations": replay_observations,
        **run_metrics,
    }
    summary_path = run_dir / "summary.json"
    summary_path.write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    if full_controller is not None and ambulance_trip is not None:
        if result["ambulance_red_entries"] != 0:
            raise RuntimeError(
                "Emergency controller safety violation: ambulance entered "
                f"{result['ambulance_red_entries']} junctions on red; see "
                f"{event_log_path}"
            )
        non_normal_agents = {
            agent_id: mode
            for agent_id, mode in emergency_metrics["mode_state_by_agent"].items()
            if mode != "NORMAL"
        }
        if non_normal_agents:
            raise RuntimeError(
                "Emergency controller did not recover all route agents: "
                f"{non_normal_agents}"
            )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=sorted(config.SCENARIOS), required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument(
        "--controller",
        choices=["fixed", "adaptive", "signals_off", *sorted(FULL_CONTROLLERS)],
        default="fixed",
    )
    parser.add_argument("--route-id", type=int, default=1)
    parser.add_argument(
        "--ambulance",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    parser.add_argument("--max-steps", type=int, default=config.TOTAL_DURATION_SECONDS)
    parser.add_argument("--record-replay", action="store_true")
    parser.add_argument("--ambulance-departure", type=float)
    parser.add_argument("--traci-port", type=int)
    args = parser.parse_args()
    result = run_simulation(
        scenario=args.scenario,
        seed=args.seed,
        controller=args.controller,
        route_id=args.route_id,
        ambulance=args.ambulance,
        max_steps=args.max_steps,
        record_replay=args.record_replay,
        ambulance_departure_seconds=args.ambulance_departure,
        traci_port=args.traci_port,
    )
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
