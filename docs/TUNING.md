# Adaptive Tuning Record

This record covers route 1 tuning seeds 1-5 for the offpeak, peak, and
congested scenarios. It uses only retained results in `results/runs.csv`,
`results/runs.jsonl`, `results/run_matrix.log`, simulation event logs, and
Git history. No new simulations were run.

## Recoverable tuning configuration

The adaptive runs retained in the result files and event logs use the
following settings:

| Setting | Recorded value |
|---|---|
| Minimum green time | 10 s |
| Maximum green time | 45 s |
| Decision interval | 5 s |
| Pressure normalisation | `incoming_lane_capacity` |

The normalisation formula in the retained implementation subtracts outgoing
lane halting pressure from incoming lane halting pressure, with each movement
normalised using incoming-lane capacity:
`(incoming_queue - outgoing_queue) / incoming_capacity`.

## Paired tuning results

Civilian mean time loss is the `civilian_mean_time_loss_s` field in
`results/runs.csv`. Paired means match fixed and adaptive runs for the same
scenario and seed.

| Scenario | Fixed mean over seeds 1-5 (s) | Adaptive mean over seeds 1-5 (s) | Adaptive minus fixed paired mean (s) |
|---|---:|---:|---:|
| Offpeak | 157.399449 | 180.084511 | 22.685063 |
| Peak | 280.413446 | 291.305169 | 10.891723 |
| Congested | 432.949227 | 434.999187 | 2.049960 |

Seed-level retained values:

| Scenario | Seed | Fixed civilian mean time loss (s) | Adaptive civilian mean time loss (s) | Paired difference, adaptive - fixed (s) |
|---|---:|---:|---:|---:|
| Offpeak | 1 | 144.136451 | 171.622793 | 27.486343 |
| Offpeak | 2 | 149.506703 | 176.080418 | 26.573716 |
| Offpeak | 3 | 123.533456 | 127.505074 | 3.971618 |
| Offpeak | 4 | 130.495040 | 140.709376 | 10.214336 |
| Offpeak | 5 | 239.325593 | 284.504896 | 45.179303 |
| Peak | 1 | 218.754280 | 245.809235 | 27.054955 |
| Peak | 2 | 214.403434 | 235.653867 | 21.250432 |
| Peak | 3 | 279.786471 | 276.404946 | -3.381525 |
| Peak | 4 | 221.488412 | 231.598781 | 10.110370 |
| Peak | 5 | 467.634635 | 467.059016 | -0.575619 |
| Congested | 1 | 388.526022 | 421.381609 | 32.855587 |
| Congested | 2 | 286.908114 | 279.864307 | -7.043807 |
| Congested | 3 | 367.493556 | 365.644255 | -1.849301 |
| Congested | 4 | 504.345058 | 522.403281 | 18.058223 |
| Congested | 5 | 617.473384 | 585.702482 | -31.770902 |

## Final adaptive settings

- Minimum green time: 10 s
- Maximum green time: 45 s
- Decision interval: 5 s
- Pressure normalisation: `incoming_lane_capacity`

## Conclusion

**Adaptive did not beat fixed.**

Across seeds 1–5 and route 1, the retained adaptive results had higher mean
civilian time loss than fixed in offpeak and peak, and were higher by
2.049960 s in the paired congested mean. Adaptive did not beat fixed on any
of the three scenario means.

## Evaluation-seed results (seeds 6–15)

The adaptive controller was also evaluated on the held-out seeds 6–15.
Results are from `results/web_results.json` (do not restate without re-running
the build script).

| Scenario | n | Fixed mean amb. time (s) | Adaptive mean amb. time (s) | Change (mean, 95% CI) | Civilian delay change |
|---|---:|---:|---:|---|---|
| Offpeak | 10 | 671.8 | 644.1 | −4.1% [−8.7%, +0.6%] | +15.0% |
| Peak | 9 | 723.7 | 684.2 | −4.3% [−14.2%, +5.5%] | +6.8% |
| Congested | 10 | 817.6 | 766.1 | −4.2% [−14.4%, +6.0%] | +1.2% |

All confidence intervals include zero. The adaptive controller did not beat
the fixed-time baseline on any scenario at the 95% significance level, and
civilian delay increased in offpeak (+15.0%) and peak (+6.8%). The emergency
green corridor (full system) is built on the fixed-time plans as the baseline
signal program.

Peak n=9 because seed 15 is missing from the adaptive/peak/route1 group
(see docs/RESULTS_DEFINITIONS.md).

## Recoverability limits

- Intermediate parameter variants tried during tuning: **not recorded**.
- Per-batch adaptive settings associated with repeated entries in
  `results/run_matrix.log`: **not recorded**. The only recoverable settings
  are the final 10 s / 45 s / 5 s / `incoming_lane_capacity` configuration
  retained in `backend/experiments/config.yaml` and the seed route 1 event
  logs.
- Historical metric rows superseded before the current `runs.csv`/`runs.jsonl`
  write: **not recorded**. The tables above use the retained latest successful
  run for each scenario, seed, route 1, and controller identity.
