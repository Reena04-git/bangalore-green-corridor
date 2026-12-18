// Pure helpers (no DOM). Tested in Node: node frontend/test_logic.js
const SCENARIO_ORDER = ["offpeak", "peak", "congested"];
const SCENARIO_LABEL = { offpeak: "Off-peak traffic", peak: "Peak traffic", congested: "Congested traffic" };
// Consistent display labels (Phase 3: ablation clarity)
const VARIANT_LABEL = {
  adaptive:             "Adaptive max-pressure (no ambulance logic)",
  full:                 "Full system",
  full_no_recovery:     "No recovery mode",
  full_loss30:          "30% message loss",
  full_loss100:         "100% message loss",
  full_no_advance:      "No advance warning (messages disabled)",
  full_no_coordination: "Reactive local preemption (no messages)",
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

// ---- Command Centre: KPI extraction from web_results.json ----

/**
 * Extract the route-1 / controller-"full" row for each scenario from
 * web_results.json rows[].  Returns an array of objects, one per scenario,
 * in SCENARIO_ORDER.  Any missing field is null so callers can show "n/a".
 *
 * @param {object} webResults - parsed web_results.json
 * @returns {Array<{scenario, time_pct, time_lo, time_hi, n,
 *                  amb_fixed_s, amb_ctl_s, stops_fixed, stops_ctl,
 *                  civ_pct, civ_fixed_s, civ_ctl_s}>}
 */
function kpiRows(webResults) {
  const rows = (webResults && webResults.rows) || [];
  return SCENARIO_ORDER.map(sc => {
    const r = rows.find(x => x.scenario === sc && x.route === 1 && x.controller === "full") || null;
    if (!r) return { scenario: sc, time_pct: null, time_lo: null, time_hi: null, n: null,
                     amb_fixed_s: null, amb_ctl_s: null, stops_fixed: null, stops_ctl: null,
                     civ_pct: null, civ_fixed_s: null, civ_ctl_s: null };
    return {
      scenario:    sc,
      time_pct:    r.time_pct    ?? null,
      time_lo:     r.time_lo     ?? null,
      time_hi:     r.time_hi     ?? null,
      n:           r.n           ?? null,
      amb_fixed_s: r.amb_time_fixed_s ?? null,
      amb_ctl_s:   r.amb_time_ctl_s   ?? null,
      stops_fixed: r.stops_fixed ?? null,
      stops_ctl:   r.stops_ctl   ?? null,
      civ_pct:     r.civ_pct     ?? null,
      civ_fixed_s: r.civ_fixed_s ?? null,
      civ_ctl_s:   r.civ_ctl_s   ?? null,
    };
  });
}

/**
 * Return the last frame whose ambulance is non-null, or the last frame overall.
 * Returns null when frames is empty.
 *
 * @param {Array} frames
 * @returns {object|null}
 */
function lastAmbulanceFrame(frames) {
  if (!frames || !frames.length) return null;
  for (let i = frames.length - 1; i >= 0; i--) {
    if (frames[i].ambulance) return frames[i];
  }
  return frames[frames.length - 1];
}

// ---- Dispatch Console helpers ----

/**
 * From the replay listing, build a route-keyed structure of available fixed+full pairs.
 * Returns an array of route objects sorted by route_id, each with the available scenario pairs.
 *
 * @param {Array} list - replay listing from /api/replays or list.json
 * @returns {Array<{route_id: number, pairs: Array<{scenario, seed, fixed_id, full_id}>}>}
 */
function dispatchGroups(list) {
  const byRoute = {};
  for (const e of (list || [])) {
    const key = `${e.scenario}|${e.seed}`;
    byRoute[e.route_id] = byRoute[e.route_id] || {};
    byRoute[e.route_id][key] = byRoute[e.route_id][key] || { scenario: e.scenario, seed: e.seed, route_id: e.route_id };
    byRoute[e.route_id][key][e.controller] = e.id;
  }
  const routes = [];
  for (const route_id of Object.keys(byRoute).map(Number).sort((a, b) => a - b)) {
    const pairs = Object.values(byRoute[route_id])
      .filter(p => p.fixed && p.full)
      .sort((a, b) => SCENARIO_ORDER.indexOf(a.scenario) - SCENARIO_ORDER.indexOf(b.scenario));
    if (pairs.length) routes.push({ route_id, pairs });
  }
  return routes;
}

/**
 * Build per-agent timing segments from mode-transition events.
 * Returns one entry per agent that entered EMERGENCY, with its segments in chronological order.
 * Each segment: { type: 'EMERGENCY'|'RECOVERY', start: number, end: number|null }.
 * end is null when no corresponding exit event exists (e.g. replay ended mid-recovery).
 *
 * @param {Array}  events - replay events array (each: {t, agent, from_mode, to_mode, reason})
 * @param {number} t0     - reference start time (first frame t), used for relative offsets
 * @param {number} tEnd   - reference end time (last frame t)
 * @returns {Array<{agent: string, segs: Array<{type, start, end}>}>}
 */
function agentTimeline(events, t0, tEnd) {
  const agentSegs = {}; // agent → [{type, start, end}]
  const open = {};      // agent → {type, start}

  for (const e of (events || [])) {
    const { t, agent, to_mode, from_mode } = e;
    if (to_mode === "EMERGENCY") {
      // Close any open segment first (shouldn't happen, but be safe)
      if (open[agent]) {
        agentSegs[agent] = agentSegs[agent] || [];
        agentSegs[agent].push({ type: open[agent].type, start: open[agent].start, end: t });
      }
      open[agent] = { type: "EMERGENCY", start: t };
      agentSegs[agent] = agentSegs[agent] || [];
    } else if (to_mode === "RECOVERY" && from_mode === "EMERGENCY") {
      if (open[agent] && open[agent].type === "EMERGENCY") {
        agentSegs[agent].push({ type: "EMERGENCY", start: open[agent].start, end: t });
      }
      open[agent] = { type: "RECOVERY", start: t };
    } else if (to_mode === "NORMAL" && from_mode === "RECOVERY") {
      if (open[agent] && open[agent].type === "RECOVERY") {
        agentSegs[agent] = agentSegs[agent] || [];
        agentSegs[agent].push({ type: "RECOVERY", start: open[agent].start, end: t });
      }
      delete open[agent];
    }
  }

  // Close any still-open segments at tEnd
  for (const [agent, seg] of Object.entries(open)) {
    agentSegs[agent] = agentSegs[agent] || [];
    agentSegs[agent].push({ type: seg.type, start: seg.start, end: tEnd });
  }

  // Convert to sorted array; sort agents by their first activation time
  return Object.entries(agentSegs)
    .filter(([, segs]) => segs.length > 0)
    .sort(([, a], [, b]) => (a[0] ? a[0].start : Infinity) - (b[0] ? b[0].start : Infinity))
    .map(([agent, segs]) => ({ agent, segs }));
}

// ---- Traffic Management helpers ----

/**
 * For a given scenario, return route-1 comparison rows for the primary
 * controllers (fixed baseline, adaptive, full) in display order.
 * Returns one object per present controller.  `fixed` is included as a
 * reference row even though it has no paired comparison against itself.
 *
 * @param {object} webResults
 * @param {string} scenario
 * @returns {Array<{controller, amb_fixed_s, amb_ctl_s, time_pct, time_lo, time_hi,
 *                  civ_fixed_s, civ_ctl_s, civ_pct, stops_fixed, stops_ctl, n}>}
 */
function tmControllerRows(webResults, scenario) {
  const rows = (webResults && webResults.rows) || [];
  const sc_rows = rows.filter(r => r.scenario === scenario && r.route === 1);
  const DISPLAY_ORDER = ["adaptive", "full"];
  const out = [];
  for (const ctrl of DISPLAY_ORDER) {
    const r = sc_rows.find(x => x.controller === ctrl);
    if (!r) continue;
    out.push({
      controller:  ctrl,
      amb_fixed_s: r.amb_time_fixed_s   ?? null,
      amb_ctl_s:   r.amb_time_ctl_s     ?? null,
      time_pct:    r.time_pct           ?? null,
      time_lo:     r.time_lo            ?? null,
      time_hi:     r.time_hi            ?? null,
      civ_fixed_s: r.civ_fixed_s        ?? null,
      civ_ctl_s:   r.civ_ctl_s          ?? null,
      civ_pct:     r.civ_pct            ?? null,
      stops_fixed: r.stops_fixed        ?? null,
      stops_ctl:   r.stops_ctl          ?? null,
      n:           r.n                  ?? null,
    });
  }
  return out;
}

/**
 * Compute per-agent and aggregate mode-time from replay events and frames.
 * Uses actual frame timestamps: the recording window is [frames[0].t, frames[last].t].
 * Agent mode is tracked via events; each agent spends time in NORMAL/EMERGENCY/RECOVERY.
 *
 * Returns:
 *  - agents: Map<agentId, {normal_s, emergency_s, recovery_s, transitions}>
 *  - aggregate: {total_s, normal_s, emergency_s, recovery_s}
 *
 * @param {Array} events  - replay events array
 * @param {Array} frames  - replay frames array
 * @param {Array} agentIds - all agent IDs known from header
 * @returns {{ agents: object, aggregate: object }}
 */
function modeTimeBreakdown(events, frames, agentIds) {
  if (!frames || frames.length < 2) {
    return { agents: {}, aggregate: { total_s: 0, normal_s: 0, emergency_s: 0, recovery_s: 0 } };
  }
  const t0   = frames[0].t;
  const tEnd = frames[frames.length - 1].t;
  const totalWindow = tEnd - t0;

  const ids = agentIds && agentIds.length ? agentIds : [];
  // Build sorted event list per agent
  const evByAgent = {};
  for (const id of ids) evByAgent[id] = [];
  for (const e of (events || [])) {
    if (!evByAgent[e.agent]) evByAgent[e.agent] = [];
    evByAgent[e.agent].push(e);
  }

  const agentOut = {};
  let agg_normal = 0, agg_emergency = 0, agg_recovery = 0;

  for (const id of ids) {
    const evs = (evByAgent[id] || []).slice().sort((a, b) => a.t - b.t);
    let normal_s = 0, emergency_s = 0, recovery_s = 0;
    let transitions = 0;
    let cur_mode = "NORMAL";
    let cur_start = t0;

    for (const e of evs) {
      const dur = Math.max(0, e.t - cur_start);
      if      (cur_mode === "NORMAL")    normal_s    += dur;
      else if (cur_mode === "EMERGENCY") emergency_s += dur;
      else if (cur_mode === "RECOVERY")  recovery_s  += dur;
      cur_mode  = e.to_mode;
      cur_start = e.t;
      transitions++;
    }
    // remainder
    const rem = Math.max(0, tEnd - cur_start);
    if      (cur_mode === "NORMAL")    normal_s    += rem;
    else if (cur_mode === "EMERGENCY") emergency_s += rem;
    else if (cur_mode === "RECOVERY")  recovery_s  += rem;

    agentOut[id] = {
      normal_s:    Math.round(normal_s),
      emergency_s: Math.round(emergency_s),
      recovery_s:  Math.round(recovery_s),
      transitions,
    };
    agg_normal    += normal_s;
    agg_emergency += emergency_s;
    agg_recovery  += recovery_s;
  }

  const nAgents = ids.length || 1;
  return {
    agents: agentOut,
    aggregate: {
      total_s:     Math.round(totalWindow * nAgents),
      normal_s:    Math.round(agg_normal),
      emergency_s: Math.round(agg_emergency),
      recovery_s:  Math.round(agg_recovery),
    },
  };
}

// ---- Safety & Audit helpers ----

/**
 * Convert a replay's events array into flat audit-log rows for display.
 * Each row: { t, agent, from_mode, to_mode, reason, why_text }
 *
 * @param {Array} events  - replay events array
 * @returns {Array<{t:number, agent:string, from_mode:string, to_mode:string, reason:string, why_text:string}>}
 */
function auditRows(events) {
  return (events || []).map(e => ({
    t:         e.t,
    agent:     e.agent      || "",
    from_mode: e.from_mode  || "",
    to_mode:   e.to_mode    || "",
    reason:    e.reason     || "",
    why_text:  whyText(e.reason || ""),
  }));
}

/**
 * Filter audit rows by optional agent and/or event-type (to_mode).
 * Pass null/undefined to skip a filter.
 *
 * @param {Array}  rows
 * @param {object} filters  - { agent?: string, toMode?: string }
 * @returns {Array}
 */
function filterAudit(rows, filters) {
  const { agent, toMode } = filters || {};
  return (rows || []).filter(r => {
    if (agent  && r.agent   !== agent)  return false;
    if (toMode && r.to_mode !== toMode) return false;
    return true;
  });
}

/**
 * Serialise audit rows to RFC 4180 CSV.
 * Columns: Timestamp (s), Agent, From mode, To mode, Reason, Explanation
 * Values containing commas, quotes, or newlines are double-quote-wrapped;
 * embedded double-quotes are doubled.
 *
 * @param {Array} rows  - output of auditRows / filterAudit
 * @returns {string}    - complete CSV string including header
 */
function auditToCsv(rows) {
  const COLS = ["Timestamp (s)", "Agent", "From mode", "To mode", "Reason", "Explanation"];
  const csvCell = v => {
    const s = String(v == null ? "" : v);
    if (/[,"\n\r]/.test(s)) return `"${s.replace(/"/g, '""')}"`;
    return s;
  };
  const lines = [COLS.join(",")];
  for (const r of (rows || [])) {
    lines.push([r.t, r.agent, r.from_mode, r.to_mode, r.reason, r.why_text].map(csvCell).join(","));
  }
  return lines.join("\r\n");
}

// ---- Results tab helpers ----

/**
 * Return a note string if the fixed-baseline mean ambulance time is below 400 s
 * (indicating a short route where advance warning has little time to act),
 * or null otherwise.
 *
 * @param {number|null} ambFixedS - fixed-baseline mean ambulance travel time in seconds
 * @returns {string|null}
 */
function shortRouteNote(ambFixedS) {
  if (ambFixedS == null) return null;
  return ambFixedS < 400 ? "short route: little time for advance warning" : null;
}

/**
 * Return a one-line plain-text note about recovery mode from recovery stats.
 * Reports same-timestep event-log transitions, not physically zero-duration
 * recovery. Clearly labels the seed-7 replay sample and civilian-delay limits.
 *
 * @param {number|null} shareZero - share of 0-second recoveries (0–1)
 * @param {number|null} count     - total recovery event count
 * @returns {string}
 */
function recoveryStatsNote(shareZero, count) {
  if (shareZero == null || count == null) return "Recovery duration data not available.";
  const pct = Math.round(shareZero * 100);
  if (shareZero >= 0.8) {
    return `${pct}% of ${count} recovery transitions in the available seed-7 replays were same-timestep RECOVERY→NORMAL event-log transitions (0 s in the event log), not evidence that physical traffic recovery lasted zero seconds. This descriptive sample is insufficient to establish recovery effectiveness or civilian-delay impact across the full evaluation.`;
  }
  return `${pct}% of ${count} recovery transitions in the available seed-7 replays were same-timestep RECOVERY→NORMAL event-log transitions (0 s in the event log), not evidence that physical traffic recovery lasted zero seconds. This descriptive sample is insufficient to establish recovery effectiveness or civilian-delay impact across the full evaluation.`;
}

// ---- Feature B: Ablation chart + controller comparison ----

/**
 * Return the ablation bar-chart rows for the peak / route-1 evaluation.
 * Order matches the spec:
 *   adaptive, full_no_coordination (reactive local preemption),
 *   full_no_advance (no advance warning, merged label),
 *   full_loss30 (30% message loss), full_no_recovery, full (full system).
 *
 * Each row: { controller, label, n, time_pct, time_lo, time_hi,
 *             amb_fixed_s, amb_ctl_s, civ_pct, civ_fixed_s, civ_ctl_s }
 *
 * @param {object} webResults
 * @returns {Array}
 */
function ablationRows(webResults) {
  const rows = (webResults && webResults.rows) || [];
  const sc = "peak";
  const ABLATION_ORDER = [
    "adaptive",
    "full_no_coordination",
    "full_no_advance",
    "full_loss100",
    "full_loss30",
    "full_no_recovery",
    "full",
  ];
  const ABLATION_LABEL = {
    adaptive:             "Adaptive (no ambulance logic)",
    full_no_coordination: "Reactive local preemption",
    full_no_advance:      "No advance warning",
    full_loss100:         "100% message loss",
    full_loss30:          "30% message loss",
    full_no_recovery:     "No recovery mode",
    full:                 "Full system",
  };
  return ABLATION_ORDER.map(ctrl => {
    const r = rows.find(x => x.scenario === sc && x.route === 1 && x.controller === ctrl) || null;
    return {
      controller:  ctrl,
      label:       ABLATION_LABEL[ctrl] || ctrl,
      n:           r ? (r.n           ?? null) : null,
      time_pct:    r ? (r.time_pct    ?? null) : null,
      time_lo:     r ? (r.time_lo     ?? null) : null,
      time_hi:     r ? (r.time_hi     ?? null) : null,
      amb_fixed_s: r ? (r.amb_time_fixed_s ?? null) : null,
      amb_ctl_s:   r ? (r.amb_time_ctl_s   ?? null) : null,
      civ_pct:     r ? (r.civ_pct     ?? null) : null,
      civ_fixed_s: r ? (r.civ_fixed_s ?? null) : null,
      civ_ctl_s:   r ? (r.civ_ctl_s   ?? null) : null,
    };
  });
}

/**
 * Controller comparison table: for a given scenario, return route-1 rows for
 * fixed baseline, adaptive (if present), full_no_coordination (reactive local
 * preemption), and full system — the four controllers named in the spec.
 *
 * @param {object} webResults
 * @param {string} scenario
 * @returns {Array<{controller, label, amb_fixed_s, amb_ctl_s, time_pct,
 *                  time_lo, time_hi, civ_fixed_s, civ_ctl_s, civ_pct, n}>}
 */
function controllerComparisonRows(webResults, scenario) {
  const rows = (webResults && webResults.rows) || [];
  const sc_rows = rows.filter(r => r.scenario === scenario && r.route === 1);
  const DISPLAY_ORDER = [
    { ctrl: "fixed",             label: "Fixed-time signals (baseline)" },
    { ctrl: "adaptive",          label: "Adaptive max-pressure" },
    { ctrl: "full_no_coordination", label: "Reactive local preemption" },
    { ctrl: "full",              label: "Full system" },
  ];
  const out = [];
  for (const { ctrl, label } of DISPLAY_ORDER) {
    const r = sc_rows.find(x => x.controller === ctrl);
    if (!r && ctrl !== "fixed") continue;  // skip absent optional controllers
    if (!r) continue;
    out.push({
      controller:  ctrl,
      label,
      amb_fixed_s: r.amb_time_fixed_s   ?? null,
      amb_ctl_s:   ctrl === "fixed" ? (r.amb_time_fixed_s ?? null) : (r.amb_time_ctl_s ?? null),
      time_pct:    ctrl === "fixed" ? null : (r.time_pct ?? null),
      time_lo:     ctrl === "fixed" ? null : (r.time_lo  ?? null),
      time_hi:     ctrl === "fixed" ? null : (r.time_hi  ?? null),
      civ_fixed_s: r.civ_fixed_s ?? null,
      civ_ctl_s:   ctrl === "fixed" ? (r.civ_fixed_s ?? null) : (r.civ_ctl_s ?? null),
      civ_pct:     ctrl === "fixed" ? null : (r.civ_pct ?? null),
      n:           r.n ?? null,
    });
  }
  return out;
}

// ---- Feature C: Impact estimate ----

/**
 * From paired (fixed - full) ambulance times per scenario, compute the
 * mean seconds saved and multiply by an assumed annual trip count.
 *
 * Returns:
 *  perScenario: Array<{ scenario, saved_s, ci_lo_s, ci_hi_s, n }>
 *  hoursPerYear: { offpeak, peak, congested } — NaN when data missing
 *
 * saved_s is positive when the full system is faster.
 * ci bounds are on the saved seconds (not %), derived from % CI × fixed mean.
 *
 * @param {object} webResults
 * @param {number} tripsPerYear
 * @returns {{ perScenario: Array, hoursPerYear: object }}
 */
function impactEstimate(webResults, tripsPerYear) {
  const rows = (webResults && webResults.rows) || [];
  const perScenario = SCENARIO_ORDER.map(sc => {
    const r = rows.find(x => x.scenario === sc && x.route === 1 && x.controller === "full") || null;
    if (!r || r.amb_time_fixed_s == null || r.amb_time_ctl_s == null) {
      return { scenario: sc, saved_s: null, ci_lo_s: null, ci_hi_s: null, n: null };
    }
    const saved_s = r.amb_time_fixed_s - r.amb_time_ctl_s;
    // CI on absolute seconds: lo/hi are % changes, negative = improvement
    // saved_lo = -(hi_pct / 100) * fixed  (hi_pct is less negative = smaller saving)
    const ci_lo_s = r.time_hi != null ? -(r.time_hi / 100) * r.amb_time_fixed_s : null;
    const ci_hi_s = r.time_lo != null ? -(r.time_lo / 100) * r.amb_time_fixed_s : null;
    return { scenario: sc, saved_s, ci_lo_s, ci_hi_s, n: r.n ?? null };
  });

  const trips = Number(tripsPerYear) || 0;
  const hoursPerYear = {};
  for (const row of perScenario) {
    hoursPerYear[row.scenario] = row.saved_s != null
      ? (row.saved_s * trips) / 3600
      : NaN;
  }

  return { perScenario, hoursPerYear };
}

// ---- Feature D: Recovery stats from recovery_stats.json ----

/**
 * Parse recovery_stats.json into display-ready rows, one per agent that has data,
 * plus an overall row.
 *
 * Each row: { agent, recovery_count, recovery_mean_s, recovery_share_zero,
 *             incomplete_recovery_count, hold_count, hold_mean_s }
 *
 * @param {object} recoveryStats  — parsed recovery_stats.json
 * @returns {Array}
 */
function recoveryStatsRows(recoveryStats) {
  if (!recoveryStats) return [];
  const out = [];

  const addRow = (agent, data) => {
    const rec  = (data && data.recovery) || {};
    const hold = (data && data.hold)     || {};
    out.push({
      agent,
      recovery_count:      rec.count      ?? null,
      recovery_mean_s:     rec.mean_s     ?? null,
      recovery_share_zero: rec.share_zero ?? null,
      incomplete_recovery_count: data.incomplete_recovery_count ?? null,
      hold_count:          hold.count     ?? null,
      hold_mean_s:         hold.mean_s    ?? null,
    });
  };

  if (recoveryStats.overall) addRow("Overall", recoveryStats.overall);
  const perAgent = recoveryStats.per_agent || {};
  for (const agent of Object.keys(perAgent).sort()) {
    addRow(agent, perAgent[agent]);
  }
  return out;
}

if (typeof module !== "undefined") {
  module.exports = { groupReplays, frameAt, derive, lerp, pctText, SCENARIO_ORDER,
                     whyText, eventStats, distM, crossings, progressByFrame,
                     nextCrossing, driverMessage, kpiRows, lastAmbulanceFrame,
                     dispatchGroups, agentTimeline,
                     tmControllerRows, modeTimeBreakdown,
                     auditRows, filterAudit, auditToCsv,
                     shortRouteNote, recoveryStatsNote,
                     ablationRows, controllerComparisonRows,
                     impactEstimate, recoveryStatsRows };
}
