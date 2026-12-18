const assert = require("assert");
const { groupReplays, frameAt, derive, pctText, whyText, eventStats, crossings,
        progressByFrame, nextCrossing, driverMessage, kpiRows, lastAmbulanceFrame,
        dispatchGroups, agentTimeline,
        tmControllerRows, modeTimeBreakdown,
        auditRows, filterAudit, auditToCsv,
        shortRouteNote, recoveryStatsNote,
        ablationRows, controllerComparisonRows,
        impactEstimate, recoveryStatsRows } = require("./logic.js");

const list = [
  { id: "a", scenario: "peak", controller: "fixed", seed: 7, route_id: 1 },
  { id: "b", scenario: "peak", controller: "full", seed: 7, route_id: 1 },
  { id: "c", scenario: "offpeak", controller: "full", seed: 7, route_id: 1 },
  { id: "d", scenario: "offpeak", controller: "fixed", seed: 7, route_id: 1 },
  { id: "e", scenario: "congested", controller: "full", seed: 7, route_id: 1 }
];
const g = groupReplays(list);
assert.deepStrictEqual(g.map(x => x.scenario), ["offpeak", "peak"]);   // unpaired congested dropped, order fixed
assert.strictEqual(g[1].fixed, "a");

const frames = [{ t: 100 }, { t: 101 }, { t: 103 }];
assert.deepStrictEqual(frameAt(frames, 50), [0, 0]);
assert.deepStrictEqual(frameAt(frames, 100.5), [0, 0.5]);
assert.deepStrictEqual(frameAt(frames, 102), [1, 0.5]);
assert.deepStrictEqual(frameAt(frames, 999), [2, 0]);
assert.deepStrictEqual(frameAt([], 5), [0, 0]);

const rep = { header: {}, frames: [
  { t: 10, ambulance: { lat: 1, lon: 1 }, metrics: { ambulance_stops: 0 } },
  { t: 20, ambulance: { lat: 1, lon: 2 }, metrics: { ambulance_stops: 1 } },
  { t: 21, ambulance: null, metrics: { ambulance_stops: 2, red_entries: 0 } }] };
const d = derive(rep);
assert.strictEqual(d.trip, 11);
assert.strictEqual(d.stops, 2);
assert.strictEqual(d.duration, 11);
const d2 = derive({ header: { summary: { ambulance_travel_time_s: 500, ambulance_stops: 1 } }, frames: rep.frames });
assert.strictEqual(d2.trip, 500);
assert.strictEqual(d2.stops, 1);
assert.strictEqual(pctText(-12.34), "-12.3%");
assert.strictEqual(pctText(2), "+2.0%");

// --- explanations and event statistics
assert.ok(whyText("local_detection").includes("150 m"));
assert.strictEqual(whyText("some_new_reason"), "some new reason");
const ev = [
  { t: 10, agent: "A04", from_mode: "NORMAL", to_mode: "EMERGENCY", reason: "local_detection" },
  { t: 30, agent: "A04", from_mode: "EMERGENCY", to_mode: "RECOVERY", reason: "ambulance_passed_stop_line" },
  { t: 40, agent: "A04", from_mode: "RECOVERY", to_mode: "NORMAL", reason: "recovery_complete" },
  { t: 50, agent: "A05", from_mode: "NORMAL", to_mode: "EMERGENCY", reason: "alert_eta_within_lead_time" }
];
const es = eventStats(ev);
assert.strictEqual(es.junctions, 2);
assert.strictEqual(es.meanHold, 20);
assert.strictEqual(es.meanRecovery, 10);
assert.strictEqual(eventStats([]).junctions, 0);
assert.strictEqual(eventStats([]).meanHold, null);

// --- route geometry: a straight route along a latitude, junction X crossed once, junction Y crossed twice
const route = [];
for (let i = 0; i <= 100; i++) route.push([12.0, 77.0 + i * 0.0002]);            // ~22 m per step, east
for (let i = 1; i <= 40; i++) route.push([12.0 + i * 0.0002, 77.02]);             // north
for (let i = 1; i <= 100; i++) route.push([12.008, 77.02 - i * 0.0002]);          // west, ~800 m north of start
const agents = [
  { id: "X", lat: 12.0, lon: 77.005 },
  { id: "Y", lat: 12.0, lon: 77.02 },
  { id: "Z", lat: 12.0081, lon: 77.0 }
];
const cr = crossings(route, agents, 100);
assert.deepStrictEqual(cr.map(c => c.agent), ["X", "Y", "Z"]);                      // ordered by position along the route
assert.ok(cr[0].idx < cr[1].idx && cr[1].idx < cr[2].idx);

const frames2 = route.filter((_, i) => i % 10 === 0).map((p, i) => ({ t: i, ambulance: { lat: p[0], lon: p[1] } }));
frames2.push({ t: 999, ambulance: null });
const prog = progressByFrame(route, frames2);
for (let i = 1; i < prog.length - 1; i++) assert.ok(prog[i] >= prog[i - 1]);        // never goes backwards
assert.strictEqual(prog[prog.length - 1], null);
assert.strictEqual(prog[0], 0);
const nx = nextCrossing(cr, 0);
assert.strictEqual(nx.agent, "X");
assert.strictEqual(nextCrossing(cr, cr[2].idx + 5), null);

// --- driver message
assert.strictEqual(driverMessage("A07", { mode: "EMERGENCY", signal: "G" }, 12).level, "ok");
assert.ok(driverMessage("A07", { mode: "EMERGENCY", signal: "G" }, 12).text.includes("12 s"));
assert.strictEqual(driverMessage("A07", { mode: "EMERGENCY", signal: "r" }, null).level, "warn");
assert.strictEqual(driverMessage("A07", { mode: "NORMAL", signal: "r" }, null).level, "idle");

// --- kpiRows
const mockWebResults = {
  rows: [
    { scenario: "offpeak", route: 1, controller: "full", n: 10,
      time_pct: -15.9, time_lo: -20.3, time_hi: -11.5,
      amb_time_fixed_s: 671.8, amb_time_ctl_s: 565.0,
      stops_fixed: 3.0, stops_ctl: 1.7, civ_pct: -2.7,
      civ_fixed_s: 148.4, civ_ctl_s: 144.6 },
    { scenario: "peak",    route: 1, controller: "full", n: 10,
      time_pct: -22.7, time_lo: -29.9, time_hi: -15.5,
      amb_time_fixed_s: 718.7, amb_time_ctl_s: 548.5,
      stops_fixed: 3.5, stops_ctl: 1.1, civ_pct: -3.5,
      civ_fixed_s: 260.5, civ_ctl_s: 252.1 },
    // congested intentionally missing to test null fallback
    // route=2 row should be ignored
    { scenario: "offpeak", route: 2, controller: "full", n: 5,
      time_pct: -5.0, time_lo: -8.0, time_hi: -2.0,
      amb_time_fixed_s: 400.0, amb_time_ctl_s: 380.0,
      stops_fixed: 2.0, stops_ctl: 1.0, civ_pct: -1.0,
      civ_fixed_s: 100.0, civ_ctl_s: 99.0 },
  ]
};
const kpi = kpiRows(mockWebResults);
// Returns one row per scenario in SCENARIO_ORDER
assert.strictEqual(kpi.length, 3);
assert.deepStrictEqual(kpi.map(r => r.scenario), ["offpeak", "peak", "congested"]);
// offpeak values present
assert.strictEqual(kpi[0].time_pct, -15.9);
assert.strictEqual(kpi[0].n, 10);
assert.strictEqual(kpi[0].amb_fixed_s, 671.8);
// peak values present
assert.strictEqual(kpi[1].time_pct, -22.7);
// congested missing → all nulls
assert.strictEqual(kpi[2].time_pct, null);
assert.strictEqual(kpi[2].n, null);
// route-2 row is ignored (offpeak route-1 is used, not route-2)
assert.strictEqual(kpi[0].amb_fixed_s, 671.8); // route 1 value, not 400.0
// empty / null input
const kpiEmpty = kpiRows({});
assert.strictEqual(kpiEmpty.length, 3);
assert.ok(kpiEmpty.every(r => r.time_pct === null));
const kpiNull = kpiRows(null);
assert.strictEqual(kpiNull.length, 3);

// --- lastAmbulanceFrame
const framesWithAmb = [
  { t: 1, ambulance: null },
  { t: 2, ambulance: { lat: 12.9, lon: 77.7 } },
  { t: 3, ambulance: null }
];
assert.strictEqual(lastAmbulanceFrame(framesWithAmb).t, 2);
// No ambulance frames → last frame
const framesNoAmb = [{ t: 1, ambulance: null }, { t: 2, ambulance: null }];
assert.strictEqual(lastAmbulanceFrame(framesNoAmb).t, 2);
// Empty → null
assert.strictEqual(lastAmbulanceFrame([]), null);
assert.strictEqual(lastAmbulanceFrame(null), null);

// --- dispatchGroups
const mockList = [
  { id: "r1_fixed", scenario: "offpeak", controller: "fixed", seed: 7, route_id: 1 },
  { id: "r1_full",  scenario: "offpeak", controller: "full",  seed: 7, route_id: 1 },
  { id: "r1p_fixed",scenario: "peak",   controller: "fixed", seed: 7, route_id: 1 },
  { id: "r1p_full", scenario: "peak",   controller: "full",  seed: 7, route_id: 1 },
  { id: "r2_fixed", scenario: "peak",   controller: "fixed", seed: 7, route_id: 2 },
  { id: "r2_full",  scenario: "peak",   controller: "full",  seed: 7, route_id: 2 },
  // route 3 fixed only — should be excluded from pairs
  { id: "r3_fixed", scenario: "peak",   controller: "fixed", seed: 7, route_id: 3 },
  // unpaired item
  { id: "r4_full",  scenario: "peak",   controller: "full",  seed: 7, route_id: 4 },
];
const dg = dispatchGroups(mockList);
// Routes 1 and 2 have full pairs; route 3 and 4 do not
assert.deepStrictEqual(dg.map(r => r.route_id), [1, 2]);
// Route 1 has 2 pairs (offpeak, peak)
assert.strictEqual(dg[0].pairs.length, 2);
assert.strictEqual(dg[0].pairs[0].scenario, "offpeak"); // SCENARIO_ORDER: offpeak first
assert.strictEqual(dg[0].pairs[0].fixed,  "r1_fixed");
assert.strictEqual(dg[0].pairs[0].full,   "r1_full");
// Route 2 has 1 pair
assert.strictEqual(dg[1].pairs.length, 1);
assert.strictEqual(dg[1].pairs[0].scenario, "peak");
// empty list
assert.deepStrictEqual(dispatchGroups([]), []);
assert.deepStrictEqual(dispatchGroups(null), []);

// --- agentTimeline
const evFull = [
  { t: 906,  agent: "A04", from_mode: "NORMAL",    to_mode: "EMERGENCY", reason: "local_detection" },
  { t: 925,  agent: "A04", from_mode: "EMERGENCY", to_mode: "RECOVERY",  reason: "ambulance_passed_stop_line" },
  { t: 925,  agent: "A04", from_mode: "RECOVERY",  to_mode: "NORMAL",    reason: "recovery_complete" },
  { t: 1009, agent: "A05", from_mode: "NORMAL",    to_mode: "EMERGENCY", reason: "local_detection" },
  { t: 1033, agent: "A05", from_mode: "EMERGENCY", to_mode: "RECOVERY",  reason: "ambulance_passed_stop_line" },
  // A05 recovery left open
];
const tl = agentTimeline(evFull, 906, 1100);
// A04 appears first (earlier activation), A05 second
assert.strictEqual(tl.length, 2);
assert.strictEqual(tl[0].agent, "A04");
assert.strictEqual(tl[1].agent, "A05");
// A04: 1 EMERGENCY seg + 1 RECOVERY seg
const a04 = tl[0].segs;
assert.strictEqual(a04.length, 2);
assert.strictEqual(a04[0].type, "EMERGENCY");
assert.strictEqual(a04[0].start, 906);
assert.strictEqual(a04[0].end, 925);
assert.strictEqual(a04[1].type, "RECOVERY");
assert.strictEqual(a04[1].start, 925);
assert.strictEqual(a04[1].end, 925);
// A05: 1 EMERGENCY seg + 1 open RECOVERY (closed at tEnd)
const a05 = tl[1].segs;
assert.strictEqual(a05.length, 2);
assert.strictEqual(a05[0].type, "EMERGENCY");
assert.strictEqual(a05[0].start, 1009);
assert.strictEqual(a05[0].end,   1033);
assert.strictEqual(a05[1].type, "RECOVERY");
assert.strictEqual(a05[1].start, 1033);
assert.strictEqual(a05[1].end,   1100); // closed at tEnd
// Empty events
const tlEmpty = agentTimeline([], 900, 1000);
assert.deepStrictEqual(tlEmpty, []);
const tlNull = agentTimeline(null, 900, 1000);
assert.deepStrictEqual(tlNull, []);

// --- tmControllerRows
const mockWR2 = {
  rows: [
    { scenario: "peak", route: 1, controller: "adaptive", n: 9,
      amb_time_fixed_s: 723.7, amb_time_ctl_s: 684.2, time_pct: -4.3, time_lo: -14.2, time_hi: 5.5,
      stops_fixed: 3.56, stops_ctl: 4.0, civ_fixed_s: 249.9, civ_ctl_s: 265.9, civ_pct: 6.8 },
    { scenario: "peak", route: 1, controller: "full", n: 10,
      amb_time_fixed_s: 718.7, amb_time_ctl_s: 548.5, time_pct: -22.7, time_lo: -29.9, time_hi: -15.5,
      stops_fixed: 3.5, stops_ctl: 1.1, civ_fixed_s: 260.5, civ_ctl_s: 252.1, civ_pct: -3.5 },
    // offpeak full — should be excluded when scenario="peak"
    { scenario: "offpeak", route: 1, controller: "full", n: 10,
      amb_time_fixed_s: 671.8, amb_time_ctl_s: 565.0, time_pct: -15.9, time_lo: -20.3, time_hi: -11.5,
      stops_fixed: 3.0, stops_ctl: 1.7, civ_fixed_s: 148.4, civ_ctl_s: 144.6, civ_pct: -2.7 },
    // ablation variant — should be excluded (not adaptive/full)
    { scenario: "peak", route: 1, controller: "full_loss100", n: 10,
      amb_time_fixed_s: 718.7, amb_time_ctl_s: 632.1, time_pct: -11.2, time_lo: -17.8, time_hi: -4.7,
      stops_fixed: 3.5, stops_ctl: 3.0, civ_fixed_s: 260.5, civ_ctl_s: 253.3, civ_pct: -3.1 },
  ]
};
const tcr = tmControllerRows(mockWR2, "peak");
// Only adaptive and full for peak; order: adaptive first, full second
assert.strictEqual(tcr.length, 2);
assert.strictEqual(tcr[0].controller, "adaptive");
assert.strictEqual(tcr[1].controller, "full");
assert.strictEqual(tcr[0].time_pct, -4.3);
assert.strictEqual(tcr[1].amb_ctl_s, 548.5);
// offpeak rows excluded
assert.ok(tcr.every(r => r.amb_fixed_s !== 671.8));
// missing scenario returns empty
assert.deepStrictEqual(tmControllerRows(mockWR2, "congested"), []);
// null input
assert.deepStrictEqual(tmControllerRows(null, "peak"), []);

// --- modeTimeBreakdown
const tmFrames = [
  { t: 100 }, { t: 200 }, { t: 300 },  // window = 200 s
];
const tmEvents = [
  { t: 120, agent: "A04", from_mode: "NORMAL",    to_mode: "EMERGENCY" },
  { t: 150, agent: "A04", from_mode: "EMERGENCY", to_mode: "RECOVERY"  },
  { t: 180, agent: "A04", from_mode: "RECOVERY",  to_mode: "NORMAL"    },
];
const mtb = modeTimeBreakdown(tmEvents, tmFrames, ["A04", "A05"]);
// A04: normal 20s (100→120), emergency 30s (120→150), recovery 30s (150→180), normal 120s (180→300)
assert.strictEqual(mtb.agents["A04"].normal_s,    140); // 20 + 120
assert.strictEqual(mtb.agents["A04"].emergency_s,  30);
assert.strictEqual(mtb.agents["A04"].recovery_s,   30);
assert.strictEqual(mtb.agents["A04"].transitions,   3);
// A05: all NORMAL (no events)
assert.strictEqual(mtb.agents["A05"].normal_s,    200);
assert.strictEqual(mtb.agents["A05"].emergency_s,   0);
// aggregate
assert.strictEqual(mtb.aggregate.total_s,         400); // 200s × 2 agents
assert.strictEqual(mtb.aggregate.emergency_s,      30);
// empty frames
const mtbEmpty = modeTimeBreakdown([], [], []);
assert.strictEqual(mtbEmpty.aggregate.total_s, 0);

// --- auditRows
const rawEvents = [
  { t: 906,  agent: "A04", from_mode: "NORMAL",    to_mode: "EMERGENCY", reason: "local_detection" },
  { t: 925,  agent: "A04", from_mode: "EMERGENCY", to_mode: "RECOVERY",  reason: "ambulance_passed_stop_line" },
  { t: 940,  agent: "A04", from_mode: "RECOVERY",  to_mode: "NORMAL",    reason: "recovery_complete" },
];
const ar = auditRows(rawEvents);
assert.strictEqual(ar.length, 3);
assert.strictEqual(ar[0].t, 906);
assert.strictEqual(ar[0].agent, "A04");
assert.strictEqual(ar[0].from_mode, "NORMAL");
assert.strictEqual(ar[0].to_mode, "EMERGENCY");
assert.strictEqual(ar[0].reason, "local_detection");
assert.ok(ar[0].why_text.includes("150 m"));      // whyText passthrough
assert.ok(ar[1].why_text.includes("stop line"));   // whyText passthrough
assert.deepStrictEqual(auditRows([]), []);
assert.deepStrictEqual(auditRows(null), []);

// --- filterAudit
const fa1 = filterAudit(ar, { agent: "A04" });
assert.strictEqual(fa1.length, 3);
const fa2 = filterAudit(ar, { toMode: "EMERGENCY" });
assert.strictEqual(fa2.length, 1);
assert.strictEqual(fa2[0].to_mode, "EMERGENCY");
const fa3 = filterAudit(ar, { agent: "A99" });
assert.strictEqual(fa3.length, 0);
const fa4 = filterAudit(ar, { agent: "A04", toMode: "RECOVERY" });
assert.strictEqual(fa4.length, 1);
// no filter → all rows
assert.strictEqual(filterAudit(ar, {}).length, 3);
assert.strictEqual(filterAudit(ar, null).length, 3);

// --- auditToCsv
const csv = auditToCsv(ar);
const csvLines = csv.split("\r\n");
// Header
assert.strictEqual(csvLines[0], "Timestamp (s),Agent,From mode,To mode,Reason,Explanation");
// Data rows
assert.strictEqual(csvLines.length, 4); // header + 3 rows
assert.ok(csvLines[1].startsWith("906,A04,NORMAL,EMERGENCY,local_detection"));
// Empty rows → header only
const csvEmpty = auditToCsv([]);
assert.strictEqual(csvEmpty, "Timestamp (s),Agent,From mode,To mode,Reason,Explanation");
// Values with commas/quotes are wrapped
const specialRows = auditRows([{ t: 1, agent: "A01", from_mode: "NORMAL", to_mode: "EMERGENCY",
                                  reason: 'test,reason "quoted"' }]);
const csvSpecial = auditToCsv(specialRows);
assert.ok(csvSpecial.includes('"test,reason ""quoted"""'));

// --- shortRouteNote
assert.strictEqual(shortRouteNote(305.5), "short route: little time for advance warning");
assert.strictEqual(shortRouteNote(671.8), null);
assert.strictEqual(shortRouteNote(399), "short route: little time for advance warning");
assert.strictEqual(shortRouteNote(400), null);
assert.strictEqual(shortRouteNote(null), null);

// --- recoveryStatsNote
const rNote80 = recoveryStatsNote(0.86, 22);
assert.ok(rNote80.includes("86%"));
assert.ok(rNote80.includes("same-timestep"));
assert.ok(rNote80.includes("event-log"));
assert.ok(rNote80.includes("not evidence"));
assert.ok(rNote80.includes("seed-7") || rNote80.includes("available"));
assert.ok(rNote80.includes("civilian-delay"));
assert.ok(!rNote80.includes("no measurable effect"));                      // must not make causal claim
const rNoteLow = recoveryStatsNote(0.5, 10);
assert.ok(rNoteLow.includes("50%"));
assert.ok(rNoteLow.includes("same-timestep"));
assert.ok(rNoteLow.includes("not evidence"));
assert.ok(rNoteLow.includes("civilian-delay"));
assert.ok(!rNoteLow.includes("no measurable effect"));
const rNoteNull = recoveryStatsNote(null, null);
assert.ok(rNoteNull.includes("not available"));

// --- ablationRows
const mockWRabl = {
  rows: [
    { scenario: "peak", route: 1, controller: "adaptive",             n: 9,  time_pct: -4.3,  time_lo: -14.2, time_hi: 5.5,   amb_time_fixed_s: 723.7, amb_time_ctl_s: 684.2, civ_pct: 6.8,  civ_fixed_s: 249.9, civ_ctl_s: 265.9 },
    { scenario: "peak", route: 1, controller: "full_no_coordination", n: 10, time_pct: -11.2, time_lo: -17.8, time_hi: -4.7,  amb_time_fixed_s: 718.7, amb_time_ctl_s: 632.1, civ_pct: -3.1, civ_fixed_s: 260.5, civ_ctl_s: 253.3 },
    { scenario: "peak", route: 1, controller: "full_no_advance",      n: 10, time_pct: -11.2, time_lo: -17.8, time_hi: -4.7,  amb_time_fixed_s: 718.7, amb_time_ctl_s: 632.1, civ_pct: -3.1, civ_fixed_s: 260.5, civ_ctl_s: 253.3 },
    { scenario: "peak", route: 1, controller: "full_loss100",         n: 10, time_pct: -11.2, time_lo: -17.8, time_hi: -4.7,  amb_time_fixed_s: 718.7, amb_time_ctl_s: 632.1, civ_pct: -3.1, civ_fixed_s: 260.5, civ_ctl_s: 253.3 },
    { scenario: "peak", route: 1, controller: "full_loss30",          n: 10, time_pct: -19.7, time_lo: -26.5, time_hi: -12.8, amb_time_fixed_s: 718.7, amb_time_ctl_s: 571.0, civ_pct: -3.3, civ_fixed_s: 260.5, civ_ctl_s: 252.5 },
    { scenario: "peak", route: 1, controller: "full_no_recovery",     n: 10, time_pct: -13.8, time_lo: -20.4, time_hi: -7.2,  amb_time_fixed_s: 718.7, amb_time_ctl_s: 613.3, civ_pct: -3.4, civ_fixed_s: 260.5, civ_ctl_s: 252.3 },
    { scenario: "peak", route: 1, controller: "full",                 n: 10, time_pct: -22.7, time_lo: -29.9, time_hi: -15.5, amb_time_fixed_s: 718.7, amb_time_ctl_s: 548.5, civ_pct: -3.5, civ_fixed_s: 260.5, civ_ctl_s: 252.1 },
  ]
};
const abl = ablationRows(mockWRabl);
// Returns 7 rows in spec order
assert.strictEqual(abl.length, 7);
assert.strictEqual(abl[0].controller, "adaptive");
assert.strictEqual(abl[6].controller, "full");
// Values populated
assert.strictEqual(abl[0].time_pct, -4.3);
assert.strictEqual(abl[6].time_pct, -22.7);
assert.strictEqual(abl[6].n, 10);
// Labels distinct and correct
assert.ok(abl[6].label === "Full system");
assert.ok(abl[1].label.toLowerCase().includes("reactive"));
assert.ok(abl[2].label.toLowerCase().includes("advance"));
assert.ok(abl[3].label.toLowerCase().includes("100%"));
assert.ok(abl[4].label.toLowerCase().includes("30%"));
assert.ok(abl[5].label.toLowerCase().includes("recovery"));
// Missing controller → nulls
const ablMissing = ablationRows({ rows: [] });
assert.strictEqual(ablMissing.length, 7);
assert.ok(ablMissing.every(r => r.time_pct === null));
// null input
assert.strictEqual(ablationRows(null).length, 7);

// --- controllerComparisonRows
const ccr = controllerComparisonRows(mockWRabl, "peak");
// fixed is absent from mockWRabl rows, so only adaptive, full_no_coordination, full present
// adaptive, full_no_coordination, full → 3 rows (no "fixed" row since no fixed row in input)
assert.ok(ccr.length >= 2);
// Every row has a label
assert.ok(ccr.every(r => typeof r.label === "string" && r.label.length > 0));
// full row has correct ambulance time
const fullCcr = ccr.find(r => r.controller === "full");
assert.ok(fullCcr != null);
assert.strictEqual(fullCcr.amb_ctl_s, 548.5);
// missing scenario
assert.deepStrictEqual(controllerComparisonRows(mockWRabl, "offpeak"), []);
// null input
assert.deepStrictEqual(controllerComparisonRows(null, "peak"), []);

// Add fixed row for a fuller test
const mockWRfull = {
  rows: [
    { scenario: "peak", route: 1, controller: "fixed",  n: 10, time_pct: 0,     time_lo: 0,     time_hi: 0,    amb_time_fixed_s: 718.7, amb_time_ctl_s: 718.7, civ_pct: 0,    civ_fixed_s: 260.5, civ_ctl_s: 260.5 },
    { scenario: "peak", route: 1, controller: "adaptive",n: 9, time_pct: -4.3,  time_lo: -14.2, time_hi: 5.5,  amb_time_fixed_s: 723.7, amb_time_ctl_s: 684.2, civ_pct: 6.8,  civ_fixed_s: 249.9, civ_ctl_s: 265.9 },
    { scenario: "peak", route: 1, controller: "full_no_coordination", n: 10, time_pct: -11.2, time_lo: -17.8, time_hi: -4.7, amb_time_fixed_s: 718.7, amb_time_ctl_s: 632.1, civ_pct: -3.1, civ_fixed_s: 260.5, civ_ctl_s: 253.3 },
    { scenario: "peak", route: 1, controller: "full",   n: 10, time_pct: -22.7, time_lo: -29.9, time_hi: -15.5, amb_time_fixed_s: 718.7, amb_time_ctl_s: 548.5, civ_pct: -3.5, civ_fixed_s: 260.5, civ_ctl_s: 252.1 },
  ]
};
const ccrFull = controllerComparisonRows(mockWRfull, "peak");
assert.strictEqual(ccrFull.length, 4); // fixed, adaptive, full_no_coordination, full
assert.strictEqual(ccrFull[0].controller, "fixed");
assert.strictEqual(ccrFull[0].time_pct, null); // baseline has no % change
assert.strictEqual(ccrFull[0].amb_ctl_s, 718.7); // baseline ambulance time = fixed
assert.strictEqual(ccrFull[3].controller, "full");

// --- impactEstimate
const mockWRimp = {
  rows: [
    { scenario: "peak",    route: 1, controller: "full", n: 10,
      amb_time_fixed_s: 718.7, amb_time_ctl_s: 548.5, time_pct: -22.7, time_lo: -29.9, time_hi: -15.5,
      civ_fixed_s: 260.5, civ_ctl_s: 252.1, civ_pct: -3.5 },
    { scenario: "offpeak", route: 1, controller: "full", n: 10,
      amb_time_fixed_s: 671.8, amb_time_ctl_s: 565.0, time_pct: -15.9, time_lo: -20.3, time_hi: -11.5,
      civ_fixed_s: 148.4, civ_ctl_s: 144.6, civ_pct: -2.7 },
  ]
};
const imp = impactEstimate(mockWRimp, 100);
// peak saved_s = 718.7 - 548.5 = 170.2
assert.ok(Math.abs(imp.perScenario[1].saved_s - (718.7 - 548.5)) < 0.01);  // peak is index 1
assert.strictEqual(imp.perScenario[1].n, 10);
// CI: lo = -(time_hi/100)*fixed = -(-15.5/100)*718.7 ≈ 111.4
assert.ok(Math.abs(imp.perScenario[1].ci_lo_s - (15.5 / 100 * 718.7)) < 0.1);
// hours per year: peak saved = 170.2 s × 100 / 3600
assert.ok(Math.abs(imp.hoursPerYear.peak - (170.2 * 100 / 3600)) < 0.1);
// congested missing → NaN
assert.ok(Number.isNaN(imp.hoursPerYear.congested));
// 0 trips → 0 hours
const imp0 = impactEstimate(mockWRimp, 0);
assert.strictEqual(imp0.hoursPerYear.peak, 0);
// null input
const impNull = impactEstimate(null, 100);
assert.ok(impNull.perScenario.every(r => r.saved_s === null));
assert.ok(Number.isNaN(impNull.hoursPerYear.peak));

// --- recoveryStatsRows
const mockRecovery = {
  runs_processed: 5,
  overall: {
    recovery: { count: 22, mean_s: 5.7, median_s: 0.0, share_zero: 0.864 },
    hold:     { count: 22, mean_s: 26.2, median_s: 20.5, share_zero: 0.0 },
    incomplete_recovery_count: 3
  },
  per_agent: {
    "A04": {
      recovery: { count: 3, mean_s: 0.0, median_s: 0.0, share_zero: 1.0 },
      hold:     { count: 3, mean_s: 19.0, median_s: 19.0, share_zero: 0.0 },
      incomplete_recovery_count: 1
    },
    "A07": {
      recovery: { count: 9, mean_s: 13.9, median_s: 0.0, share_zero: 0.667 },
      hold:     { count: 9, mean_s: 36.3, median_s: 27.0, share_zero: 0.0 },
      incomplete_recovery_count: 2
    }
  }
};
const rst = recoveryStatsRows(mockRecovery);
// Overall + 2 agents = 3 rows
assert.strictEqual(rst.length, 3);
assert.strictEqual(rst[0].agent, "Overall");
assert.strictEqual(rst[0].recovery_count, 22);
assert.strictEqual(rst[0].recovery_share_zero, 0.864);
assert.strictEqual(rst[0].hold_mean_s, 26.2);
assert.strictEqual(rst[0].incomplete_recovery_count, 3);
// Agents sorted alphabetically: A04 then A07
assert.strictEqual(rst[1].agent, "A04");
assert.strictEqual(rst[2].agent, "A07");
assert.strictEqual(rst[2].recovery_mean_s, 13.9);
assert.strictEqual(rst[1].incomplete_recovery_count, 1);
assert.strictEqual(rst[2].incomplete_recovery_count, 2);
// null input
assert.deepStrictEqual(recoveryStatsRows(null), []);

console.log("logic tests passed");
