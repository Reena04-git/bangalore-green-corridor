// Pure helpers (no DOM). Tested in Node: node frontend/test_logic.js
const SCENARIO_ORDER = ["offpeak", "peak", "congested"];
const SCENARIO_LABEL = { offpeak: "Off-peak traffic", peak: "Peak traffic", congested: "Congested traffic" };
const VARIANT_LABEL = {
  full: "Full system",
  full_no_recovery: "No recovery mode",
  full_loss30: "30% message loss",
  full_loss100: "100% message loss",
  full_no_advance: "No advance warning",
  full_no_coordination: "No coordination (local detection only)"
};
const ROUTE_LABEL = {
  1: "Route 1: to Svastha Hospital (5.1 km)",
  2: "Route 2: to Amrik Hospital (2.4 km)",
  3: "Route 3: to Cloud Nine Hospital (4.9 km)"
};

// Pair fixed and full replays that share scenario, route and seed.
function groupReplays(list) {
  const groups = {};
  for (const e of list) {
    const key = `${e.scenario}|${e.route_id}|${e.seed}`;
    groups[key] = groups[key] || { key, scenario: e.scenario, route: e.route_id, seed: e.seed };
    groups[key][e.controller] = e.id;
  }
  return Object.values(groups)
    .filter(g => g.fixed && g.full)
    .sort((a, b) => SCENARIO_ORDER.indexOf(a.scenario) - SCENARIO_ORDER.indexOf(b.scenario) || a.route - b.route || a.seed - b.seed);
}

// Index of the last frame with t <= target, and the fraction towards the next frame.
function frameAt(frames, target) {
  if (!frames.length) return [0, 0];
  if (target <= frames[0].t) return [0, 0];
  let lo = 0, hi = frames.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (frames[mid].t <= target) lo = mid; else hi = mid - 1;
  }
  if (lo >= frames.length - 1) return [frames.length - 1, 0];
  const span = frames[lo + 1].t - frames[lo].t;
  return [lo, span > 0 ? (target - frames[lo].t) / span : 0];
}

// Trip time and final stops, derived from the frames (header summary is preferred when present).
function derive(replay) {
  const frames = replay.frames || [];
  const withAmb = frames.filter(f => f.ambulance);
  const header = replay.header || {};
  const summary = header.summary || {};
  let trip = null;
  if (withAmb.length) trip = withAmb[withAmb.length - 1].t - withAmb[0].t + 1;
  if (typeof summary.ambulance_travel_time_s === "number") trip = summary.ambulance_travel_time_s;
  const last = frames.length ? frames[frames.length - 1] : {};
  const metrics = last.metrics || {};
  const stops = typeof summary.ambulance_stops === "number" ? summary.ambulance_stops : (metrics.ambulance_stops ?? null);
  const civ = typeof summary.civilian_mean_time_loss_s === "number" ? summary.civilian_mean_time_loss_s : null;
  return {
    t0: frames.length ? frames[0].t : 0,
    duration: frames.length ? frames[frames.length - 1].t - frames[0].t : 0,
    trip, stops, redEntries: metrics.red_entries ?? null, civilianLoss: civ
  };
}

function lerp(a, b, f) { return a + (b - a) * f; }
function pctText(v) { return (v > 0 ? "+" : "") + v.toFixed(1) + "%"; }

if (typeof module !== "undefined") {
  module.exports = { groupReplays, frameAt, derive, lerp, pctText, SCENARIO_ORDER };
}
