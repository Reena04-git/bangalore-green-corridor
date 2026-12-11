"""Summarize evaluation-seed experiment runs and paired controller effects."""

from __future__ import annotations

import csv
import json
import math
import os
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import yaml


ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "backend" / "experiments" / "config.yaml"
RUNS_PATH = ROOT / "results" / "runs.csv"
SUMMARY_JSON_PATH = ROOT / "results" / "summary.json"
SUMMARY_MD_PATH = ROOT / "results" / "summary.md"
METRICS = (
    "ambulance_travel_time_s",
    "ambulance_stops",
    "ambulance_waiting_time_s",
    "ambulance_red_entries",
    "civilian_mean_time_loss_s",
    "civilian_p95_time_loss_s",
    "civilian_mean_waiting_time_s",
    "civilian_teleports",
    "civilian_unfinished",
)
PAIRED_METRICS = (
    "ambulance_travel_time_s",
    "ambulance_stops",
    "civilian_mean_time_loss_s",
    "civilian_p95_time_loss_s",
)
METRIC_LABELS = {
    "ambulance_travel_time_s": "Ambulance travel (s)",
    "ambulance_stops": "Ambulance stops",
    "ambulance_waiting_time_s": "Ambulance waiting (s)",
    "ambulance_red_entries": "Ambulance red entries",
    "civilian_mean_time_loss_s": "Civilian mean time loss (s)",
    "civilian_p95_time_loss_s": "Civilian p95 time loss (s)",
    "civilian_mean_waiting_time_s": "Civilian mean waiting (s)",
    "civilian_teleports": "Civilian teleports",
    "civilian_unfinished": "Unfinished civilians",
}


def _regularized_beta(x: float, a: float, b: float) -> float:
    """Evaluate the regularized incomplete beta function."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    front = math.exp(
        math.lgamma(a + b)
        - math.lgamma(a)
        - math.lgamma(b)
        + a * math.log(x)
        + b * math.log1p(-x)
    )
    if x < (a + 1) / (a + b + 2):
        return front * _beta_fraction(a, b, x) / a
    return 1 - front * _beta_fraction(b, a, 1 - x) / b


def _beta_fraction(a: float, b: float, x: float) -> float:
    """Evaluate the continued fraction used by the incomplete beta function."""
    max_iterations = 200
    epsilon = 3e-14
    floor = 1e-300
    qab = a + b
    qap = a + 1
    qam = a - 1
    c = 1.0
    d = 1 - qab * x / qap
    if abs(d) < floor:
        d = floor
    d = 1 / d
    result = d
    for iteration in range(1, max_iterations + 1):
        twice = 2 * iteration
        numerator = (
            iteration * (b - iteration) * x
            / ((qam + twice) * (a + twice))
        )
        d = 1 + numerator * d
        if abs(d) < floor:
            d = floor
        c = 1 + numerator / c
        if abs(c) < floor:
            c = floor
        d = 1 / d
        result *= d * c
        numerator = (
            -(a + iteration) * (qab + iteration) * x
            / ((a + twice) * (qap + twice))
        )
        d = 1 + numerator * d
        if abs(d) < floor:
            d = floor
        c = 1 + numerator / c
        if abs(c) < floor:
            c = floor
        d = 1 / d
        delta = d * c
        result *= delta
        if abs(delta - 1) < epsilon:
            return result
    raise ArithmeticError("Incomplete beta continued fraction did not converge")


def _student_t_cdf(value: float, degrees_freedom: int) -> float:
    """Return a Student t cumulative probability."""
    if value == 0:
        return 0.5
    beta = _regularized_beta(
        degrees_freedom / (degrees_freedom + value * value),
        degrees_freedom / 2,
        0.5,
    )
    return 1 - beta / 2 if value > 0 else beta / 2


def _student_t_critical(degrees_freedom: int) -> float:
    """Compute the two-sided 95% Student t critical value."""
    if degrees_freedom < 1:
        raise ValueError("degrees_freedom must be positive")
    target = 0.975
    lower, upper = 0.0, 1.0
    while _student_t_cdf(upper, degrees_freedom) < target:
        upper *= 2
    for _ in range(100):
        midpoint = (lower + upper) / 2
        if _student_t_cdf(midpoint, degrees_freedom) < target:
            lower = midpoint
        else:
            upper = midpoint
    return (lower + upper) / 2


def _statistics(values: list[float]) -> dict[str, int | float | None]:
    """Compute mean, sample standard deviation, and a t-based 95% CI."""
    if not values:
        return {"n": 0, "mean": None, "std": None, "ci95_low": None, "ci95_high": None}
    mean = statistics.mean(values)
    if len(values) == 1:
        return {
            "n": 1,
            "mean": mean,
            "std": None,
            "ci95_low": None,
            "ci95_high": None,
        }
    deviation = statistics.stdev(values)
    margin = _student_t_critical(len(values) - 1) * deviation / math.sqrt(len(values))
    return {
        "n": len(values),
        "mean": mean,
        "std": deviation,
        "ci95_low": mean - margin,
        "ci95_high": mean + margin,
    }


def _read_inputs() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    config = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    if not RUNS_PATH.exists():
        raise FileNotFoundError(f"Run results CSV does not exist: {RUNS_PATH}")
    rows: list[dict[str, Any]] = []
    with RUNS_PATH.open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            if row.get("status") != "success":
                continue
            row["seed"] = int(row["seed"])
            row["route_id"] = int(row["route_id"])
            for field in METRICS:
                row[field] = (
                    float(row[field])
                    if row.get(field) not in (None, "")
                    else None
                )
            rows.append(row)
    return rows, config


def _summary_group(rows: list[dict[str, Any]]) -> dict[str, Any]:
    metrics = {}
    for metric in METRICS:
        values = [
            float(row[metric])
            for row in rows
            if row.get(metric) is not None
            and math.isfinite(float(row[metric]))
        ]
        metrics[metric] = _statistics(values)

    queue_values: dict[str, dict[str, list[float]]] = defaultdict(
        lambda: {"mean": [], "max": []}
    )
    for row in rows:
        queue_metrics = json.loads(row["queue_length_by_agent"] or "{}")
        for agent_id, values in queue_metrics.items():
            for field in ("mean", "max"):
                value = values.get(field)
                if value is not None:
                    queue_values[agent_id][field].append(float(value))
    queue_summary = {
        agent_id: {
            field: _statistics(values)
            for field, values in metrics_by_field.items()
        }
        for agent_id, metrics_by_field in sorted(queue_values.items())
    }
    return {
        "run_count": len(rows),
        "metrics": metrics,
        "queue_length_by_agent": queue_summary,
    }


def _paired_summary(
    rows: list[dict[str, Any]],
    baseline_by_key: dict[tuple[str, int, int], dict[str, Any]],
) -> dict[str, Any]:
    paired: dict[str, Any] = {}
    for metric in PAIRED_METRICS:
        differences = []
        percentages = []
        for row in rows:
            key = (row["scenario"], row["seed"], row["route_id"])
            baseline = baseline_by_key.get(key)
            current_value = row.get(metric)
            baseline_value = baseline.get(metric) if baseline else None
            if current_value is None or baseline_value is None:
                continue
            current = float(current_value)
            fixed = float(baseline_value)
            differences.append(current - fixed)
            if fixed != 0:
                percentages.append((current - fixed) / fixed * 100)
        paired[metric] = {
            "paired_difference": _statistics(differences),
            "percentage_change": _statistics(percentages),
        }
    return paired


def _format_stat(value: dict[str, Any]) -> str:
    mean = value["mean"]
    if mean is None:
        return "n/a"
    if value["std"] is None:
        return f"{mean:.2f} (SD n/a; CI n/a; n={value['n']})"
    return (
        f"{mean:.2f} (SD {value['std']:.2f}) "
        f"[{value['ci95_low']:.2f}, {value['ci95_high']:.2f}] "
        f"(n={value['n']})"
    )


def _format_pair(value: dict[str, Any]) -> str:
    difference = value["paired_difference"]
    percentage = value["percentage_change"]
    if difference["mean"] is None:
        return "n/a"
    return (
        f"Δ {_format_stat(difference)}; "
        f"% {_format_stat(percentage)}"
    )


def _report_markdown(
    groups: list[dict[str, Any]],
    paired_rows: list[dict[str, Any]],
    evaluation_seeds: list[int],
    runtime_estimate: dict[str, Any],
) -> str:
    metric_headers = [METRIC_LABELS[metric] for metric in METRICS]
    lines = [
        "# Evaluation results",
        "",
        f"Evaluation seeds: `{', '.join(map(str, evaluation_seeds))}`. "
        "Only successful runs from these seeds are summarized.",
        "Cells show mean (sample SD) [95% t-confidence interval] (n). "
        "Paired comparisons match the same scenario, seed, and route against "
        "`fixed`.",
        "",
        "## Run metrics",
        "",
        "| Scenario | Controller | Runs | " + " | ".join(metric_headers) + " |",
        "|" + "|".join("---" for _ in range(len(metric_headers) + 3)) + "|",
    ]
    for group in groups:
        metrics = group["metrics"]
        lines.append(
            f"| {group['scenario']} | {group['controller']} | "
            f"{group['run_count']} | "
            + " | ".join(
                _format_stat(metrics[metric]) for metric in METRICS
            )
            + " |"
        )
    lines.extend(
        [
            "",
            "## Incoming-approach queues",
            "",
            "Per-agent mean and maximum queue lengths are summarized across "
            "the sampled per-run values.",
            "",
            "| Scenario | Controller | Agent | Mean queue | Maximum queue |",
            "|---|---|---|---:|---:|",
        ]
    )
    for group in groups:
        for agent_id, queue_metrics in group["queue_length_by_agent"].items():
            lines.append(
                f"| {group['scenario']} | {group['controller']} | {agent_id} | "
                f"{_format_stat(queue_metrics['mean'])} | "
                f"{_format_stat(queue_metrics['max'])} |"
            )
    lines.extend(
        [
            "",
            "## Paired differences versus fixed",
            "",
            "Each cell reports paired mean difference and its 95% t interval, "
            "then mean paired percentage change and its 95% t interval. "
            "Percentage changes with a zero fixed baseline are omitted.",
            "",
            "| Scenario | Controller | Ambulance travel | Stops | "
            "Civilian mean time loss | Civilian p95 time loss |",
            "|---|---|---:|---:|---:|---:|",
        ]
    )
    for item in paired_rows:
        paired = item["paired_vs_fixed"]
        lines.append(
            f"| {item['scenario']} | {item['controller']} | "
            f"{_format_pair(paired['ambulance_travel_time_s'])} | "
            f"{_format_pair(paired['ambulance_stops'])} | "
            f"{_format_pair(paired['civilian_mean_time_loss_s'])} | "
            f"{_format_pair(paired['civilian_p95_time_loss_s'])} |"
        )
    lines.extend(
        [
            "",
            "## Runtime projection",
            "",
            f"Based on {runtime_estimate['observed_runs']} successful evaluation "
            f"run(s), the observed mean was "
            f"{runtime_estimate['mean_seconds_per_run']:.3f} s/run. "
            f"The target matrix is {runtime_estimate['projected_runs']} runs; "
            f"at {runtime_estimate['estimated_workers']} workers the ideal "
            f"wall-clock projection is "
            f"{runtime_estimate['projected_wall_seconds']:.1f} s "
            f"({runtime_estimate['projected_wall_hours']:.2f} h), "
            f"or {runtime_estimate['projected_worker_hours']:.2f} aggregate "
            "worker-hours. This extrapolates the measured smoke-run average "
            "across all scenarios, seeds, routes, and controller "
            "configurations and assumes no parallel slowdown.",
            "",
        ]
    )
    return "\n".join(lines)


def analyze() -> dict[str, Any]:
    """Create evaluation-only aggregate and paired reports."""
    rows, config = _read_inputs()
    evaluation_seeds = [int(seed) for seed in config["seeds"]["evaluation"]]
    scenarios = set(config["scenarios"])
    route_ids = {int(route_id) for route_id in config["routes"]}
    selected = [
        row
        for row in rows
        if row["seed"] in evaluation_seeds
        and row["scenario"] in scenarios
        and row["route_id"] in route_ids
    ]
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in selected:
        grouped[(row["scenario"], row["controller"])].append(row)

    baseline_by_scenario: dict[str, dict[tuple[str, int, int], dict[str, Any]]] = (
        defaultdict(dict)
    )
    for row in selected:
        if row["controller"] == "fixed":
            key = (row["scenario"], row["seed"], row["route_id"])
            baseline_by_scenario[row["scenario"]][key] = row

    group_summaries: list[dict[str, Any]] = []
    paired_summaries: list[dict[str, Any]] = []
    for (scenario, controller), group_rows in sorted(grouped.items()):
        group_summaries.append(
            {
                "scenario": scenario,
                "controller": controller,
                **_summary_group(group_rows),
            }
        )
        paired_summaries.append(
            {
                "scenario": scenario,
                "controller": controller,
                "paired_vs_fixed": _paired_summary(
                    group_rows, baseline_by_scenario[scenario]
                ),
            }
        )

    runtime_values = [
        float(row["runtime_seconds"])
        for row in selected
        if row.get("runtime_seconds") not in (None, "")
    ]
    mean_runtime = statistics.mean(runtime_values) if runtime_values else 0.0
    estimated_workers = max(1, (os.cpu_count() or 1) - 2)
    projected_runs = (
        len(scenarios)
        * len(evaluation_seeds)
        * len(route_ids)
        * int(config.get("runtime_estimate_configs", 1))
    )
    runtime_estimate = {
        "observed_runs": len(runtime_values),
        "mean_seconds_per_run": mean_runtime,
        "projected_runs": projected_runs,
        "estimated_workers": estimated_workers,
        "projected_worker_seconds": mean_runtime * projected_runs,
        "projected_worker_hours": mean_runtime * projected_runs / 3600,
        "projected_wall_seconds": (
            mean_runtime * projected_runs / estimated_workers
        ),
        "projected_wall_hours": (
            mean_runtime * projected_runs / estimated_workers / 3600
        ),
    }
    summary = {
        "evaluation_seeds": sorted(evaluation_seeds),
        "included_successful_runs": len(selected),
        "groups": group_summaries,
        "paired_comparisons": paired_summaries,
        "runtime_estimate": runtime_estimate,
    }

    SUMMARY_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    SUMMARY_JSON_PATH.write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    SUMMARY_MD_PATH.write_text(
        _report_markdown(
            group_summaries,
            paired_summaries,
            sorted(evaluation_seeds),
            runtime_estimate,
        ),
        encoding="utf-8",
    )
    return summary


def main() -> None:
    try:
        analyze()
    except Exception as error:
        print(f"Analysis failed: {type(error).__name__}: {error}", file=sys.stderr)
        raise
    print(f"Wrote {SUMMARY_JSON_PATH.relative_to(ROOT)}")
    print(f"Wrote {SUMMARY_MD_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
