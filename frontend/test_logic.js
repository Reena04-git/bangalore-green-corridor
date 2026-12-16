const assert = require("assert");
const { groupReplays, frameAt, derive, pctText } = require("./logic.js");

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
console.log("logic tests passed");
