# Evaluation results

Evaluation seeds: `6, 7, 8, 9, 10, 11, 12, 13, 14, 15`. Only successful runs from these seeds are summarized.
Cells show mean (sample SD) [95% t-confidence interval] (n). Paired comparisons match the same scenario, seed, and route against `fixed`.

## Run metrics

| Scenario | Controller | Runs | Ambulance travel (s) | Ambulance stops | Ambulance waiting (s) | Ambulance red entries | Civilian mean time loss (s) | Civilian p95 time loss (s) | Civilian mean waiting (s) | Civilian teleports | Unfinished civilians |
|---|---|---|---|---|---|---|---|---|---|---|---|
| offpeak | fixed | 2 | 690.50 (SD 7.78) [620.62, 760.38] (n=2) | 3.00 (SD 0.00) [3.00, 3.00] (n=2) | 169.50 (SD 7.78) [99.62, 239.38] (n=2) | 0.00 (SD 0.00) [0.00, 0.00] (n=2) | 109.37 (SD 15.34) [-28.45, 247.18] (n=2) | 284.51 (SD 80.90) [-442.33, 1011.36] (n=2) | 53.20 (SD 14.96) [-81.18, 187.57] (n=2) | 0.00 (SD 0.00) [0.00, 0.00] (n=2) | 0.00 (SD 0.00) [0.00, 0.00] (n=2) |

## Incoming-approach queues

Per-agent mean and maximum queue lengths are summarized across the sampled per-run values.

| Scenario | Controller | Agent | Mean queue | Maximum queue |
|---|---|---|---:|---:|
| offpeak | fixed | A01 | 0.02 (SD 0.01) [-0.07, 0.12] (n=2) | 1.50 (SD 0.71) [-4.85, 7.85] (n=2) |
| offpeak | fixed | A02 | 0.00 (SD 0.00) [-0.02, 0.02] (n=2) | 0.50 (SD 0.71) [-5.85, 6.85] (n=2) |
| offpeak | fixed | A03 | 0.00 (SD 0.00) [-0.02, 0.02] (n=2) | 0.50 (SD 0.71) [-5.85, 6.85] (n=2) |
| offpeak | fixed | A04 | 0.54 (SD 0.02) [0.35, 0.73] (n=2) | 5.50 (SD 0.71) [-0.85, 11.85] (n=2) |
| offpeak | fixed | A05 | 1.27 (SD 0.28) [-1.29, 3.83] (n=2) | 10.50 (SD 2.12) [-8.56, 29.56] (n=2) |
| offpeak | fixed | A06 | 1.80 (SD 0.46) [-2.31, 5.91] (n=2) | 7.00 (SD 2.83) [-18.41, 32.41] (n=2) |
| offpeak | fixed | A07 | 3.28 (SD 0.46) [-0.89, 7.44] (n=2) | 15.00 (SD 2.83) [-10.41, 40.41] (n=2) |
| offpeak | fixed | A08 | 0.10 (SD 0.02) [-0.10, 0.30] (n=2) | 2.50 (SD 0.71) [-3.85, 8.85] (n=2) |

## Paired differences versus fixed

Each cell reports paired mean difference and its 95% t interval, then mean paired percentage change and its 95% t interval. Percentage changes with a zero fixed baseline are omitted.

| Scenario | Controller | Ambulance travel | Stops | Civilian mean time loss | Civilian p95 time loss |
|---|---|---:|---:|---:|---:|
| offpeak | fixed | Δ 0.00 (SD 0.00) [0.00, 0.00] (n=2); % 0.00 (SD 0.00) [0.00, 0.00] (n=2) | Δ 0.00 (SD 0.00) [0.00, 0.00] (n=2); % 0.00 (SD 0.00) [0.00, 0.00] (n=2) | Δ 0.00 (SD 0.00) [0.00, 0.00] (n=2); % 0.00 (SD 0.00) [0.00, 0.00] (n=2) | Δ 0.00 (SD 0.00) [0.00, 0.00] (n=2); % 0.00 (SD 0.00) [0.00, 0.00] (n=2) |

## Runtime projection

Based on 2 successful evaluation run(s), the observed mean was 71.055 s/run. The target matrix is 360 runs; at 10 workers the ideal wall-clock projection is 2558.0 s (0.71 h), or 7.11 aggregate worker-hours. This extrapolates the measured smoke-run average across all scenarios, seeds, routes, and controller configurations and assumes no parallel slowdown.
