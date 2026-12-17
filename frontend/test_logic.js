const assert = require("assert");
const { groupReplays, frameAt, derive, pctText, whyText, eventStats, crossings, progressByFrame, nextCrossing, driverMessage } = require("./logic.js");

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
console.log("logic tests passed");
