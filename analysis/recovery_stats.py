"""Compute recovery-duration statistics from full-controller replay files.

Reads  results/replays/whitefield_*_full_*.json
       (the only locally-available full-controller run data with mode events;
        eval-seed events.jsonl files are gitignored and not present)
Writes results/recovery_stats.json
Prints a summary to stdout.

Event field names (confirmed by inspection):
  t          – simulation time in seconds
  agent      – agent ID string (e.g. "A04")
  from_mode  – mode before this transition
  to_mode    – mode after this transition
  reason     – trigger reason string

Recovery duration = time from EMERGENCY→RECOVERY transition to the
following RECOVERY→NORMAL transition for the same agent, within the
same run. If no NORMAL follows (replay ended mid-recovery), the
recovery is excluded from duration statistics but counted.

Run from the repository root:  python3 analysis/recovery_stats.py
"""
from __future__ import annotations

import json
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).resolve().parents[1]
REPLAY_DIR = ROOT / "results" / "replays"
OUT = ROOT / "results" / "recovery_stats.json"


def pair_recovery_events(
    events: list[dict],
    replay_id: str = "",
) -> tuple[list[dict], dict[str, int]]:
    """Pair starts and completions by replay and agent in chronological order."""
    recovery_starts: dict[tuple[str, str], list[float]] = {}
    completed: list[dict] = []
    for e in sorted(events, key=lambda x: x["t"]):
        agent = e.get("agent", "")
        to_mode = e.get("to_mode", "")
        from_mode = e.get("from_mode", "")
        t = float(e["t"])
        key = (replay_id, agent)
        if to_mode == "RECOVERY" and from_mode == "EMERGENCY":
            recovery_starts.setdefault(key, []).append(t)
        elif to_mode == "NORMAL" and from_mode == "RECOVERY":
            starts = recovery_starts.get(key)
            if starts:
                start = starts.pop(0)
                completed.append({"agent": agent, "duration_s": t - start})

    incomplete: dict[str, int] = {}
    for (_, agent), starts in recovery_starts.items():
        if starts:
            incomplete[agent] = incomplete.get(agent, 0) + len(starts)
    return completed, incomplete


def compute_hold_durations(events: list[dict]) -> list[dict]:
    """Return one record per completed emergency hold, with agent and duration_s."""
    hold_start: dict[str, float] = {}
    results = []
    for e in sorted(events, key=lambda x: x["t"]):
        agent = e.get("agent", "")
        to_mode = e.get("to_mode", "")
        from_mode = e.get("from_mode", "")
        t = float(e["t"])
        if to_mode == "EMERGENCY" and from_mode == "NORMAL":
            hold_start[agent] = t
        elif to_mode == "RECOVERY" and from_mode == "EMERGENCY":
            if agent in hold_start:
                dur = t - hold_start.pop(agent)
                results.append({"agent": agent, "duration_s": dur})
    return results


def summarise(durations: list[float]) -> dict:
    if not durations:
        return {
            "count": 0,
            "mean_s": None,
            "median_s": None,
            "share_zero": None,
            "zero_duration_same_timestep_event_log_count": 0,
        }
    n = len(durations)
    n_zero = sum(1 for d in durations if d == 0.0)
    return {
        "count": n,
        "mean_s": round(mean(durations), 1),
        "median_s": round(median(durations), 1),
        "share_zero": round(n_zero / n, 3),
        "zero_duration_same_timestep_event_log_count": n_zero,
    }


def main() -> None:
    replay_files = sorted(REPLAY_DIR.glob("*full*.json"))
    if not replay_files:
        print("No full-controller replay files found in results/replays/")
        return

    all_recovery: list[float] = []
    all_hold: list[float] = []
    per_agent_rec: dict[str, list[float]] = {}
    per_agent_hold: dict[str, list[float]] = {}
    per_agent_incomplete: dict[str, int] = {}
    incomplete_recovery_count = 0

    runs_processed = 0
    for path in replay_files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as e:
            print(f"  skipping {path.name}: {e}")
            continue

        events = data.get("events", [])
        # Only events with mode transitions
        mode_events = [e for e in events if "to_mode" in e]
        if not mode_events:
            continue

        recoveries, incomplete = pair_recovery_events(
            mode_events,
            replay_id=path.name,
        )
        holds = compute_hold_durations(mode_events)
        incomplete_recovery_count += sum(incomplete.values())

        for rec in recoveries:
            all_recovery.append(rec["duration_s"])
            per_agent_rec.setdefault(rec["agent"], []).append(rec["duration_s"])

        for agent, count in incomplete.items():
            per_agent_incomplete[agent] = per_agent_incomplete.get(agent, 0) + count

        for h in holds:
            all_hold.append(h["duration_s"])
            per_agent_hold.setdefault(h["agent"], []).append(h["duration_s"])

        runs_processed += 1

    # Build output
    all_agents = sorted(set(
        list(per_agent_rec.keys())
        + list(per_agent_hold.keys())
        + list(per_agent_incomplete.keys())
    ))
    per_agent_out: dict[str, dict] = {}
    for agent in all_agents:
        rec_durs = per_agent_rec.get(agent, [])
        hold_durs = per_agent_hold.get(agent, [])
        per_agent_out[agent] = {
            "recovery": summarise(rec_durs),
            "hold": summarise(hold_durs),
            "incomplete_recovery_count": per_agent_incomplete.get(agent, 0),
        }

    n_zero = sum(1 for d in all_recovery if d == 0.0)
    total_rec = len(all_recovery)
    pct_zero = 100.0 * n_zero / total_rec if total_rec else 0.0

    output = {
        "data_source": "results/replays/*full*.json",
        "note": (
            "These statistics are drawn from 5 seed-7 replay files only "
            "(the full-controller replays that are stored locally). "
            "Evaluation-seed events.jsonl files are gitignored and not present. "
            "This descriptive sample cannot establish recovery effectiveness "
            "or civilian-delay impact across the full evaluation."
        ),
        "runs_processed": runs_processed,
        "overall": {
            "recovery": summarise(all_recovery),
            "hold": summarise(all_hold),
            "incomplete_recovery_count": incomplete_recovery_count,
        },
        "per_agent": per_agent_out,
        "interpretation": (
            f"In these 5 seed-7 replays, {pct_zero:.0f}% of completed recovery "
            f"transitions ({n_zero} of {total_rec}) had RECOVERY→NORMAL in the "
            "same simulation timestep as the preceding EMERGENCY→RECOVERY event "
            "in the event log. This is a same-timestep event-log observation, "
            "not proof of instant physical traffic recovery. "
            f"Unmatched EMERGENCY→RECOVERY starts: {incomplete_recovery_count}. "
            "The 5 seed-7 replay files are only a descriptive sample and cannot "
            "establish recovery effectiveness or civilian-delay impact."
        ),
    }

    OUT.write_text(json.dumps(output, indent=2), encoding="utf-8")

    # Print summary
    n_zero = sum(1 for d in all_recovery if d == 0.0)
    total_rec = len(all_recovery)
    pct_zero = 100.0 * n_zero / total_rec if total_rec else 0.0

    print(f"Recovery stats computed from {runs_processed} full-controller replay files")
    print(f"Total recovery events: {total_rec}")
    if total_rec:
        print(f"  Mean duration : {mean(all_recovery):.1f} s")
        print(f"  Median duration: {median(all_recovery):.1f} s")
        print(
            "  Same-timestep event-log transitions (duration = 0 s, "
            f"not proof of instant physical recovery): "
            f"{n_zero}/{total_rec} ({pct_zero:.0f}%)"
        )
    print(f"  Incomplete recoveries: {incomplete_recovery_count}")
    print()
    print("Per-agent recovery summary:")
    for agent, rec_durs in sorted(per_agent_rec.items()):
        n_z = sum(1 for d in rec_durs if d == 0.0)
        print(f"  {agent}: {len(rec_durs)} events, mean={mean(rec_durs):.1f} s, "
              f"zero={n_z}/{len(rec_durs)}")
    print()
    print(f"Written to: {OUT}")
    print()
    print("Note: these statistics are from 5 seed-7 replay files only.")
    print("They are a descriptive sample, not evidence of recovery effectiveness")
    print("or civilian-delay impact across the full evaluation.")


if __name__ == "__main__":
    main()
