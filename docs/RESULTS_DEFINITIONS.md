# Results definitions and run-count explanation

## Definitions

**Evaluation seeds**
Seeds 6–15. Seeds 1–5 were used for hyperparameter tuning only and are excluded
from all reported results.

**Paired change vs fixed (same scenario, route and seed)**
Percentage change in ambulance travel time (or civilian mean time loss) between
the test controller and the fixed-time baseline, computed on matched pairs
sharing the same scenario, route, and seed. Negative values mean the test
controller is faster (better for ambulance travel time) or causes less delay
(better for civilian time loss).

**Pooled (all routes)**
All routes combined. Pooled values are weighted means of per-route point estimates,
weighted by the number of paired seeds in each route. Confidence intervals are **not
available** for pooled rows: routes use different fixed baselines, so the per-route
CI bounds cannot be averaged to form a valid pooled interval. The `time_lo`,
`time_hi`, `civ_lo` and `civ_hi` fields are `null` for pooled rows and a `ci_note`
field explains the reason.

**Delay to other traffic = mean time lost by non-ambulance vehicles**
SUMO tripinfo `timeLoss` averaged over all completed civilian trips in the run.
Only completed trips contribute; unfinished and teleported vehicles are excluded.

---

## Run-count explanation

### Expected runs

The evaluation matrix covers three scenarios (offpeak, peak, congested),
seeds 6–15 (10 seeds), three routes (1, 2, 3), and multiple controllers.
Not all controllers were run on all routes; ablation variants were run only
on route 1 during peak, as that is the primary comparison scenario.

| Group | Expected | Actual | Difference |
|-------|----------|--------|-----------|
| offpeak / route 1 / fixed | 10 | 10 | 0 |
| offpeak / route 1 / adaptive | 10 | 10 | 0 |
| offpeak / route 1 / full | 10 | 10 | 0 |
| peak / route 1 / fixed | 10 | 10 | 0 |
| peak / route 1 / adaptive | 10 | **9** | **–1** |
| peak / route 1 / full | 10 | 10 | 0 |
| peak / route 1 / full\_no\_recovery | 10 | 10 | 0 |
| peak / route 1 / full\_loss30 | 10 | 10 | 0 |
| peak / route 1 / full\_loss100 | 10 | 10 | 0 |
| peak / route 1 / full\_no\_advance | 10 | 10 | 0 |
| peak / route 1 / full\_no\_coordination | 10 | 10 | 0 |
| peak / route 2 / fixed | 10 | 10 | 0 |
| peak / route 2 / full | 10 | 10 | 0 |
| peak / route 3 / fixed | 10 | 10 | 0 |
| peak / route 3 / full | 10 | 10 | 0 |
| congested / route 1 / fixed | 10 | 10 | 0 |
| congested / route 1 / adaptive | 10 | 10 | 0 |
| congested / route 1 / full | 10 | 10 | 0 |
| **Total** | **180** | **179** | **–1** |

### Missing run

**Scenario:** peak
**Controller:** adaptive
**Route:** 1
**Seed:** 15
**run\_id that is absent:** `peak_seed15_adaptive_ambulance_route1`

This run does not appear in `results/runs.csv` with `status = success` for
seeds 6–15. It was not re-run because the instructions prohibit running new
simulations. All reported statistics for `peak / adaptive` use n = 9 (seeds 6–14);
the confidence interval is correspondingly wider.

### Effect on reported statistics

- All rows in the results table with `controller = adaptive` and `scenario = peak`
  use n = 9 instead of n = 10. This is stated explicitly as `n=9` in every
  display that shows this row.
- All other comparisons use n = 10 and are unaffected.
- The total run count in `web_results.json` is 179.

---

## Ablation conditions with identical results

Three ablation conditions produced numerically identical results in this evaluation:

| Controller | What it disables |
|---|---|
| `full_no_advance` | Advance-warning logic in the controller |
| `full_no_coordination` | Inter-agent coordination messages |
| `full_loss100` | All messages (enabled but 100% drop rate) |

All three reduce the system to local detection within 150 m because advance
warning travels exclusively through agent messages. The identical numerical
outcome is a consequence of this design, not evidence that the configurations
are equivalent. Each tests a different failure mode:

- `full_no_advance` tests whether the advance-warning algorithm itself contributes.
- `full_no_coordination` tests whether inter-agent coordination (beyond local
  detection) contributes.
- `full_loss100` tests robustness to total message-channel failure.

The results table displays them as a single grouped row to reduce clutter, but
all three are preserved as distinct rows in the underlying `web_results.json`
data.
