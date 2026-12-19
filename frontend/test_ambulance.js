const assert = require("assert");
const { bearingDeg, updateAmbulance, resetAmbulance } = require("./ambulance.js");
const near = (a, b, t = 1) => assert.ok(Math.abs(a - b) <= t, `${a} vs ${b}`);
near(bearingDeg(12, 77, 12.001, 77), 0);        // north
near(bearingDeg(12, 77, 12, 77.001), 90);       // east
near(bearingDeg(12, 77, 11.999, 77), 180);      // south
near(bearingDeg(12, 77, 12, 76.999), 270);      // west
near(bearingDeg(12.99, 77.74, 12.98, 77.73), 225, 3); // south-west, like the real route

// marker logic with a fake Leaflet
const created = [];
global.L = {
  divIcon: o => o,
  marker: (ll, o) => { const el = { style: {}, classes: new Set(), querySelector: () => el.arrow, classList: { toggle: (c, on) => on ? el.classes.add(c) : el.classes.delete(c) }, arrow: { style: {} } };
    const m = { ll, el, setLatLng(v) { this.ll = v; }, addTo() { return this; }, getElement() { return el; }, remove() { m.removed = true; } }; created.push(m); return m; }
};
const panel = { map: {} };
updateAmbulance(panel, 12.99, 77.74, 12.98, 77.73, false);
assert.strictEqual(created.length, 1);
near(parseFloat(panel.amb.el.arrow.style.transform.match(/-?\d+/)[0]), 225, 3);
updateAmbulance(panel, 12.98, 77.73, 12.98, 77.73, true);        // stopped: heading kept
near(parseFloat(panel.amb.el.arrow.style.transform.match(/-?\d+/)[0]), 225, 3);
assert.ok(panel.amb.el.classes.has("stopped"));
updateAmbulance(panel, 12.98, 77.73, null, null, false);          // no next frame: heading kept, marker reused
assert.strictEqual(created.length, 1);
resetAmbulance(panel);
assert.strictEqual(panel.amb, null);
console.log("ambulance tests passed");
