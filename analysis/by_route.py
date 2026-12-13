import numpy as np
import pandas as pd

try:
    from scipy import stats
    def tcrit(df): return float(stats.t.ppf(0.975, df))
except Exception:
    _T = {2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262}
    def tcrit(df): return _T.get(df, 2.0)

d = pd.read_csv("results/runs.csv")
d = d[(d.status == "success") & d.seed.between(6, 15)]
if "run_id" in d.columns:
    d = d.drop_duplicates("run_id", keep="last")
cols = ["ambulance_travel_time_s", "ambulance_stops", "civilian_mean_time_loss_s"]
for c in cols:
    d[c] = pd.to_numeric(d[c], errors="coerce")

def paired(scn, route, ctl, col):
    sel = d[(d.scenario == scn) & (d.route_id == route)]
    a = sel[sel.controller == "fixed"].set_index("seed")[col]
    b = sel[sel.controller == ctl].set_index("seed")[col]
    j = pd.concat([a, b], axis=1, keys=["f", "c"]).dropna()
    if len(j) < 3:
        return None
    pct = (100 * (j.c - j.f) / j.f.replace(0, np.nan)).dropna()
    if len(pct) < 3:
        return None
    half = tcrit(len(pct) - 1) * pct.std(ddof=1) / np.sqrt(len(pct))
    return len(pct), pct.mean(), pct.mean() - half, pct.mean() + half

print("PAIRED % CHANGE VS FIXED (negative = better), by scenario / route / controller")
for scn in ["offpeak", "peak", "congested"]:
    for route in sorted(d[d.scenario == scn].route_id.unique()):
        for ctl in sorted(d[(d.scenario == scn) & (d.route_id == route)].controller.unique()):
            if ctl == "fixed":
                continue
            out = []
            for col in cols:
                r = paired(scn, route, ctl, col)
                out.append("n/a" if r is None else f"{r[1]:+6.1f}% [{r[2]:+.1f},{r[3]:+.1f}]")
            n = paired(scn, route, ctl, cols[0])
            print(f"{scn:9s} route {route} {ctl:22s} n={n[0] if n else 0:2d} | time {out[0]} | stops {out[1]} | civ {out[2]}")

print("\nLARGEST FIXED-CONTROLLER AMBULANCE TIMES (peak)")
x = d[(d.controller == "fixed") & (d.scenario == "peak")].sort_values("ambulance_travel_time_s", ascending=False)
print(x[["route_id", "seed", "ambulance_travel_time_s", "ambulance_stops"]].head(8).to_string(index=False))

print("\nAMBULANCE TIME BY ROUTE (peak, mean seconds)")
print(d[d.scenario == "peak"].groupby(["route_id", "controller"])["ambulance_travel_time_s"].agg(["mean", "min", "max", "count"]).round(1).to_string())
