/* global L, groupReplays, frameAt, derive, lerp, pctText, whyText, eventStats, crossings, progressByFrame, nextCrossing, driverMessage, SCENARIO_LABEL, VARIANT_LABEL, ROUTE_LABEL */
const CFG = window.APP_CONFIG || {};
const API = (CFG.API_URL || "").replace(/\/$/, "");
const TIMEOUT = CFG.API_TIMEOUT_MS || 8000;
const $ = (sel, root = document) => root.querySelector(sel);
const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;" }[c]));

const SIGNAL_COLOR = { G: "#1f9d55", y: "#e0a800", r: "#d64545" };
const MODE_COLOR = { NORMAL: "#6b7280", EMERGENCY: "#7c3aed", RECOVERY: "#ea7c1a" };
const VEHICLE_COLOR = { car: "#64748b", motorcycle: "#0ea5e9", bus: "#f97316", auto: "#ca8a04" };

function setSource(kind) {
  const el = $("#source");
  const text = { api: "Data source: live API (Render)", fallback: "Data source: static copy (API unavailable)", static: "Data source: static files" }[kind];
  el.textContent = text;
  el.dataset.kind = kind;
}

async function fetchJSON(url, timeoutMs) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, { signal: controller.signal });
    if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`);
    return await response.json();
  } finally {
    clearTimeout(timer);
  }
}

async function loadData(apiPath, staticPath) {
  if (API) {
    try {
      const data = await fetchJSON(API + apiPath, TIMEOUT);
      setSource("api");
      return data;
    } catch (err) { /* fall through to the static copy */ }
  }
  const data = await fetchJSON(staticPath, 20000);
  setSource(API ? "fallback" : "static");
  return data;
}

/* ---------- Compare tab ---------- */
function makePanel(prefix) {
  const map = L.map(`${prefix}-map`, { preferCanvas: true, zoomSnap: 0.25 });
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19, attribution: "&copy; OpenStreetMap contributors"
  }).addTo(map);
  return { prefix, map, markers: {}, vehicles: L.layerGroup().addTo(map), amb: null, route: null, hospital: null, rep: null, info: null };
}

function setReplay(panel, rep) {
  panel.rep = rep;
  panel.info = derive(rep);
  Object.values(panel.markers).forEach(m => m.remove());
  panel.markers = {};
  panel.vehicles.clearLayers();
  [panel.amb, panel.route, panel.hospital].forEach(layer => layer && layer.remove());
  panel.amb = null;
  const header = rep.header || {};
  const route = (header.ambulance_route || []).map(p => [p[0], p[1]]);
  panel.cross = crossings(route, header.agents || []);
  panel.prog = progressByFrame(route, rep.frames);
  if (route.length) {
    panel.route = L.polyline(route, { color: "#2563eb", weight: 4, opacity: 0.55 }).addTo(panel.map);
    panel.hospital = L.marker(route[route.length - 1], {
      icon: L.divIcon({ className: "emoji-icon", html: "🏥", iconSize: [26, 26], iconAnchor: [13, 13] })
    }).addTo(panel.map).bindTooltip("Hospital");
    panel.map.fitBounds(panel.route.getBounds(), { padding: [24, 24] });
  } else {
    panel.map.setView([12.9774, 77.7305], 13);
  }
  for (const agent of header.agents || []) {
    panel.markers[agent.id] = L.circleMarker([agent.lat, agent.lon], {
      radius: 11, weight: 3, color: MODE_COLOR.NORMAL, fillColor: SIGNAL_COLOR.r, fillOpacity: 0.95
    }).addTo(panel.map).bindTooltip(agent.id);
  }
}

function renderPanel(panel, rel) {
  const frames = panel.rep.frames;
  const [i, frac] = frameAt(frames, panel.info.t0 + rel);
  const f = frames[i];
  const next = frames[i + 1];

  const modeChips = [];
  for (const [id, state] of Object.entries(f.agents || {})) {
    const marker = panel.markers[id];
    if (!marker) continue;
    const mode = state.mode || "NORMAL";
    marker.setStyle({
      color: MODE_COLOR[mode] || MODE_COLOR.NORMAL,
      weight: mode === "NORMAL" ? 2 : 5,
      fillColor: f.ambulance ? (SIGNAL_COLOR[state.signal] || "#9ca3af") : "#9ca3af"
    });
    marker.setTooltipContent(`${id} · ${mode} · signal ${f.ambulance ? (state.signal ?? "?") : "n/a"}`);
    if (mode !== "NORMAL") modeChips.push(`<span class="chip" style="--c:${MODE_COLOR[mode]}">${esc(id)} ${esc(mode.toLowerCase())}</span>`);
  }

  panel.vehicles.clearLayers();
  for (const v of f.vehicles || []) {
    L.circleMarker([v[0], v[1]], {
      radius: 3, stroke: false, fillColor: VEHICLE_COLOR[v[2]] || "#64748b", fillOpacity: 0.8
    }).addTo(panel.vehicles);
  }

  let status = "Dispatching";
  if (f.ambulance) {
    let { lat, lon } = f.ambulance;
    if (next && next.ambulance) { lat = lerp(lat, next.ambulance.lat, frac); lon = lerp(lon, next.ambulance.lon, frac); }
    if (!panel.amb) {
      panel.amb = L.marker([lat, lon], {
        zIndexOffset: 1000,
        icon: L.divIcon({ className: "emoji-icon amb", html: "🚑", iconSize: [30, 30], iconAnchor: [15, 15] })
      }).addTo(panel.map);
    } else {
      panel.amb.setLatLng([lat, lon]);
    }
    status = f.ambulance.stopped ? "Stopped" : `Moving ${(Math.max(0, f.ambulance.speed || 0) * 3.6).toFixed(0)} km/h`;
  } else if (panel.amb) {
    panel.amb.remove();
    panel.amb = null;
    status = "Arrived";
  } else if (rel > 5) {
    status = "Arrived";
  }

  const m = f.metrics || {};
  $(`#${panel.prefix}-stats`).innerHTML =
    `<div><span>Time</span><b>${rel.toFixed(0)} s</b></div>` +
    `<div><span>Ambulance</span><b>${esc(status)}</b></div>` +
    `<div><span>Stops so far</span><b>${m.ambulance_stops ?? 0}</b></div>` +
    `<div><span>Red lights run</span><b>${m.red_entries ?? 0}</b></div>`;
  $(`#${panel.prefix}-modes`).innerHTML = modeChips.join("") || '<span class="muted">All junctions in normal mode</span>';

  const events = (panel.rep.events || []).filter(e => e.t - panel.info.t0 <= rel).slice(-5).reverse();
  $(`#${panel.prefix}-events`).innerHTML = events.length
    ? events.map(e => `<li title="${esc(e.reason)}"><span class="muted">+${(e.t - panel.info.t0).toFixed(0)} s</span> <b>${esc(e.agent)}</b> ${esc(e.from_mode)} → ${esc(e.to_mode)}<br><span class="muted">Why: ${esc(whyText(e.reason))}</span></li>`).join("")
    : '<li class="muted">No signal preemption events yet</li>';

  const driver = $(`#${panel.prefix}-driver`);
  if (panel.prefix === "fixed") {
    driver.className = "driver idle";
    driver.textContent = "Driver view: fixed-time signals give no advance clearance, so the ambulance waits at red.";
  } else {
    const idx = panel.prog ? panel.prog[i] : null;
    let message = { level: "idle", text: "Driver view: waiting for dispatch" };
    if (f.ambulance && idx != null) {
      const crossing = nextCrossing(panel.cross, idx);
      if (!crossing) message = { level: "ok", text: "Driver view: no more controlled junctions, destination ahead" };
      else {
        const eta = f.ambulance.eta_to_next_agent_s;
        message = driverMessage(crossing.agent, (f.agents || {})[crossing.agent], eta);
        message.text = "Driver view: " + message.text;
      }
    } else if (!f.ambulance && rel > 5) {
      message = { level: "ok", text: "Driver view: arrived at the hospital" };
    }
    driver.className = "driver " + message.level;
    driver.textContent = message.text;
  }
}

const player = { panels: {}, tRel: 0, max: 0, speed: 2, timer: null, groups: [] };

function updatePlayer() {
  $("#slider").value = player.tRel;
  $("#clock").textContent = `${player.tRel.toFixed(0)} / ${player.max.toFixed(0)} s`;
  renderPanel(player.panels.fixed, player.tRel);
  renderPanel(player.panels.full, player.tRel);
}

function pause() {
  clearInterval(player.timer);
  player.timer = null;
  $("#play").textContent = "▶ Play";
}

function play() {
  if (player.tRel >= player.max) player.tRel = 0;
  $("#play").textContent = "⏸ Pause";
  player.timer = setInterval(() => {
    player.tRel = Math.min(player.max, player.tRel + 0.1 * player.speed);
    updatePlayer();
    if (player.tRel >= player.max) pause();
  }, 100);
}

function showBanner() {
  const a = player.panels.fixed.info, b = player.panels.full.info;
  const el = $("#banner");
  if (a.trip == null || b.trip == null) { el.hidden = true; return; }
  const change = 100 * (b.trip - a.trip) / a.trip;
  const stops = x => (x == null ? "?" : x);
  el.hidden = false;
  el.innerHTML = `<b>This run</b> (one seed): fixed signals ${a.trip.toFixed(0)} s with ${stops(a.stops)} stops → green corridor ${b.trip.toFixed(0)} s with ${stops(b.stops)} stops ` +
    `(<b>${pctText(change)}</b> trip time). Averages over 10 seeds are on the Results tab.`;
}

function showReport() {
  const a = player.panels.fixed.info, b = player.panels.full.info;
  const es = eventStats(player.panels.full.rep.events);
  const el = $("#report");
  const n0 = v => (v == null ? "n/a" : Number(v).toFixed(0));
  const n1 = v => (v == null ? "n/a" : Number(v).toFixed(1));
  const saved = a.trip != null && b.trip != null ? `${(a.trip - b.trip).toFixed(0)} s (${pctText(100 * (b.trip - a.trip) / a.trip)})` : "n/a";
  const rows = [
    ["Ambulance trip time (s)", n0(a.trip), n0(b.trip), `saved ${saved}`],
    ["Stops at signals", n0(a.stops), n0(b.stops), a.stops != null && b.stops != null ? `${a.stops - b.stops} avoided` : ""],
    ["Red lights run", n0(a.redEntries), n0(b.redEntries), "must be 0"],
    ["Junctions pre-cleared", "none", n0(es.junctions), ""],
    ["Average time a junction was held (s)", "n/a", n1(es.meanHold), "emergency mode"],
    ["Average recovery time (s)", "n/a", n1(es.meanRecovery), "back to normal plan"]
  ];
  if (a.civilianLoss != null && b.civilianLoss != null) {
    rows.push(["Other traffic: mean time lost (s)", n0(a.civilianLoss), n0(b.civilianLoss), "delay to other vehicles"]);
  }
  el.hidden = false;
  el.innerHTML = '<h3>Trip report (this replay)</h3><table><thead><tr><th></th><th>Fixed signals</th><th>Green corridor</th><th></th></tr></thead><tbody>' +
    rows.map(r => `<tr><td>${esc(r[0])}</td><td>${esc(r[1])}</td><td><b>${esc(r[2])}</b></td><td class="muted">${esc(r[3])}</td></tr>`).join("") +
    '</tbody></table><p class="note">One seed only. Delay to other traffic, averaged over 10 seeds, is on the Results tab.</p>';
}

async function loadGroup(group) {
  pause();
  $("#compare-msg").textContent = "Loading replays…";
  try {
    const [fixed, full] = await Promise.all([
      loadData(`/api/replays/${group.fixed}`, `data/replays/${group.fixed}.json`),
      loadData(`/api/replays/${group.full}`, `data/replays/${group.full}.json`)
    ]);
    setReplay(player.panels.fixed, fixed);
    setReplay(player.panels.full, full);
    player.max = Math.max(player.panels.fixed.info.duration, player.panels.full.info.duration);
    player.tRel = 0;
    $("#slider").max = player.max;
    $("#compare-msg").textContent = "";
    showBanner();
    showReport();
    updatePlayer();
    Object.values(player.panels).forEach(p => p.map.invalidateSize());
  } catch (err) {
    $("#compare-msg").textContent = "Could not load this replay: " + err.message;
  }
}

async function initCompare() {
  player.panels.fixed = makePanel("fixed");
  player.panels.full = makePanel("full");
  player.panels.fixed.map.setView([12.9774, 77.7305], 13);
  player.panels.full.map.setView([12.9774, 77.7305], 13);
  $("#compare-msg").textContent = API ? "Connecting to the server (it may take up to a minute to wake up)…" : "Loading…";
  try {
    const list = await loadData("/api/replays", "data/replays/list.json");
    player.groups = groupReplays(list);
    if (!player.groups.length) throw new Error("no paired replays found");
    const select = $("#scenario");
    select.innerHTML = player.groups.map((g, i) =>
      `<option value="${i}">${esc(SCENARIO_LABEL[g.scenario] || g.scenario)} · route ${g.route} · seed ${g.seed}</option>`).join("");
    select.onchange = () => loadGroup(player.groups[+select.value]);
    await loadGroup(player.groups[0]);
  } catch (err) {
    $("#compare-msg").textContent = "Could not load replays: " + err.message;
  }
  $("#play").onclick = () => (player.timer ? pause() : play());
  $("#slider").oninput = e => { player.tRel = +e.target.value; if (player.panels.fixed.rep) updatePlayer(); };
  $("#speed").onchange = e => { player.speed = +e.target.value; };
}

/* ---------- Results tab ---------- */
function barCell(row) {
  const scale = 60;
  const clamp = v => Math.max(0, Math.min(100, (Math.abs(v) / scale) * 100));
  const good = row.time_pct <= 0;
  const left = Math.min(clamp(row.time_lo), clamp(row.time_hi));
  const width = Math.abs(clamp(row.time_hi) - clamp(row.time_lo));
  return `<div class="bar"><i class="${good ? "good" : "bad"}" style="width:${clamp(row.time_pct)}%"></i>` +
    `<u style="left:${left}%;width:${Math.max(width, 0.6)}%"></u></div>`;
}

function renderResults(data) {
  const full1 = data.rows.filter(r => r.controller === "full" && r.route === 1);
  const order = ["offpeak", "peak", "congested"];
  full1.sort((a, b) => order.indexOf(a.scenario) - order.indexOf(b.scenario));
  $("#cards").innerHTML = full1.map(r => `
    <div class="card">
      <h3>${esc(SCENARIO_LABEL[r.scenario] || r.scenario)}</h3>
      <div class="big">${pctText(r.time_pct)}</div>
      <p class="muted">ambulance travel time vs fixed signals<br>95% CI ${r.time_lo.toFixed(1)}% to ${r.time_hi.toFixed(1)}% · ${r.n} seeds</p>
      <p>Stops per trip: <b>${r.stops_fixed.toFixed(1)} → ${r.stops_ctl.toFixed(1)}</b><br>
         Other traffic delay: <b>${pctText(r.civ_pct)}</b> (${r.civ_fixed_s.toFixed(0)} → ${r.civ_ctl_s.toFixed(0)} s)</p>
    </div>`).join("");

  const rows = data.rows.slice().sort((a, b) =>
    order.indexOf(a.scenario) - order.indexOf(b.scenario) || a.route - b.route || a.controller.localeCompare(b.controller));
  $("#results-body").innerHTML = rows.map(r => `
    <tr>
      <td>${esc(SCENARIO_LABEL[r.scenario] || r.scenario)}</td>
      <td>${r.route}</td>
      <td>${esc(VARIANT_LABEL[r.controller] || r.controller)}</td>
      <td>${r.n}</td>
      <td>${r.amb_time_fixed_s.toFixed(0)} → ${r.amb_time_ctl_s.toFixed(0)} s<br><span class="muted">median ${r.amb_time_fixed_median_s.toFixed(0)} → ${r.amb_time_ctl_median_s.toFixed(0)} s</span></td>
      <td class="barcell">${barCell(r)}<span>${pctText(r.time_pct)}<br><span class="muted">[${r.time_lo.toFixed(1)}, ${r.time_hi.toFixed(1)}]</span></span></td>
      <td>${r.stops_fixed.toFixed(1)} → ${r.stops_ctl.toFixed(1)}</td>
      <td>${pctText(r.civ_pct)}</td>
    </tr>`).join("");
  $("#results-meta").textContent =
    `Evaluation seeds ${data.evaluation_seeds}, ${data.runs_used} simulation runs, built ${data.generated}. ` +
    `Times the ambulance entered a junction on red across all evaluation runs: ${data.red_entries_total}.`;
}

async function initResults() {
  try {
    renderResults(await loadData("/api/results", "data/web_results.json"));
  } catch (err) {
    $("#results-meta").textContent = "Could not load results: " + err.message;
  }
}

/* ---------- Tabs ---------- */
function initTabs() {
  document.querySelectorAll("nav button").forEach(btn => {
    btn.onclick = () => {
      document.querySelectorAll("nav button").forEach(b => b.classList.toggle("on", b === btn));
      document.querySelectorAll("main > section").forEach(s => { s.hidden = s.id !== btn.dataset.tab; });
      if (btn.dataset.tab === "compare") Object.values(player.panels).forEach(p => p.map.invalidateSize());
      else pause();
    };
  });
}

window.addEventListener("DOMContentLoaded", () => { initTabs(); initCompare(); initResults(); });
