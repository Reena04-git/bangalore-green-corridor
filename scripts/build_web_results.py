"""Build the website data from the simulation outputs.

Reads  results/runs.csv and results/replays/*.json
Writes results/web_results.json            (served by the API)
       frontend/data/web_results.json      (static fallback for the website)
       frontend/data/replays/*.json        (static fallback copies of replays)
       frontend/data/replays/list.json     (listing for the static fallback)

Run from the repository root:  python3 scripts/build_web_results.py
Evaluation seeds only (6-15); tuning seeds 1-5 are never reported.
"""
from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "results" / "runs.csv"
REPLAYS = ROOT / "results" / "replays"
OUT_RESULTS = ROOT / "results" / "web_results.json"
FRONT = ROOT / "frontend" / "data"
EVAL_SEEDS = range(6, 16)

try:
    from scipy import stats

    def t_crit(df: int) -> float:
        return float(stats.t.ppf(0.975, df))
except Exception:  # scipy missing: small table, falls back to 2.0 for large df
    _T = {2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262}

    def t_crit(df: int) -> float:
        return _T.get(df, 2.0)


def ci(values: pd.Series) -> tuple[float, float, float]:
    n = len(values)
    mean = float(values.mean())
    if n < 3:
        return mean, mean, mean
    half = t_crit(n - 1) * float(values.std(ddof=1)) / np.sqrt(n)
    return mean, mean - half, mean + half


def paired_rows(d: pd.DataFrame) -> list[dict]:
    rows = []
    for (scenario, route), group in d.groupby(["scenario", "route_id"]):
        fixed = group[group.controller == "fixed"].set_index("seed")
        for controller in sorted(set(group.controller) - {"fixed"}):
            other = group[group.controller == controller].set_index("seed")
            seeds = sorted(set(fixed.index) & set(other.index))
            if len(seeds) < 3:
                continue
            f, c = fixed.loc[seeds], other.loc[seeds]

            def pct(col: str) -> pd.Series:
                base = f[col].replace(0, np.nan)
                return (100 * (c[col] - f[col]) / base).dropna()

            t_mean, t_lo, t_hi = ci(pct("ambulance_travel_time_s"))
            v_mean, v_lo, v_hi = ci(pct("civilian_mean_time_loss_s"))
            rows.append({
                "scenario": scenario,
                "route": int(route),
                "controller": controller,
                "n": len(seeds),
                "amb_time_fixed_s": round(float(f.ambulance_travel_time_s.mean()), 1),
                "amb_time_ctl_s": round(float(c.ambulance_travel_time_s.mean()), 1),
                "amb_time_fixed_median_s": round(float(f.ambulance_travel_time_s.median()), 1),
                "amb_time_ctl_median_s": round(float(c.ambulance_travel_time_s.median()), 1),
                "time_pct": round(t_mean, 1), "time_lo": round(t_lo, 1), "time_hi": round(t_hi, 1),
                "time_pct_median": round(float(pct("ambulance_travel_time_s").median()), 1),
                "stops_fixed": round(float(f.ambulance_stops.mean()), 2),
                "stops_ctl": round(float(c.ambulance_stops.mean()), 2),
                "civ_fixed_s": round(float(f.civilian_mean_time_loss_s.mean()), 1),
                "civ_ctl_s": round(float(c.civilian_mean_time_loss_s.mean()), 1),
                "civ_pct": round(v_mean, 1), "civ_lo": round(v_lo, 1), "civ_hi": round(v_hi, 1),
                "red_entries": int(c.ambulance_red_entries.sum()),
            })

    # Add pooled rows (route "all") per scenario and controller where more than
    # one route exists in the data.
    #
    # Confidence intervals are NOT available for pooled rows: they cannot be
    # computed by averaging route-level CI bounds, because routes use different
    # fixed baselines and the paired differences cannot be re-pooled without the
    # underlying per-seed observations.  time_lo, time_hi, civ_lo and civ_hi are
    # set to null; the ci_note field explains this explicitly.
    rows_df = pd.DataFrame(rows) if rows else pd.DataFrame()
    if not rows_df.empty:
        for (scenario, controller), grp in rows_df.groupby(["scenario", "controller"]):
            if grp["route"].nunique() <= 1:
                continue
            # Weight pooled point estimates by n (number of paired seeds per route)
            total_n = int(grp["n"].sum())

            def wmean(col: str) -> float | None:
                vals = grp[col]
                if vals.isna().all():
                    return None
                return float((vals * grp["n"]).sum() / total_n)

            rows.append({
                "scenario": scenario,
                "route": "all",
                "controller": controller,
                "n": total_n,
                "amb_time_fixed_s": round(wmean("amb_time_fixed_s") or 0, 1),
                "amb_time_ctl_s": round(wmean("amb_time_ctl_s") or 0, 1),
                "amb_time_fixed_median_s": round(wmean("amb_time_fixed_median_s") or 0, 1),
                "amb_time_ctl_median_s": round(wmean("amb_time_ctl_median_s") or 0, 1),
                "time_pct": round(wmean("time_pct") or 0, 1),
                # CI cannot be computed for pooled rows without the underlying
                # per-seed observations; set to null and document the reason.
                "time_lo": None,
                "time_hi": None,
                "ci_note": (
                    "Confidence interval not available for pooled rows. "
                    "Routes use different fixed baselines; pooling the per-route "
                    "CI bounds would not produce a valid interval."
                ),
                "time_pct_median": round(wmean("time_pct_median") or 0, 1),
                "stops_fixed": round(wmean("stops_fixed") or 0, 2),
                "stops_ctl": round(wmean("stops_ctl") or 0, 2),
                "civ_fixed_s": round(wmean("civ_fixed_s") or 0, 1),
                "civ_ctl_s": round(wmean("civ_ctl_s") or 0, 1),
                "civ_pct": round(wmean("civ_pct") or 0, 1),
                "civ_lo": None,
                "civ_hi": None,
                "red_entries": int(grp["red_entries"].sum()),
            })

    return rows


def junction_queues(d: pd.DataFrame) -> dict:
    """Mean and maximum queue per junction agent, averaged over evaluation seeds (route 1)."""
    if "queue_length_by_agent" not in d.columns:
        return {}
    out: dict = {}
    for (scenario, controller), group in d[d.route_id == 1].groupby(["scenario", "controller"]):
        acc: dict = {}
        for raw in group.queue_length_by_agent.dropna():
            try:
                queues = json.loads(raw)
            except ValueError:
                continue
            for agent, metric in queues.items():
                slot = acc.setdefault(agent, {"mean": [], "max": []})
                if metric.get("mean") is not None:
                    slot["mean"].append(float(metric["mean"]))
                if metric.get("max") is not None:
                    slot["max"].append(float(metric["max"]))
        out.setdefault(scenario, {})[controller] = {
            agent: {
                "mean_queue": round(float(np.mean(v["mean"])), 2) if v["mean"] else None,
                "max_queue": round(float(np.mean(v["max"])), 1) if v["max"] else None,
            }
            for agent, v in sorted(acc.items())
        }
    return out


def build_counts(d: pd.DataFrame) -> dict:
    """Count successful evaluation runs (seeds 6-15, de-duplicated by run_id).

    Returns a counts object with:
      - total: total number of runs included
      - by_controller: {controller: count}
      - by_scenario: {scenario: count}
      - by_route: {str(route_id): count}
      - detail: list of {scenario, route, controller, n, seeds}

    Also records runs_expected (10 per group), so the difference from actual
    is captured here and explained in docs/RESULTS_DEFINITIONS.md.
    """
    out: dict = {
        "total": int(len(d)),
        "by_controller": {},
        "by_scenario": {},
        "by_route": {},
        "detail": [],
        "missing": [],
    }

    for ctrl, g in d.groupby("controller"):
        out["by_controller"][ctrl] = int(len(g))
    for sc, g in d.groupby("scenario"):
        out["by_scenario"][sc] = int(len(g))
    for rt, g in d.groupby("route_id"):
        out["by_route"][str(int(rt))] = int(len(g))

    for (sc, rt, ctrl), g in d.groupby(["scenario", "route_id", "controller"]):
        seeds_present = sorted(int(s) for s in g["seed"].tolist())
        missing = [s for s in EVAL_SEEDS if s not in seeds_present]
        out["detail"].append({
            "scenario": sc,
            "route": int(rt),
            "controller": ctrl,
            "n": len(seeds_present),
            "seeds": seeds_present,
        })
        for s in missing:
            out["missing"].append({
                "scenario": sc,
                "route": int(rt),
                "controller": ctrl,
                "seed": s,
            })

    return out


def build_definitions() -> dict:
    """Return plain-text definitions for terms used in the results."""
    return {
        "evaluation_seeds": (
            "Seeds 6–15. Seeds 1–5 were used for tuning only and are excluded from "
            "all reported results."
        ),
        "paired_change_vs_fixed": (
            "Percentage change in ambulance travel time (or civilian mean time loss) "
            "between the test controller and the fixed-time baseline, computed on "
            "matched pairs sharing the same scenario, route, and seed. "
            "Negative values mean the test controller is faster (better)."
        ),
        "pooled": (
            "All routes combined. Pooled values are weighted means of per-route "
            "point estimates, weighted by the number of paired seeds in each route. "
            "Confidence intervals are not available for pooled rows: routes use "
            "different fixed baselines, so the per-route CI bounds cannot be "
            "averaged to form a valid pooled interval."
        ),
        "delay_to_other_traffic": (
            "Mean time lost by non-ambulance vehicles, computed as SUMO tripinfo "
            "'timeLoss' averaged over all completed civilian trips in the run. "
            "Only completed trips contribute; unfinished and teleported vehicles "
            "are excluded."
        ),
    }


def scenario_run_counts(d: pd.DataFrame) -> dict:
    """Count evaluation runs per scenario and per (scenario, controller)."""
    out: dict = {}
    for scenario, group in d.groupby("scenario"):
        by_ctrl: dict = {}
        for ctrl, cg in group.groupby("controller"):
            by_ctrl[ctrl] = int(len(cg))
        out[scenario] = {"total": int(len(group)), "by_controller": by_ctrl}
    return out


def replay_listing() -> list[dict]:
    items = []
    for path in sorted(REPLAYS.glob("*.json")):
        if path.name == "index.json":
            continue
        try:
            header = json.loads(path.read_text(encoding="utf-8")).get("header", {})
        except ValueError:
            continue
        if not header.get("scenario") or not header.get("controller"):
            continue
        items.append({
            "id": path.stem, "area": header.get("area"), "scenario": header["scenario"],
            "controller": header["controller"], "seed": header.get("seed"),
            "route_id": header.get("route_id"), "size_kb": round(path.stat().st_size / 1024),
        })
    return items


def main() -> None:
    d = pd.read_csv(RUNS)
    d = d[(d.status == "success") & d.seed.isin(EVAL_SEEDS)]
    if "run_id" in d.columns:
        d = d.drop_duplicates("run_id", keep="last")
    for col in ("ambulance_travel_time_s", "ambulance_stops", "civilian_mean_time_loss_s", "ambulance_red_entries"):
        d[col] = pd.to_numeric(d[col], errors="coerce")
    d = d.dropna(subset=["ambulance_travel_time_s", "civilian_mean_time_loss_s"])

    counts = build_counts(d)
    definitions = build_definitions()

    payload = {
        "generated": date.today().isoformat(),
        "evaluation_seeds": "6-15",
        "runs_used": int(len(d)),
        "red_entries_total": int(d.ambulance_red_entries.fillna(0).sum()),
        "counts": counts,
        "definitions": definitions,
        "rows": paired_rows(d),
        "junction_queues": junction_queues(d),
        "scenario_run_counts": scenario_run_counts(d),
    }
    OUT_RESULTS.write_text(json.dumps(payload, indent=1), encoding="utf-8")

    FRONT.mkdir(parents=True, exist_ok=True)
    (FRONT / "replays").mkdir(exist_ok=True)
    shutil.copy2(OUT_RESULTS, FRONT / "web_results.json")
    listing = replay_listing()
    for item in listing:
        shutil.copy2(REPLAYS / f"{item['id']}.json", FRONT / "replays" / f"{item['id']}.json")
    (FRONT / "replays" / "list.json").write_text(json.dumps(listing), encoding="utf-8")

    # Print summary
    print(f"web_results.json: {len([r for r in payload['rows'] if r['route'] != 'all'])} per-route comparison rows "
          f"+ {len([r for r in payload['rows'] if r['route'] == 'all'])} pooled rows "
          f"from {len(d)} runs")
    print(f"replays copied: {len(listing)}")
    print(f"red entries in all evaluation runs: {payload['red_entries_total']}")
    print()
    print("Run counts by scenario / route / controller:")
    for entry in counts["detail"]:
        print(f"  {entry['scenario']:12s}  route {entry['route']}  {entry['controller']:30s}  n={entry['n']}")
    if counts["missing"]:
        print()
        print("Missing runs (expected but not in data):")
        for m in counts["missing"]:
            print(f"  MISSING  {m['scenario']}/route{m['route']}/{m['controller']}/seed{m['seed']}")
    else:
        print("No missing runs.")


if __name__ == "__main__":
    main()
