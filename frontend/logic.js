// Pure helpers (no DOM). Tested in Node: node frontend/test_logic.js
const SCENARIO_ORDER = ["offpeak", "peak", "congested"];
const SCENARIO_LABEL = { offpeak: "Off-peak traffic", peak: "Peak traffic", congested: "Congested traffic" };
const VARIANT_LABEL = {
  adaptive: "Adaptive max-pressure (no ambulance logic)",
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

// ---- Explanations, trip report statistics, driver console helpers ----
const EVENT_WHY = {
  local_detection: "Ambulance detected within 150 m of this junction",
  alert_eta_within_lead_time: "Warning from the previous junction: ambulance due within the clearance lead time",
  ambulance_passed_stop_line: "Ambulance has passed the stop line, junction released",
  recovery_complete: "Held approaches have drained, back to the normal plan",
  max_hold: "Maximum hold time reached, junction released for safety",
  arrival_timeout: "Ambulance did not arrive in time, junction released",
  cancel: "Dispatch cancelled, junction released",
  release: "Released by the upstream junction"
};
function whyText(reason) { return EVENT_WHY[reason] || String(reason).replace(/_/g, " "); }

// Junctions pre-cleared, mean hold time and mean recovery time from the mode-transition events.
function eventStats(events) {
  const emergencyStart = {}, recoveryStart = {};
  const agents = new Set(), hold = [], rec = [];
  for (const e of events || []) {
    if (e.to_mode === "EMERGENCY") { agents.add(e.agent); emergencyStart[e.agent] = e.t; }
    else if (e.to_mode === "RECOVERY") {
      if (e.agent in emergencyStart) { hold.push(e.t - emergencyStart[e.agent]); delete emergencyStart[e.agent]; }
      recoveryStart[e.agent] = e.t;
    } else if (e.to_mode === "NORMAL" && e.agent in recoveryStart) {
      rec.push(e.t - recoveryStart[e.agent]); delete recoveryStart[e.agent];
    }
  }
  const mean = a => (a.length ? a.reduce((x, y) => x + y, 0) / a.length : null);
  return { junctions: agents.size, meanHold: mean(hold), meanRecovery: mean(rec) };
}

function distM(a, b) {
  const dLat = (a[0] - b[0]) * 111320;
  const dLon = (a[1] - b[1]) * 111320 * Math.cos((a[0] * Math.PI) / 180);
  return Math.hypot(dLat, dLon);
}

// Where along the route (by polyline index) each agent's junction is crossed; a junction crossed twice appears twice.
function crossings(route, agents, radius = 300) {
  const out = [];
  for (const ag of agents) {
    let run = null;
    for (let i = 0; i < route.length; i++) {
      const d = distM(route[i], [ag.lat, ag.lon]);
      if (d <= radius) {
        if (!run) run = { best: i, bd: d }; else if (d < run.bd) { run.best = i; run.bd = d; }
      } else if (run) { out.push({ agent: ag.id, idx: run.best }); run = null; }
    }
    if (run) out.push({ agent: ag.id, idx: run.best });
  }
  return out.sort((a, b) => a.idx - b.idx);
}

// Monotonic route index of the ambulance in every frame (null when it is not on the road).
function progressByFrame(route, frames, window = 120) {
  const out = [];
  let last = 0;
  for (const f of frames) {
    if (!f.ambulance || !route.length) { out.push(null); continue; }
    const end = Math.min(route.length - 1, last + window);
    let best = last, bd = Infinity;
    for (let i = last; i <= end; i++) {
      const d = distM(route[i], [f.ambulance.lat, f.ambulance.lon]);
      if (d < bd) { bd = d; best = i; }
    }
    last = best;
    out.push(best);
  }
  return out;
}

function nextCrossing(cross, idx) { return cross.find(c => c.idx > idx + 1) || null; }

// Short message for the ambulance driver about the junction ahead.
function driverMessage(agentId, state, eta) {
  const mode = (state && state.mode) || "NORMAL";
  const signal = state && state.signal;
  const tail = typeof eta === "number" ? ` · about ${eta.toFixed(0)} s away` : "";
  if (mode === "EMERGENCY" && signal === "G") return { level: "ok", text: `Junction ${agentId} ahead: green is set, keep going${tail}` };
  if (mode === "EMERGENCY") return { level: "warn", text: `Junction ${agentId} ahead: clearing the queue, signal changing${tail}` };
  return { level: "idle", text: `Junction ${agentId} ahead: not yet alerted${tail}` };
}

if (typeof module !== "undefined") {
  module.exports = { groupReplays, frameAt, derive, lerp, pctText, SCENARIO_ORDER, whyText, eventStats, distM, crossings, progressByFrame, nextCrossing, driverMessage };
}
