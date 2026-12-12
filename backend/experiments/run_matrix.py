"""Run deterministic scenario/seed/controller/route experiment matrices."""

from __future__ import annotations

import argparse
import csv
import json
import logging
import multiprocessing
import os
import socket
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import yaml

from backend.src import config as simulation_config
from backend.src.runner import run_simulation


ROOT = simulation_config.REPO_ROOT
EXPERIMENT_DIR = ROOT / "backend" / "experiments"
DEFAULT_CONFIG = EXPERIMENT_DIR / "config.yaml"
RESULTS_DIR = ROOT / "results"
CSV_PATH = RESULTS_DIR / "runs.csv"
JSONL_PATH = RESULTS_DIR / "runs.jsonl"
LOG_PATH = RESULTS_DIR / "run_matrix.log"
CSV_FIELDS = (
    "run_id",
    "status",
    "scenario",
    "seed",
    "route_id",
    "controller",
    "ambulance",
    "runtime_seconds",
    "civilian_completed",
    "civilian_unfinished",
    "civilian_teleports",
    "civilian_mean_time_loss_s",
    "civilian_p95_time_loss_s",
    "civilian_mean_waiting_time_s",
    "queue_length_by_agent",
    "ambulance_travel_time_s",
    "ambulance_stops",
    "ambulance_waiting_time_s",
    "ambulance_red_entries",
    "ambulance_wait_by_agent_s",
    "preempted_junction_count",
    "mean_hold_time_s_by_agent",
    "mean_recovery_time_s",
    "messages_sent",
    "messages_dropped",
    "mode_state_by_agent",
    "adaptive_agent_stats",
    "error",
)
JSON_FIELDS = {
    "queue_length_by_agent",
    "ambulance_wait_by_agent_s",
    "mean_hold_time_s_by_agent",
    "mode_state_by_agent",
    "adaptive_agent_stats",
}
INTEGER_FIELDS = {
    "seed",
    "route_id",
    "civilian_completed",
    "civilian_unfinished",
    "civilian_teleports",
    "ambulance_stops",
    "ambulance_red_entries",
    "preempted_junction_count",
    "messages_sent",
    "messages_dropped",
}
FLOAT_FIELDS = {
    "runtime_seconds",
    "civilian_mean_time_loss_s",
    "civilian_p95_time_loss_s",
    "civilian_mean_waiting_time_s",
    "ambulance_travel_time_s",
    "ambulance_waiting_time_s",
    "mean_recovery_time_s",
}
_PORT_QUEUE: Any = None


def _configure_worker(port_queue: Any) -> None:
    """Make the parent-provided unique TraCI ports available to workers."""
    global _PORT_QUEUE
    _PORT_QUEUE = port_queue


def _run_task(task: dict[str, Any]) -> dict[str, Any]:
    """Run one matrix entry and convert exceptions into explicit failed rows."""
    port = _PORT_QUEUE.get()
    started = time.perf_counter()
    row: dict[str, Any] = {
        "run_id": task["run_id"],
        "status": "failed",
        "scenario": task["scenario"],
        "seed": task["seed"],
        "route_id": task["route_id"],
        "controller": task["controller"],
        "ambulance": True,
        "runtime_seconds": None,
        "error": None,
    }
    try:
        result = run_simulation(
            scenario=task["scenario"],
            seed=task["seed"],
            controller=task["controller"],
            route_id=task["route_id"],
            ambulance=True,
            traci_port=port,
        )
        row.update({field: result.get(field) for field in CSV_FIELDS})
        row["status"] = "success"
    except Exception as error:
        row["error"] = f"{type(error).__name__}: {error}"
        logging.exception("Run %s failed", task["run_id"])
    finally:
        row["runtime_seconds"] = round(time.perf_counter() - started, 3)
        _PORT_QUEUE.put(port)
    return row


def _run_id(scenario: str, seed: int, controller: str, route_id: int) -> str:
    return f"{scenario}_seed{seed}_{controller}_ambulance_route{route_id}"


def _identity(row: dict[str, Any]) -> tuple[str, int, int, str]:
    return (
        str(row["scenario"]),
        int(row["seed"]),
        int(row["route_id"]),
        str(row["controller"]),
    )


def _load_yaml(path: Path) -> dict[str, Any]:
    """Load and minimally validate the YAML experiment definition."""
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Experiment configuration must be a mapping: {path}")
    required = {"controllers", "scenarios", "seeds", "routes"}
    missing = required - payload.keys()
    if missing:
        raise ValueError(f"Missing experiment configuration fields: {sorted(missing)}")
    return payload


def _csv_value(value: str, field: str) -> Any:
    if value == "":
        return None
    if field in JSON_FIELDS:
        return json.loads(value)
    if field in INTEGER_FIELDS:
        return int(value)
    if field in FLOAT_FIELDS:
        return float(value)
    if field == "ambulance":
        return value.lower() == "true"
    return value


def _load_existing_runs() -> dict[tuple[str, int, int, str], dict[str, Any]]:
    if not CSV_PATH.exists():
        return {}
    with CSV_PATH.open(newline="", encoding="utf-8") as file:
        rows = csv.DictReader(file)
        return {
            _identity(
                {
                    field: _csv_value(value, field)
                    for field, value in row.items()
                    if field is not None
                }
            ): {
                field: _csv_value(value, field)
                for field, value in row.items()
                if field is not None
            }
            for row in rows
        }


def _persist_runs(
    records: dict[tuple[str, int, int, str], dict[str, Any]]
) -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    ordered = [records[key] for key in sorted(records)]
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        newline="",
        dir=RESULTS_DIR,
        prefix="runs.",
        suffix=".csv.tmp",
        delete=False,
    ) as temporary_csv:
        writer = csv.DictWriter(
            temporary_csv,
            fieldnames=CSV_FIELDS,
            lineterminator="\n",
        )
        writer.writeheader()
        for row in ordered:
            writer.writerow(
                {
                    field: (
                        json.dumps(row[field], sort_keys=True, separators=(",", ":"))
                        if field in JSON_FIELDS and row.get(field) is not None
                        else row.get(field)
                    )
                    for field in CSV_FIELDS
                }
            )
        csv_temp_path = Path(temporary_csv.name)
    try:
        csv_temp_path.replace(CSV_PATH)
    finally:
        csv_temp_path.unlink(missing_ok=True)

    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=RESULTS_DIR,
        prefix="runs.",
        suffix=".jsonl.tmp",
        delete=False,
    ) as temporary_jsonl:
        for row in ordered:
            temporary_jsonl.write(json.dumps(row, sort_keys=True) + "\n")
        jsonl_temp_path = Path(temporary_jsonl.name)
    try:
        jsonl_temp_path.replace(JSONL_PATH)
    finally:
        jsonl_temp_path.unlink(missing_ok=True)


def _free_local_ports(count: int) -> list[int]:
    """Find distinct ephemeral TCP ports for concurrent local TraCI sessions."""
    sockets: list[socket.socket] = []
    try:
        ports: list[int] = []
        for _ in range(count):
            probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            probe.bind(("127.0.0.1", 0))
            sockets.append(probe)
            ports.append(int(probe.getsockname()[1]))
        return ports
    finally:
        for probe in sockets:
            probe.close()


def _select_values(
    requested: list[Any] | None,
    configured: list[Any],
    label: str,
) -> list[Any]:
    selected = configured if requested is None else requested
    invalid = set(selected) - set(configured)
    if invalid:
        raise ValueError(f"Unknown {label}: {sorted(invalid)}")
    return selected


def run_matrix(args: argparse.Namespace) -> None:
    """Execute selected runs, persist progress, and continue after run failures."""
    payload = _load_yaml(args.config)
    configured_controllers = payload["controllers"]
    if any(not isinstance(item, dict) for item in configured_controllers):
        raise ValueError("Each controller entry must define name and enabled")
    all_controllers = [item["name"] for item in configured_controllers]
    enabled_controllers = [
        item["name"] for item in configured_controllers if item.get("enabled")
    ]
    scenarios = _select_values(args.scenarios, payload["scenarios"], "scenarios")
    controllers = _select_values(
        args.controllers, enabled_controllers, "enabled controllers"
    )
    routes = _select_values(args.routes, payload["routes"], "routes")
    if args.seeds is None:
        seed_groups = payload["seeds"]
        seeds = (
            seed_groups["tuning"]
            if args.seed_set == "tuning"
            else seed_groups["evaluation"]
            if args.seed_set == "evaluation"
            else seed_groups["tuning"] + seed_groups["evaluation"]
        )
    else:
        seeds = args.seeds
    if any(seed < 0 for seed in seeds):
        raise ValueError("Seeds must be non-negative integers")
    if not set(all_controllers) >= set(controllers):
        raise ValueError("Requested controller is not listed in config.yaml")

    records = _load_existing_runs()
    tasks = [
        {
            "scenario": scenario,
            "seed": seed,
            "route_id": route_id,
            "controller": controller,
            "run_id": _run_id(scenario, seed, controller, route_id),
        }
        for scenario in scenarios
        for seed in seeds
        for route_id in routes
        for controller in controllers
        if (
            scenario,
            seed,
            route_id,
            controller,
        )
        not in records
        or args.rerun
        or records[(scenario, seed, route_id, controller)].get("status")
        != "success"
    ]
    logger = logging.getLogger("run_matrix")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    for handler in (logging.StreamHandler(), logging.FileHandler(LOG_PATH)):
        handler.setFormatter(formatter)
        logger.addHandler(handler)

    skipped = (
        len(scenarios) * len(seeds) * len(routes) * len(controllers) - len(tasks)
    )
    if not tasks:
        logger.info("No pending runs; skipped %d completed runs", skipped)
        return
    cpu_count = os.cpu_count() or 1
    desired_workers = args.workers or max(1, cpu_count - 2)
    worker_count = min(desired_workers, len(tasks))
    logger.info(
        "Starting %d runs with %d workers (%d CPU cores, %d completed runs skipped)",
        len(tasks),
        worker_count,
        cpu_count,
        skipped,
    )
    context = multiprocessing.get_context("spawn")
    port_queue = context.Queue()
    for port in _free_local_ports(worker_count):
        port_queue.put(port)
    completed = 0
    try:
        with ProcessPoolExecutor(
            max_workers=worker_count,
            mp_context=context,
            initializer=_configure_worker,
            initargs=(port_queue,),
        ) as executor:
            futures = [executor.submit(_run_task, task) for task in tasks]
            for future in as_completed(futures):
                row = future.result()
                records[_identity(row)] = row
                _persist_runs(records)
                completed += 1
                logger.info(
                    "[%d/%d] %s %s in %.3f s%s",
                    completed,
                    len(tasks),
                    row["status"].upper(),
                    row["run_id"],
                    row["runtime_seconds"],
                    f": {row['error']}" if row.get("error") else "",
                )
    except BaseException:
        logger.exception("Experiment batch interrupted; completed runs are persisted")
        raise
    finally:
        port_queue.close()
        port_queue.join_thread()
    failed = sum(row.get("status") != "success" for row in records.values())
    logger.info(
        "Batch complete: %d completed in this batch, %d failures in results",
        completed,
        failed,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--scenarios", nargs="+")
    parser.add_argument("--seeds", nargs="+", type=int)
    parser.add_argument(
        "--seed-set", choices=("all", "tuning", "evaluation"), default="all"
    )
    parser.add_argument("--controllers", nargs="+")
    parser.add_argument("--routes", nargs="+", type=int)
    parser.add_argument("--workers", type=int)
    parser.add_argument(
        "--rerun",
        action="store_true",
        help="Rerun selected entries even when successful results already exist",
    )
    args = parser.parse_args()
    if args.workers is not None and args.workers < 1:
        parser.error("--workers must be at least one")
    run_matrix(args)


if __name__ == "__main__":
    main()
