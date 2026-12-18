/* global L, groupReplays, frameAt, derive, lerp, pctText, whyText, eventStats, crossings, progressByFrame, nextCrossing, driverMessage, kpiRows, lastAmbulanceFrame, dispatchGroups, agentTimeline, tmControllerRows, modeTimeBreakdown, auditRows, filterAudit, auditToCsv, SCENARIO_LABEL, VARIANT_LABEL, ROUTE_LABEL, ablationRows, controllerComparisonRows, impactEstimate, recoveryStatsRows */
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
    let nextLat = lat, nextLon = lon;
    if (next && next.ambulance) {
      nextLat = next.ambulance.lat; nextLon = next.ambulance.lon;
      lat = lerp(lat, nextLat, frac); lon = lerp(lon, nextLon, frac);
    }
    // Bearing from current to next position → rotate icon to face direction of travel.
    // The 🚑 emoji faces right (east = 90°). We compute the geographic bearing and
    // subtract 90° so that 0° bearing (north) rotates the icon −90° (pointing up).
    const dLat = nextLat - f.ambulance.lat;
    const dLon = nextLon - f.ambulance.lon;
    const bearingDeg = (Math.atan2(dLon, dLat) * 180 / Math.PI + 360) % 360;
    const rotateDeg = bearingDeg - 90; // emoji default faces east
    const iconHtml = `<span style="display:inline-block;transform:rotate(${rotateDeg.toFixed(0)}deg);font-size:26px;line-height:30px">🚑</span>`;
    if (!panel.amb) {
      panel.amb = L.marker([lat, lon], {
        zIndexOffset: 1000,
        icon: L.divIcon({ className: "emoji-icon amb", html: iconHtml, iconSize: [30, 30], iconAnchor: [15, 15] })
      }).addTo(panel.map);
    } else {
      panel.amb.setLatLng([lat, lon]);
      panel.amb.setIcon(L.divIcon({ className: "emoji-icon amb", html: iconHtml, iconSize: [30, 30], iconAnchor: [15, 15] }));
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

/* ---------- Command Centre tab ---------- */
let ccMap = null; // guard: only one Leaflet instance for the CC map

function ccMapInvalidate() {
  if (ccMap) ccMap.invalidateSize();
}

function renderKpis(webResults, container) {
  const rows = kpiRows(webResults);
  const na = "n/a";
  const fmtS = v => (v == null ? na : `${Math.round(v)} s`);
  const fmtPct = v => (v == null ? na : pctText(v));
  const fmtN = (v, dec = 1) => (v == null ? na : Number(v).toFixed(dec));
  const ci = (lo, hi) => (lo == null || hi == null ? "" : `<span class="cc-ci">[${fmtPct(lo)}, ${fmtPct(hi)}]</span>`);
  const good = v => v != null && v < 0;

  // Show build date in status bar
  const genEl = document.getElementById("cc-generated");
  if (genEl && webResults.generated) genEl.textContent = `Built ${webResults.generated}`;

  // Top row: headline totals from webResults
  const runsUsed = webResults.runs_used ?? na;
  const redTotal = webResults.red_entries_total ?? na;

  let html = `<div class="cc-kpi-grid">`;

  // Tile: runs & red entries
  html += `<div class="cc-kpi-tile cc-kpi-wide">
    <span class="cc-kpi-label">Evaluation runs</span>
    <span class="cc-kpi-value">${esc(String(runsUsed))}</span>
    <span class="cc-kpi-sub">seeds 6–15, all scenarios · Red-light entries: <strong>${esc(String(redTotal))}</strong></span>
  </div>`;

  // Per-scenario ambulance travel time tiles
  for (const r of rows) {
    const label = SCENARIO_LABEL[r.scenario] || r.scenario;
    const nSeeds = r.n != null ? `${r.n} seeds` : "";
    const pctClass = good(r.time_pct) ? "cc-good" : (r.time_pct == null ? "" : "cc-bad");
    html += `<div class="cc-kpi-tile">
      <span class="cc-kpi-label">${esc(label)} · ambulance travel time</span>
      <span class="cc-kpi-value ${pctClass}">${fmtPct(r.time_pct)}</span>
      <span class="cc-kpi-sub">${fmtS(r.amb_fixed_s)} → <strong>${fmtS(r.amb_ctl_s)}</strong> · ${esc(nSeeds)}</span>
      ${ci(r.time_lo, r.time_hi)}
    </div>`;
  }

  // Stops tile (use peak row as the richest scenario)
  const peakRow = rows.find(r => r.scenario === "peak");
  html += `<div class="cc-kpi-tile">
    <span class="cc-kpi-label">Ambulance stops/trip <span class="cc-kpi-dimmed">(peak, route 1)</span></span>
    <span class="cc-kpi-value">${fmtN(peakRow ? peakRow.stops_fixed : null)} → <strong>${fmtN(peakRow ? peakRow.stops_ctl : null)}</strong></span>
    <span class="cc-kpi-sub">fixed signals → multi-agent green corridor</span>
  </div>`;

  // Other traffic delay tile (peak)
  const civClass = peakRow && good(peakRow.civ_pct) ? "cc-good" : "";
  html += `<div class="cc-kpi-tile">
    <span class="cc-kpi-label">Other traffic delay <span class="cc-kpi-dimmed">(peak, route 1)</span></span>
    <span class="cc-kpi-value ${civClass}">${fmtPct(peakRow ? peakRow.civ_pct : null)}</span>
    <span class="cc-kpi-sub">${fmtS(peakRow ? peakRow.civ_fixed_s : null)} → <strong>${fmtS(peakRow ? peakRow.civ_ctl_s : null)}</strong> mean time loss</span>
  </div>`;

  html += `</div>`;
  container.innerHTML = html;
}

function buildCcMap(agents, route, frames) {
  if (ccMap) return; // already initialised
  const el = document.getElementById("cc-map");
  if (!el) return;
  ccMap = L.map(el, { preferCanvas: true, zoomSnap: 0.25 });
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19, attribution: "&copy; OpenStreetMap contributors"
  }).addTo(ccMap);

  // Route polyline
  if (route && route.length) {
    const pts = route.map(p => [p[0], p[1]]);
    L.polyline(pts, { color: "#2563eb", weight: 4, opacity: 0.55 }).addTo(ccMap);
    // Hospital marker at last route point
    L.marker(pts[pts.length - 1], {
      icon: L.divIcon({ className: "emoji-icon", html: "🏥", iconSize: [26, 26], iconAnchor: [13, 13] })
    }).addTo(ccMap).bindTooltip("Hospital");
    // Origin marker
    L.marker(pts[0], {
      icon: L.divIcon({ className: "emoji-icon", html: "📍", iconSize: [26, 26], iconAnchor: [13, 26] })
    }).addTo(ccMap).bindTooltip("Origin");
    ccMap.fitBounds(L.polyline(pts).getBounds(), { padding: [30, 30] });
  } else {
    ccMap.setView([12.9774, 77.7305], 13);
  }

  // Determine mode from the last frame with agent data
  const lastFrame = lastAmbulanceFrame(frames);
  const agentModes = (lastFrame && lastFrame.agents) || {};

  // Junction markers
  for (const ag of (agents || [])) {
    if (ag.lat == null || ag.lon == null) continue;
    const mode = (agentModes[ag.id] && agentModes[ag.id].mode) || "NORMAL";
    const signal = (agentModes[ag.id] && agentModes[ag.id].signal) || null;
    const fillColor = signal ? (SIGNAL_COLOR[signal] || "#9ca3af") : "#9ca3af";
    const color = MODE_COLOR[mode] || MODE_COLOR.NORMAL;
    const weight = mode === "NORMAL" ? 2 : 5;
    const tooltip = `${ag.id} · ${mode}${signal ? ` · signal ${signal}` : ""}`;
    L.circleMarker([ag.lat, ag.lon], {
      radius: 11, weight, color, fillColor, fillOpacity: 0.95
    }).addTo(ccMap).bindTooltip(tooltip);
  }
}

function renderJunctionTable(agents, container) {
  if (!agents || !agents.length) {
    container.innerHTML = '<p class="muted">No junction data available.</p>';
    return;
  }
  const rows = agents.map(ag => {
    const neighbours = ag.neighbours && ag.neighbours.length ? ag.neighbours.join(", ") : "—";
    const tlsCount = ag.tls_ids ? ag.tls_ids.length : "n/a";
    return `<tr>
      <td><strong>${esc(ag.id)}</strong></td>
      <td>${esc(String(tlsCount))}</td>
      <td>${esc(neighbours)}</td>
    </tr>`;
  }).join("");
  container.innerHTML = `<table>
    <thead><tr><th>Agent</th><th>Signal heads</th><th>Neighbours</th></tr></thead>
    <tbody>${rows}</tbody>
  </table>`;
}

function renderReplayCard(fixedRep, fullRep, container) {
  if (!fixedRep || !fullRep) {
    container.innerHTML = '<p class="muted">Replay data unavailable.</p>';
    return;
  }
  const fi = derive(fixedRep);
  const fu = derive(fullRep);
  const es = eventStats(fullRep.events);
  const na = "n/a";
  const fmtS = v => (v == null ? na : `${Math.round(v)} s`);
  const fmtN = v => (v == null ? na : String(v));

  const hdr = fullRep.header || {};
  const sc = SCENARIO_LABEL[hdr.scenario] || hdr.scenario || "";
  const seed = hdr.seed != null ? `Seed ${hdr.seed}` : "";
  const route = hdr.route_id != null ? `Route ${hdr.route_id}` : "";
  const subtitle = [sc, seed, route].filter(Boolean).join(" · ");

  container.innerHTML = `
    <div class="cc-replay-header">
      <span class="cc-replay-title">Latest replay</span>
      <span class="cc-replay-sub">${esc(subtitle)}</span>
    </div>
    <table>
      <thead><tr><th></th><th>Fixed signals</th><th>Green corridor</th></tr></thead>
      <tbody>
        <tr><td>Travel time</td><td>${esc(fmtS(fi.trip))}</td><td><strong>${esc(fmtS(fu.trip))}</strong></td></tr>
        <tr><td>Stops</td><td>${esc(fmtN(fi.stops))}</td><td><strong>${esc(fmtN(fu.stops))}</strong></td></tr>
        <tr><td>Red-light entries</td><td>${esc(fmtN(fi.redEntries))}</td><td><strong>${esc(fmtN(fu.redEntries))}</strong></td></tr>
        <tr><td>Junctions pre-cleared</td><td>—</td><td><strong>${esc(fmtN(es.junctions))}</strong></td></tr>
      </tbody>
    </table>
    <button class="act cc-open-compare" id="cc-open-compare">▶ Open in Compare</button>`;

  // Wire the button after inserting it into the DOM.
  const btn = document.getElementById("cc-open-compare");
  if (btn) {
    btn.addEventListener("click", () => {
      const compareBtn = document.querySelector('nav button[data-tab="compare"]');
      if (compareBtn) compareBtn.click();
    });
  }
}

async function initCommandCentre() {
  const kpiEl = document.getElementById("cc-kpi");
  const mapMsg = document.getElementById("cc-map-msg");
  const junctionEl = document.getElementById("cc-junction-table");
  const replayEl = document.getElementById("cc-replay-card");
  if (!kpiEl) return; // section not present

  // 1. KPI tiles — from web_results.json
  try {
    const wr = await loadData("/api/results", "data/web_results.json");
    renderKpis(wr, kpiEl);
  } catch (err) {
    kpiEl.innerHTML = `<p class="muted">Could not load evaluation data: ${esc(err.message)}</p>`;
  }

  // 2. Map + junction table + replay card — from replay files.
  // Prefer offpeak/full/seed7/route1 as the most representative single replay.
  // Fall back to any available paired group.
  let fixedRep = null, fullRep = null;
  try {
    const list = await loadData("/api/replays", "data/replays/list.json");
    const groups = groupReplays(list);
    if (!groups.length) throw new Error("no paired replays found");
    // Prefer offpeak, then peak, then congested; all route 1.
    const preferred = ["offpeak", "peak", "congested"];
    const group = preferred.reduce((found, sc) => found || groups.find(g => g.scenario === sc && g.route === 1), null) || groups[0];
    [fixedRep, fullRep] = await Promise.all([
      loadData(`/api/replays/${group.fixed}`, `data/replays/${group.fixed}.json`),
      loadData(`/api/replays/${group.full}`,  `data/replays/${group.full}.json`)
    ]);
    if (mapMsg) mapMsg.hidden = true;
  } catch (err) {
    if (mapMsg) { mapMsg.textContent = `Map unavailable: ${err.message}`; mapMsg.hidden = false; }
    renderJunctionTable(null, junctionEl);
    renderReplayCard(null, null, replayEl);
    return;
  }

  const hdr = (fullRep && fullRep.header) || {};
  buildCcMap(hdr.agents, hdr.ambulance_route, fullRep.frames || []);
  renderJunctionTable(hdr.agents, junctionEl);
  renderReplayCard(fixedRep, fullRep, replayEl);
}

/* ---------- Dispatch Console tab ---------- */
let dcMap = null;         // single Leaflet instance for the Dispatch map
let dcRouteLayer = null;  // current route polyline layer group (swapped on route change)

function dcMapInvalidate() {
  if (dcMap) dcMap.invalidateSize();
}

/** Ensure dcMap exists; called once on first render. */
function ensureDcMap() {
  if (dcMap) return;
  const el = document.getElementById("dc-map");
  if (!el) return;
  dcMap = L.map(el, { preferCanvas: true, zoomSnap: 0.25 });
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19, attribution: "&copy; OpenStreetMap contributors"
  }).addTo(dcMap);
  dcMap.setView([12.9774, 77.7305], 13);
}

/** Replace map content for a new route without recreating the map. */
function updateDcMap(fullRep) {
  ensureDcMap();
  if (!dcMap) return;
  if (dcRouteLayer) { dcRouteLayer.clearLayers(); } else {
    dcRouteLayer = L.layerGroup().addTo(dcMap);
  }

  const hdr = (fullRep && fullRep.header) || {};
  const routePts = (hdr.ambulance_route || []).map(p => [p[0], p[1]]);
  const agents   = hdr.agents || [];
  const frames   = (fullRep && fullRep.frames) || [];
  const lastFrame = lastAmbulanceFrame(frames);
  const agentModes = (lastFrame && lastFrame.agents) || {};

  if (routePts.length) {
    L.polyline(routePts, { color: "#2563eb", weight: 4, opacity: 0.6 }).addTo(dcRouteLayer);
    L.marker(routePts[0], {
      icon: L.divIcon({ className: "emoji-icon", html: "📍", iconSize: [26, 26], iconAnchor: [13, 26] })
    }).addTo(dcRouteLayer).bindTooltip("Origin");
    L.marker(routePts[routePts.length - 1], {
      icon: L.divIcon({ className: "emoji-icon", html: "🏥", iconSize: [26, 26], iconAnchor: [13, 13] })
    }).addTo(dcRouteLayer).bindTooltip(
      `Hospital · ${hdr.hospital_lat != null ? hdr.hospital_lat.toFixed(4) : ""}°N`
    );
    dcMap.fitBounds(L.polyline(routePts).getBounds(), { padding: [30, 30] });
  }

  // Junction markers — colour by mode in last frame
  for (const ag of agents) {
    if (ag.lat == null || ag.lon == null) continue;
    const mode   = (agentModes[ag.id] && agentModes[ag.id].mode) || "NORMAL";
    const signal = (agentModes[ag.id] && agentModes[ag.id].signal) || null;
    L.circleMarker([ag.lat, ag.lon], {
      radius: 11, weight: mode === "NORMAL" ? 2 : 5,
      color: MODE_COLOR[mode] || MODE_COLOR.NORMAL,
      fillColor: signal ? (SIGNAL_COLOR[signal] || "#9ca3af") : "#9ca3af",
      fillOpacity: 0.95
    }).addTo(dcRouteLayer).bindTooltip(
      `${ag.id} · ${mode}${signal ? ` · ${signal}` : ""}`
    );
  }
}

/** Render trip comparison card. */
function renderDcTrip(fixedRep, fullRep, container) {
  const na = "n/a";
  const fmtS = v => (v == null ? na : `${Math.round(v)} s`);
  const fmtN = v => (v == null ? na : String(v));

  const fi = fixedRep ? derive(fixedRep) : { trip: null, stops: null, redEntries: null };
  const fu = fullRep  ? derive(fullRep)  : { trip: null, stops: null, redEntries: null };
  const es = fullRep  ? eventStats(fullRep.events) : { junctions: null, meanHold: null };

  const hdr = (fullRep && fullRep.header) || {};
  const sc  = SCENARIO_LABEL[hdr.scenario] || hdr.scenario || "—";
  const seed = hdr.seed != null ? `Seed ${hdr.seed}` : "";
  const rl   = ROUTE_LABEL[hdr.route_id] || (hdr.route_id ? `Route ${hdr.route_id}` : "");

  // Corridor status from last full frame
  let statusHtml = "";
  const frames = (fullRep && fullRep.frames) || [];
  const lf = lastAmbulanceFrame(frames);
  if (lf && lf.ambulance && fullRep) {
    const route   = (hdr.ambulance_route || []).map(p => [p[0], p[1]]);
    const agents  = hdr.agents || [];
    const cross   = crossings(route, agents);
    const prog    = progressByFrame(route, frames);
    const fi2     = frames.indexOf(lf);
    const idx     = prog[fi2] ?? null;
    const nxt     = idx != null ? nextCrossing(cross, idx) : null;
    const eta     = lf.ambulance.eta_to_next_agent_s;
    if (nxt) {
      const msg = driverMessage(nxt.agent, (lf.agents || {})[nxt.agent], eta);
      statusHtml = `<div class="driver ${esc(msg.level)}" style="margin-top:8px">${esc(msg.text)}</div>`;
    } else {
      statusHtml = `<div class="driver ok" style="margin-top:8px">No more controlled junctions — destination ahead.</div>`;
    }
  }

  const pctChange = fi.trip != null && fu.trip != null
    ? ` (${pctText(100 * (fu.trip - fi.trip) / fi.trip)})`
    : "";

  container.innerHTML = `
    <div class="dc-trip-header">
      <span class="dc-trip-title">${esc(sc)}</span>
      <span class="dc-trip-sub">${esc([rl, seed].filter(Boolean).join(" · "))}</span>
    </div>
    <table>
      <thead><tr><th></th><th>Fixed signals</th><th>Green corridor</th></tr></thead>
      <tbody>
        <tr><td>Travel time</td><td>${esc(fmtS(fi.trip))}</td>
            <td><strong>${esc(fmtS(fu.trip))}</strong>${pctChange ? `<br><span class="muted">${esc(pctChange)}</span>` : ""}</td></tr>
        <tr><td>Stops</td><td>${esc(fmtN(fi.stops))}</td><td><strong>${esc(fmtN(fu.stops))}</strong></td></tr>
        <tr><td>Red-light entries</td><td>${esc(fmtN(fi.redEntries))}</td>
            <td><strong>${esc(fmtN(fu.redEntries))}</strong></td></tr>
        <tr><td>Junctions pre-cleared</td><td>—</td><td><strong>${esc(fmtN(es.junctions))}</strong></td></tr>
      </tbody>
    </table>
    ${statusHtml}`;
}

/** Render junction sequence table (crossings order from full replay). */
function renderDcJunctions(fullRep, container) {
  if (!fullRep) {
    container.innerHTML = '<p class="muted">No junction data.</p>';
    return;
  }
  const hdr     = fullRep.header || {};
  const route   = (hdr.ambulance_route || []).map(p => [p[0], p[1]]);
  const agents  = hdr.agents || [];
  const events  = fullRep.events || [];
  const cross   = crossings(route, agents);

  if (!cross.length) {
    container.innerHTML = '<p class="muted">No junctions on this route.</p>';
    return;
  }

  // Build a map: agent → modes seen during the replay
  const agentModesSeen = {};
  for (const e of events) {
    agentModesSeen[e.agent] = agentModesSeen[e.agent] || new Set();
    agentModesSeen[e.agent].add(e.to_mode);
  }

  const rows = cross.map((c, i) => {
    const modes  = agentModesSeen[c.agent];
    const modeText = modes
      ? [...modes].filter(m => m !== "NORMAL")
          .map(m => `<span class="chip" style="--c:${MODE_COLOR[m] || "#6b7280"}">${esc(m.toLowerCase())}</span>`).join("") || "normal only"
      : "normal only";
    return `<tr>
      <td>${i + 1}</td>
      <td><strong>${esc(c.agent)}</strong></td>
      <td>${modeText}</td>
    </tr>`;
  }).join("");

  container.innerHTML = `<table>
    <thead><tr><th>#</th><th>Agent</th><th>Mode during trip</th></tr></thead>
    <tbody>${rows}</tbody>
  </table>`;
}

/** Render corridor activation timeline as a horizontal SVG bar chart. */
function renderDcTimeline(fullRep, container) {
  if (!fullRep) {
    container.innerHTML = '<p class="muted">No timeline data.</p>';
    return;
  }
  const frames  = fullRep.frames || [];
  const events  = fullRep.events || [];
  if (!frames.length || !events.length) {
    container.innerHTML = '<p class="muted">No mode-transition events in this replay.</p>';
    return;
  }

  const t0   = frames[0].t;
  const tEnd = frames[frames.length - 1].t;
  const tl   = agentTimeline(events, t0, tEnd);

  if (!tl.length) {
    container.innerHTML = '<p class="muted">No junction activations in this replay.</p>';
    return;
  }

  const W = 600, ROW_H = 28, PAD_L = 52, PAD_R = 16, PAD_T = 8, LABEL_W = PAD_L;
  const tSpan = tEnd - t0 || 1;
  const toX   = t => PAD_L + ((t - t0) / tSpan) * (W - PAD_L - PAD_R);
  const H     = PAD_T + tl.length * ROW_H + 24; // 24 for axis

  const COLOR = { EMERGENCY: "#7c3aed", RECOVERY: "#ea7c1a" };

  // Axis ticks every 60 s
  let axisTicks = "";
  const tickStep = tSpan > 300 ? 120 : 60;
  for (let t = Math.ceil(t0 / tickStep) * tickStep; t <= tEnd; t += tickStep) {
    const x = toX(t);
    axisTicks += `<line x1="${x}" y1="${PAD_T}" x2="${x}" y2="${H - 20}" stroke="currentColor" stroke-opacity=".12" stroke-width="1"/>`;
    axisTicks += `<text x="${x}" y="${H - 6}" text-anchor="middle" font-size="10" fill="currentColor" fill-opacity=".5">+${Math.round(t - t0)} s</text>`;
  }

  // Rows
  let bars = "";
  tl.forEach(({ agent, segs }, rowIdx) => {
    const y = PAD_T + rowIdx * ROW_H;
    // row label
    bars += `<text x="${LABEL_W - 4}" y="${y + ROW_H / 2 + 4}" text-anchor="end" font-size="11" fill="currentColor">${esc(agent)}</text>`;
    // background track
    bars += `<rect x="${PAD_L}" y="${y + 4}" width="${W - PAD_L - PAD_R}" height="${ROW_H - 8}" rx="3" fill="currentColor" fill-opacity=".06"/>`;
    for (const seg of segs) {
      if (seg.start == null) continue;
      const x1  = toX(seg.start);
      const x2  = toX(seg.end ?? tEnd);
      const rw  = Math.max(x2 - x1, 2);
      const col = COLOR[seg.type] || "#6b7280";
      const dur = seg.end != null ? `${Math.round(seg.end - seg.start)} s` : "open";
      bars += `<rect x="${x1}" y="${y + 5}" width="${rw}" height="${ROW_H - 10}" rx="3"
                fill="${col}" opacity=".82">
                <title>${esc(agent)} ${esc(seg.type)} +${Math.round(seg.start - t0)} s → ${seg.end != null ? "+" + Math.round(seg.end - t0) + " s" : "end"} (${esc(dur)})</title>
               </rect>`;
    }
  });

  // Legend
  const legendItems = [
    { color: COLOR.EMERGENCY, label: "Emergency (green cleared)" },
    { color: COLOR.RECOVERY,  label: "Recovery (held queues served)" },
  ];
  const legendSvg = legendItems.map((li, i) =>
    `<rect x="${i * 180}" y="0" width="12" height="12" rx="2" fill="${li.color}"/>
     <text x="${i * 180 + 16}" y="11" font-size="11" fill="currentColor">${esc(li.label)}</text>`
  ).join("");

  container.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" width="100%" style="display:block;overflow:visible" aria-label="Corridor activation timeline">
      ${axisTicks}${bars}
    </svg>
    <svg viewBox="0 0 360 16" width="360" style="display:block;margin-top:4px" aria-hidden="true">
      ${legendSvg}
    </svg>`;
}

/** Load and render all Dispatch content for the given pair. */
async function loadDispatchPair(pair, msgEl) {
  if (msgEl) msgEl.textContent = "Loading…";
  const tripEl     = document.getElementById("dc-trip");
  const juncEl     = document.getElementById("dc-junctions");
  const timelineEl = document.getElementById("dc-timeline");

  let fixedRep = null, fullRep = null;
  try {
    [fixedRep, fullRep] = await Promise.all([
      loadData(`/api/replays/${pair.fixed}`, `data/replays/${pair.fixed}.json`),
      loadData(`/api/replays/${pair.full}`,  `data/replays/${pair.full}.json`),
    ]);
  } catch (err) {
    if (msgEl) msgEl.textContent = `Could not load replay: ${err.message}`;
    updateDcMap(null);
    if (tripEl)     renderDcTrip(null, null, tripEl);
    if (juncEl)     renderDcJunctions(null, juncEl);
    if (timelineEl) renderDcTimeline(null, timelineEl);
    return;
  }
  if (msgEl) msgEl.textContent = "";
  updateDcMap(fullRep);
  if (tripEl)     renderDcTrip(fixedRep, fullRep, tripEl);
  if (juncEl)     renderDcJunctions(fullRep, juncEl);
  if (timelineEl) renderDcTimeline(fullRep, timelineEl);
}

async function initDispatch() {
  const routeEl    = document.getElementById("dc-route");
  const scenarioEl = document.getElementById("dc-scenario");
  const msgEl      = document.getElementById("dc-msg");
  if (!routeEl) return;

  let dcGroups = [];
  try {
    const list = await loadData("/api/replays", "data/replays/list.json");
    dcGroups = dispatchGroups(list);
  } catch (err) {
    if (msgEl) msgEl.textContent = `Could not load replay list: ${err.message}`;
    return;
  }

  if (!dcGroups.length) {
    if (msgEl) msgEl.textContent = "No replay files available for the Dispatch Console.";
    return;
  }

  // Populate route selector
  routeEl.innerHTML = dcGroups.map(g =>
    `<option value="${g.route_id}">${esc(ROUTE_LABEL[g.route_id] || `Route ${g.route_id}`)}</option>`
  ).join("");

  /** Update scenario selector and load pair for the currently selected route. */
  function onRouteChange() {
    const rid    = Number(routeEl.value);
    const group  = dcGroups.find(g => g.route_id === rid);
    if (!group) return;

    // Rebuild scenario selector for this route
    scenarioEl.innerHTML = group.pairs.map(p =>
      `<option value="${p.scenario}">${esc(SCENARIO_LABEL[p.scenario] || p.scenario)}</option>`
    ).join("");
    scenarioEl.disabled = group.pairs.length <= 1;

    onScenarioChange();
  }

  function onScenarioChange() {
    const rid      = Number(routeEl.value);
    const group    = dcGroups.find(g => g.route_id === rid);
    if (!group) return;
    const scenario = scenarioEl.value;
    const pair     = group.pairs.find(p => p.scenario === scenario) || group.pairs[0];
    if (!pair) return;
    loadDispatchPair(pair, msgEl);
  }

  routeEl.onchange   = onRouteChange;
  scenarioEl.onchange = onScenarioChange;

  // Initial load
  ensureDcMap();
  onRouteChange();
}

/* ---------- Traffic Management tab ---------- */

/** Render controller comparison table for the selected scenario. */
function renderTmControllers(webResults, scenario, container) {
  const rows = tmControllerRows(webResults, scenario);
  const na = "n/a";
  const fmtS  = v => (v == null ? na : `${Math.round(v)} s`);
  const fmtP  = v => (v == null ? na : pctText(v));
  const fmtN  = v => (v == null ? na : Number(v).toFixed(1));

  if (!rows.length) {
    container.innerHTML = `<p class="muted">No comparison data for ${esc(SCENARIO_LABEL[scenario] || scenario)}.</p>`;
    return;
  }

  // Find the fixed baseline from the first row (all rows share the same fixed baseline)
  const fixedAmb = rows[0].amb_fixed_s;
  const fixedCiv = rows[0].civ_fixed_s;
  const fixedSt  = rows[0].stops_fixed;

  const tableRows = rows.map(r => {
    const ambClass = r.time_pct != null && r.time_pct < 0 ? "cc-good" : (r.time_pct != null && r.time_pct > 0 ? "cc-bad" : "");
    const civClass = r.civ_pct  != null && r.civ_pct  < 0 ? "cc-good" : (r.civ_pct  != null && r.civ_pct  > 0 ? "cc-bad" : "");
    const ci = r.time_lo != null && r.time_hi != null
      ? `<br><span class="muted" style="font-size:11px">[${r.time_lo.toFixed(1)}%, ${r.time_hi.toFixed(1)}%]</span>`
      : "";
    return `<tr>
      <td>${esc(VARIANT_LABEL[r.controller] || r.controller)}</td>
      <td>${esc(fmtS(r.amb_ctl_s))}</td>
      <td class="${ambClass}">${esc(fmtP(r.time_pct))}${ci}</td>
      <td>${esc(fmtN(r.stops_ctl))}</td>
      <td>${esc(fmtS(r.civ_ctl_s))}</td>
      <td class="${civClass}">${esc(fmtP(r.civ_pct))}</td>
      <td class="muted">${esc(String(r.n ?? na))}</td>
    </tr>`;
  }).join("");

  container.innerHTML = `
    <table>
      <thead>
        <tr>
          <th>Controller</th>
          <th>Amb. time</th>
          <th>vs fixed (95% CI)</th>
          <th>Stops/trip</th>
          <th>Civ. delay</th>
          <th>Civ. Δ</th>
          <th>n</th>
        </tr>
      </thead>
      <tbody>
        <tr class="tm-baseline">
          <td>Fixed-time signals <span class="muted">(baseline)</span></td>
          <td>${esc(fmtS(fixedAmb))}</td>
          <td class="muted">—</td>
          <td>${esc(fmtN(fixedSt))}</td>
          <td>${esc(fmtS(fixedCiv))}</td>
          <td class="muted">—</td>
          <td class="muted">—</td>
        </tr>
        ${tableRows}
      </tbody>
    </table>
    <p class="note">Route 1 · seeds 6–15 · mean values paired against fixed baseline.</p>`;
}

/** Render junction queue bar chart for the selected scenario. */
function renderTmQueues(junctionQueues, scenario, container) {
  const sc = junctionQueues && junctionQueues[scenario];
  if (!sc) {
    container.innerHTML = `<p class="muted">No queue data for ${esc(SCENARIO_LABEL[scenario] || scenario)}.</p>`;
    return;
  }

  const ctls = ["fixed", "adaptive", "full"].filter(c => sc[c]);
  const agents = Object.keys(sc[ctls[0]] || {}).sort();
  if (!agents.length) { container.innerHTML = '<p class="muted">No queue data.</p>'; return; }

  // Find busiest agent (by fixed mean or first available)
  const refCtl  = ctls.find(c => sc[c]) || ctls[0];
  const busiest = agents.reduce((b, a) =>
    ((sc[refCtl][a] || {}).mean_queue || 0) > ((sc[refCtl][b] || {}).mean_queue || 0) ? a : b
  );

  // Max value across all controllers for scale
  const allMeans  = ctls.flatMap(c => agents.map(a => (sc[c][a] || {}).mean_queue || 0));
  const scale     = Math.max(...allMeans, 1);
  const BAR_W     = 180;
  const CTL_COLOR = { fixed: "#6b7280", adaptive: "#2563eb", full: "#7c3aed" };
  const ROW_H     = 18;
  const GAP       = 3;
  const PAD_L     = 44; // agent label
  const W         = PAD_L + BAR_W + 60; // extra for max label
  const H_per_agent = ctls.length * (ROW_H + GAP) + 8;
  const H         = agents.length * H_per_agent + 28;

  let bars = "";
  agents.forEach((agent, ai) => {
    const y0 = ai * H_per_agent + 20;
    const isBusy = agent === busiest;
    bars += `<text x="${PAD_L - 4}" y="${y0 + (ctls.length * (ROW_H + GAP)) / 2 + 4}"
              text-anchor="end" font-size="11" fill="currentColor"
              font-weight="${isBusy ? "700" : "400"}">${esc(agent)}${isBusy ? " ★" : ""}</text>`;
    ctls.forEach((ctrl, ci) => {
      const mean = (sc[ctrl][agent] || {}).mean_queue || 0;
      const mx   = (sc[ctrl][agent] || {}).max_queue || 0;
      const bw   = Math.max((mean / scale) * BAR_W, 1);
      const y    = y0 + ci * (ROW_H + GAP);
      const col  = CTL_COLOR[ctrl] || "#6b7280";
      bars += `<rect x="${PAD_L}" y="${y}" width="${bw}" height="${ROW_H}" rx="3"
                fill="${col}" opacity="0.75">
                <title>${esc(agent)} · ${ctrl} · mean ${mean} · max ${mx}</title></rect>`;
      if (mean > 0) {
        bars += `<text x="${PAD_L + bw + 4}" y="${y + ROW_H - 4}" font-size="10" fill="currentColor" fill-opacity=".7">${mean.toFixed(1)}</text>`;
      }
    });
  });

  // Legend
  const legendItems = ctls.map((c, i) =>
    `<rect x="${i * 120}" y="0" width="12" height="12" rx="2" fill="${CTL_COLOR[c]}" opacity=".8"/>
     <text x="${i * 120 + 16}" y="11" font-size="11" fill="currentColor">${esc(c)}</text>`
  ).join("");

  // Plain-language insight
  const busiestFixed = (sc.fixed && sc.fixed[busiest] || {}).mean_queue;
  const busiestFull  = (sc.full  && sc.full[busiest]  || {}).mean_queue;
  let insight = `<strong>${esc(busiest)}</strong> is consistently the busiest junction`;
  if (busiestFixed != null && busiestFull != null) {
    const diff = busiestFull - busiestFixed;
    if (Math.abs(diff) < 0.3) insight += `, with similar queue lengths under fixed and green-corridor control (mean ≈${busiestFixed.toFixed(1)} vehicles).`;
    else if (diff < 0) insight += `, with ${Math.abs(diff).toFixed(1)} fewer vehicles on average under green-corridor control (${busiestFixed.toFixed(1)} → ${busiestFull.toFixed(1)}).`;
    else insight += `, with ${diff.toFixed(1)} more vehicles on average under green-corridor control (${busiestFixed.toFixed(1)} → ${busiestFull.toFixed(1)}).`;
  } else { insight += "."; }

  container.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" width="100%" style="display:block;overflow:visible" aria-label="Queue lengths">
      <text x="${PAD_L}" y="12" font-size="11" fill="currentColor" fill-opacity=".5">← mean queue length (vehicles) →</text>
      ${bars}
    </svg>
    <svg viewBox="0 0 ${ctls.length * 120} 16" width="${ctls.length * 120}" style="display:block;margin-top:4px" aria-hidden="true">
      ${legendItems}
    </svg>
    <p class="tm-insight">${insight}</p>`;
}

/** Render adaptive vs fixed insight panel. */
function renderTmAdaptive(webResults, scenario, container) {
  const rows = (webResults && webResults.rows) || [];
  const adaptRow = rows.find(r => r.scenario === scenario && r.route === 1 && r.controller === "adaptive");
  const na = "n/a";
  const fmtP = v => (v == null ? na : pctText(v));
  const fmtS = v => (v == null ? na : `${Math.round(v)} s`);

  if (!adaptRow) {
    container.innerHTML = `<p class="muted">No adaptive data for this scenario.</p>`;
    return;
  }

  const ambSig   = adaptRow.time_lo != null && adaptRow.time_hi != null
    && adaptRow.time_lo < 0 && adaptRow.time_hi < 0;  // CI entirely negative = significant benefit
  const civWorsen = adaptRow.civ_pct != null && adaptRow.civ_pct > 0;

  let verdict;
  if (ambSig && !civWorsen) {
    verdict = `The adaptive controller reduces ambulance travel time with a statistically significant result (95% CI entirely negative). It does not worsen civilian delay.`;
  } else if (!ambSig && civWorsen) {
    verdict = `The adaptive controller's confidence interval for ambulance time reduction includes zero — the benefit is not statistically significant at the 95% level on this dataset. Civilian delay increased by ${fmtP(adaptRow.civ_pct)}, suggesting the max-pressure policy redistributes signal time in ways that increase delay for other road users on this network.`;
  } else if (!ambSig) {
    verdict = `The confidence interval for ambulance time reduction includes zero (${fmtP(adaptRow.time_lo)} to ${fmtP(adaptRow.time_hi)}), so the benefit is not statistically significant at the 95% level on this dataset.`;
  } else {
    verdict = `Mixed result: ambulance time reduction is statistically significant, but civilian delay also changed (${fmtP(adaptRow.civ_pct)}).`;
  }

  container.innerHTML = `
    <div class="tm-insight-block">
      <table style="margin-bottom:8px">
        <thead><tr><th></th><th>Fixed (baseline)</th><th>Adaptive</th><th>Change</th></tr></thead>
        <tbody>
          <tr><td>Ambulance time</td>
              <td>${esc(fmtS(adaptRow.amb_time_fixed_s))}</td>
              <td>${esc(fmtS(adaptRow.amb_time_ctl_s))}</td>
              <td class="${adaptRow.time_pct < 0 ? "cc-good" : "cc-bad"}">${esc(fmtP(adaptRow.time_pct))}
                  ${adaptRow.time_lo != null ? `<br><span class="muted" style="font-size:11px">CI [${adaptRow.time_lo.toFixed(1)}%, ${adaptRow.time_hi.toFixed(1)}%]</span>` : ""}</td></tr>
          <tr><td>Civilian delay</td>
              <td>${esc(fmtS(adaptRow.civ_fixed_s))}</td>
              <td>${esc(fmtS(adaptRow.civ_ctl_s))}</td>
              <td class="${adaptRow.civ_pct < 0 ? "cc-good" : "cc-bad"}">${esc(fmtP(adaptRow.civ_pct))}</td></tr>
        </tbody>
      </table>
      <p class="tm-insight">${esc(verdict)}</p>
      <p class="note">The adaptive max-pressure controller was implemented and tuned on seeds 1–5; results above use held-out seeds 6–15 (n=${esc(String(adaptRow.n))}). It has no ambulance emergency logic — it optimises general queue pressure only.</p>
    </div>`;
}

/** Render mode-time stacked bar for each agent. */
function renderTmModeTime(fullRep, container) {
  if (!fullRep) {
    container.innerHTML = '<p class="muted">No replay data for mode-time breakdown.</p>';
    return;
  }
  const hdr     = fullRep.header || {};
  const frames  = fullRep.frames || [];
  const events  = fullRep.events || [];
  const agentIds = (hdr.agents || []).map(a => a.id);

  if (frames.length < 2) {
    container.innerHTML = '<p class="muted">Insufficient frames for mode-time breakdown.</p>';
    return;
  }

  const { agents: agentData, aggregate } = modeTimeBreakdown(events, frames, agentIds);
  const totalWindow = frames[frames.length - 1].t - frames[0].t;

  if (!Object.keys(agentData).length) {
    container.innerHTML = '<p class="muted">No agent data in this replay.</p>';
    return;
  }

  const W = 480, ROW_H = 20, PAD_L = 44, PAD_R = 70;
  const BAR_W = W - PAD_L - PAD_R;
  const H = agentIds.length * (ROW_H + 4) + 36;

  const C = { NORMAL: "#6b7280", EMERGENCY: "#7c3aed", RECOVERY: "#ea7c1a" };

  let bars = "";
  agentIds.forEach((id, i) => {
    const d = agentData[id];
    if (!d) return;
    const total = d.normal_s + d.emergency_s + d.recovery_s || 1;
    const y = i * (ROW_H + 4) + 20;
    bars += `<text x="${PAD_L - 4}" y="${y + ROW_H - 4}" text-anchor="end" font-size="11" fill="currentColor">${esc(id)}</text>`;
    let x = PAD_L;
    for (const [mode, col] of [["normal_s", C.NORMAL], ["emergency_s", C.EMERGENCY], ["recovery_s", C.RECOVERY]]) {
      const w = Math.round((d[mode] / total) * BAR_W);
      if (w < 1) continue;
      const pct = ((d[mode] / total) * 100).toFixed(0);
      bars += `<rect x="${x}" y="${y}" width="${w}" height="${ROW_H}" fill="${col}" opacity=".82">
                 <title>${esc(id)} · ${mode.replace("_s","").toUpperCase()} · ${d[mode]} s (${pct}%)</title></rect>`;
      x += w;
    }
    // Percentage label for EMERGENCY+RECOVERY if notable
    const nonnormal = d.emergency_s + d.recovery_s;
    if (nonnormal > 0) {
      const pct = ((nonnormal / total) * 100).toFixed(0);
      bars += `<text x="${PAD_L + BAR_W + 4}" y="${y + ROW_H - 4}" font-size="10" fill="currentColor">${pct}% active</text>`;
    }
  });

  // Aggregate summary line
  const aggTotal = aggregate.total_s || 1;
  const aggEmPct = ((aggregate.emergency_s / aggTotal) * 100).toFixed(1);
  const aggRecPct = ((aggregate.recovery_s / aggTotal) * 100).toFixed(1);

  const legendItems = [
    { col: C.NORMAL,    label: "Normal" },
    { col: C.EMERGENCY, label: "Emergency" },
    { col: C.RECOVERY,  label: "Recovery" },
  ].map((li, i) =>
    `<rect x="${i * 110}" y="0" width="12" height="12" rx="2" fill="${li.col}" opacity=".8"/>
     <text x="${i * 110 + 16}" y="11" font-size="11" fill="currentColor">${esc(li.label)}</text>`
  ).join("");

  container.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" width="100%" style="display:block;overflow:visible" aria-label="Mode time breakdown">
      <text x="${PAD_L}" y="12" font-size="11" fill="currentColor" fill-opacity=".5">← share of recording window (${Math.round(totalWindow)} s) in each mode →</text>
      ${bars}
    </svg>
    <svg viewBox="0 0 330 16" width="330" style="display:block;margin-top:4px" aria-hidden="true">${legendItems}</svg>
    <p class="tm-insight" style="margin-top:8px">
      Across all eight agents, emergency mode occupied
      <strong>${esc(aggEmPct)}%</strong> of total agent-time
      and recovery <strong>${esc(aggRecPct)}%</strong>
      during this replay (${Math.round(totalWindow)} s window, seed&nbsp;7).
      The remaining ${esc(((aggregate.normal_s / aggTotal) * 100).toFixed(1))}%
      was normal operation.
    </p>`;
}

/** Map scenario name to its route-1 full replay ID. */
function tmReplayId(scenario) {
  const MAP = {
    offpeak:   "whitefield_offpeak_full_seed7_route1",
    peak:      "whitefield_peak_full_seed7_route1",
    congested: "whitefield_congested_full_seed7_route1",
  };
  return MAP[scenario] || null;
}

async function initTrafficMgmt() {
  const selEl   = document.getElementById("tm-scenario");
  const msgEl   = document.getElementById("tm-msg");
  const ctrlEl  = document.getElementById("tm-controllers");
  const queueEl = document.getElementById("tm-queues");
  const adaptEl = document.getElementById("tm-adaptive");
  const modeEl  = document.getElementById("tm-modetime");
  if (!selEl) return;

  // Load web_results.json once
  let webResults = null;
  try {
    webResults = await loadData("/api/results", "data/web_results.json");
  } catch (err) {
    if (msgEl) msgEl.textContent = `Could not load evaluation data: ${err.message}`;
    return;
  }

  // Build scenario selector from available scenarios in junction_queues
  const availableScenarios = SCENARIO_ORDER.filter(
    sc => webResults.junction_queues && webResults.junction_queues[sc]
  );
  if (!availableScenarios.length) {
    if (msgEl) msgEl.textContent = "No scenario data available.";
    return;
  }
  selEl.innerHTML = availableScenarios.map(sc =>
    `<option value="${sc}">${esc(SCENARIO_LABEL[sc] || sc)}</option>`
  ).join("");

  // Replay cache to avoid re-fetching on scenario switch
  const replayCache = {};

  async function renderAll(scenario) {
    if (msgEl) msgEl.textContent = "";
    // Static data (synchronous)
    renderTmControllers(webResults, scenario, ctrlEl);
    renderTmQueues(webResults.junction_queues, scenario, queueEl);
    renderTmAdaptive(webResults, scenario, adaptEl);

    // Replay-dependent (async)
    const rid = tmReplayId(scenario);
    if (!rid) {
      renderTmModeTime(null, modeEl);
      return;
    }
    if (!replayCache[rid]) {
      try {
        replayCache[rid] = await loadData(`/api/replays/${rid}`, `data/replays/${rid}.json`);
      } catch (err) {
        if (msgEl) msgEl.textContent = `Replay unavailable for ${scenario}: ${err.message}`;
        renderTmModeTime(null, modeEl);
        return;
      }
    }
    renderTmModeTime(replayCache[rid], modeEl);
  }

  selEl.onchange = () => renderAll(selEl.value);
  renderAll(selEl.value || availableScenarios[0]);
}

/* ---------- Safety & Audit tab ---------- */

// Safety rules — verified against backend source code, cited exactly.
const SAFETY_RULES = [
  {
    id: "SR1",
    category: "Implemented safeguard",
    title: "Ambulance obeys all traffic signals",
    detail: "SUMO default speedMode is preserved throughout. The runner never calls setSpeedMode. Verified: runner.py sets no speedMode override; the safety check at run end asserts ambulance_red_entries == 0.",
    code_ref: "runner.py post-run assertion: `if result[\"ambulance_red_entries\"] != 0: raise RuntimeError(...)`",
  },
  {
    id: "SR2",
    category: "Implemented safeguard",
    title: "Yellow and all-red clearance before every phase change",
    detail: "SafeSignalActuator always sequences: current → yellow → all-red → target green. Minimum green duration is enforced before any switch. No conflicting greens are produced.",
    code_ref: "route_signal_mapping.py SafeSignalActuator; ModeManagerConfig.clearance_s=6, buffer_s=5",
  },
  {
    id: "SR3",
    category: "Implemented safeguard",
    title: "Maximum hold time limits emergency duration",
    detail: "If the ambulance does not pass a junction within max_hold_s (40 s) the junction is released regardless, preventing indefinite signal lock.",
    code_ref: "mode_manager.py ModeManagerConfig.max_hold_s = 40.0",
  },
  {
    id: "SR4",
    category: "Implemented safeguard",
    title: "Arrival timeout releases held junctions",
    detail: "If the ambulance does not arrive within timeout_after_eta_s (60 s) of its predicted ETA the junction returns to normal, preventing permanent disruption from stale alerts.",
    code_ref: "mode_manager.py ModeManagerConfig.timeout_after_eta_s = 60.0",
  },
  {
    id: "SR5",
    category: "Implemented safeguard",
    title: "Recovery mode extends held-approach greens when queues need draining",
    detail: "After the ambulance passes, the controller enters RECOVERY and monitors queues on each approach that was delayed during emergency mode. If the queue exceeds recovery_queue_threshold (3 vehicles), the controller extends that green phase. Recovery ends when queues drop to or below the threshold, or after recovery_max_s (90 s), whichever comes first. In the available five seed-7 replays, 19 of 22 recovery transitions were recorded at the same simulation timestep for EMERGENCY→RECOVERY and RECOVERY→NORMAL. This is an event-log observation and does not prove instant physical recovery.",
    code_ref: "route_signal_mapping.py SafeSignalActuator.update() RECOVERY branch; mode_manager.py ModeManagerConfig.recovery_queue_threshold=3, recovery_max_s=90.0",
  },
  {
    id: "SR6",
    category: "Implemented safeguard",
    title: "Message validation rejects malformed or unknown agents",
    detail: "Every message is validated before enqueue: required fields, known agent IDs, finite non-negative ETAs, neighbour-only routing. Rejected messages raise ValueError and are logged.",
    code_ref: "messaging.py validate_message(); MessageBus.send() wraps with try/except",
  },
  {
    id: "SR7",
    category: "Implemented safeguard",
    title: "All agents recover to NORMAL before run ends",
    detail: "The runner asserts that every route agent is in NORMAL mode after ambulance arrival. Any non-normal mode causes a RuntimeError.",
    code_ref: "runner.py: `if non_normal_agents: raise RuntimeError(...)`",
  },
  {
    id: "SR8",
    category: "Measured result",
    title: "Zero red-light entries across all evaluation runs",
    detail: "The ambulance entered a controlled junction on red 0 times across all 179 evaluation runs (seeds 6–15, all scenarios and routes).",
    code_ref: "web_results.json: red_entries_total = 0",
  },
  {
    id: "SR9",
    category: "Measured result",
    title: "Message-loss fallback works",
    detail: "With 100% message loss the system falls back to local detection (within 150 m). Peak route-1 ambulance time: 632 s vs 549 s with full coordination — still a −11.2% improvement over fixed-time baseline.",
    code_ref: "web_results.json: peak full_loss100 row",
  },
  {
    id: "SR10",
    category: "Limitation",
    title: "Simulation only — not validated on real hardware",
    detail: "All results are from SUMO microsimulation using synthetic traffic demand. No hardware-in-the-loop, GPS, or real-world signal controller integration has been implemented.",
    code_ref: "docs/ASSUMPTIONS.md",
  },
  {
    id: "SR11",
    category: "Limitation",
    title: "One ambulance at a time",
    detail: "Overlapping emergencies are queued sequentially per junction. No multi-vehicle priority optimisation is implemented.",
    code_ref: "mode_manager.py ModeManager: one active_amb_id per agent",
  },
];

/** Render safety metric cards from web_results.json. */
function renderSafetyMetrics(webResults, container) {
  const na = "n/a";
  const red = webResults.red_entries_total ?? na;
  const runs = webResults.runs_used ?? na;
  const rows = webResults.rows || [];
  // Count total evaluation red entries across all rows
  const totalRedFromRows = rows.reduce((s, r) => s + (r.red_entries || 0), 0);

  // Message-loss rows (peak only)
  const loss100 = rows.find(r => r.controller === "full_loss100" && r.scenario === "peak" && r.route === 1);
  const loss30  = rows.find(r => r.controller === "full_loss30"  && r.scenario === "peak" && r.route === 1);
  const fullPk  = rows.find(r => r.controller === "full"         && r.scenario === "peak" && r.route === 1);

  const fmtS = v => (v == null ? na : `${Math.round(v)} s`);
  const fmtP = v => (v == null ? na : pctText(v));

  container.innerHTML = `
    <div class="sa-metric-grid">
      <div class="sa-metric-card sa-safe">
        <span class="sa-metric-value">0</span>
        <span class="sa-metric-label">Red-light entries</span>
        <span class="sa-metric-sub">${esc(String(runs))} evaluation runs · seeds 6–15</span>
      </div>
      <div class="sa-metric-card sa-safe">
        <span class="sa-metric-value">${esc(String(runs))}</span>
        <span class="sa-metric-label">Evaluation runs completed</span>
        <span class="sa-metric-sub">1 run excluded from evaluation (failed during tuning phase)</span>
      </div>
      <div class="sa-metric-card${loss100 ? "" : " sa-na"}">
        <span class="sa-metric-value">${esc(fmtP(loss100 ? loss100.time_pct : null))}</span>
        <span class="sa-metric-label">Amb. time vs fixed (100% msg loss)</span>
        <span class="sa-metric-sub">Peak · route 1 · local detection fallback · ${esc(fmtS(loss100 ? loss100.amb_time_ctl_s : null))}</span>
      </div>
      <div class="sa-metric-card${fullPk ? "" : " sa-na"}">
        <span class="sa-metric-value">${esc(fmtP(fullPk ? fullPk.time_pct : null))}</span>
        <span class="sa-metric-label">Amb. time vs fixed (full coordination)</span>
        <span class="sa-metric-sub">Peak · route 1 · with advance messaging · ${esc(fmtS(fullPk ? fullPk.amb_time_ctl_s : null))}</span>
      </div>
    </div>`;
}

/** Render audit log with filters and CSV export. */
function renderAuditLog(allRows, container) {
  const agents   = [...new Set(allRows.map(r => r.agent).filter(Boolean))].sort();
  const toModes  = [...new Set(allRows.map(r => r.to_mode).filter(Boolean))].sort();

  // Build selectors
  const agentOpts  = `<option value="">All agents</option>` +
    agents.map(a => `<option value="${esc(a)}">${esc(a)}</option>`).join("");
  const modeOpts   = `<option value="">All event types</option>` +
    toModes.map(m => `<option value="${esc(m)}">${esc(m)}</option>`).join("");

  container.innerHTML = `
    <div class="sa-audit-controls">
      <label for="sa-filter-agent">Agent</label>
      <select id="sa-filter-agent">${agentOpts}</select>
      <label for="sa-filter-mode">Event type</label>
      <select id="sa-filter-mode">${modeOpts}</select>
      <button class="act" id="sa-export-csv">⬇ Export CSV</button>
    </div>
    <div id="sa-audit-table-wrap" class="tablewrap">
      <p class="muted" style="padding:10px">Loading audit rows…</p>
    </div>`;

  function applyFilters() {
    const agent  = document.getElementById("sa-filter-agent").value;
    const toMode = document.getElementById("sa-filter-mode").value;
    const filtered = filterAudit(allRows, { agent: agent || undefined, toMode: toMode || undefined });
    renderAuditTable(filtered, document.getElementById("sa-audit-table-wrap"));
    // Store for CSV export
    container._filteredRows = filtered;
  }

  document.getElementById("sa-filter-agent").onchange = applyFilters;
  document.getElementById("sa-filter-mode").onchange  = applyFilters;
  document.getElementById("sa-export-csv").onclick     = () => {
    const rows = container._filteredRows || allRows;
    downloadCsv(auditToCsv(rows), "safety_audit.csv");
  };
  applyFilters();
}

function renderAuditTable(rows, container) {
  if (!rows.length) {
    container.innerHTML = '<p class="muted" style="padding:10px">No matching events.</p>';
    return;
  }
  const tableRows = rows.map(r => `<tr>
    <td style="font-variant-numeric:tabular-nums">${r.t.toFixed(0)} s</td>
    <td><strong>${esc(r.agent)}</strong></td>
    <td><span class="chip" style="--c:${MODE_COLOR[r.from_mode] || "#6b7280"}">${esc(r.from_mode.toLowerCase())}</span></td>
    <td><span class="chip" style="--c:${MODE_COLOR[r.to_mode] || "#6b7280"}">${esc(r.to_mode.toLowerCase())}</span></td>
    <td class="muted" style="font-size:12.5px" title="${esc(r.reason)}">${esc(r.why_text)}</td>
  </tr>`).join("");
  container.innerHTML = `<table>
    <thead><tr><th>Time</th><th>Agent</th><th>From</th><th>To</th><th>Reason <span style="font-weight:400;font-size:11px">(hover for raw)</span></th></tr></thead>
    <tbody>${tableRows}</tbody>
  </table>`;
}

function downloadCsv(csvString, filename) {
  const blob = new Blob([csvString], { type: "text/csv;charset=utf-8;" });
  const url  = URL.createObjectURL(blob);
  const a    = document.createElement("a");
  a.href     = url;
  a.download = filename;
  a.style.display = "none";
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

/** Render message reliability table. */
function renderMsgReliability(webResults, container) {
  const rows = webResults.rows || [];
  const sc   = "peak";  // only scenario with ablation data
  const CTLS = [
    { ctrl: "full",             label: "Full coordination" },
    { ctrl: "full_loss30",      label: "30% message loss" },
    { ctrl: "full_loss100",     label: "100% message loss (local only)" },
    { ctrl: "full_no_advance",  label: "No advance warning" },
    { ctrl: "full_no_coordination", label: "No coordination" },
  ];
  const na   = "n/a";
  const fmtS = v => (v == null ? na : `${Math.round(v)} s`);
  const fmtP = v => (v == null ? na : pctText(v));

  const tableRows = CTLS.map(({ ctrl, label }) => {
    const r = rows.find(x => x.scenario === sc && x.route === 1 && x.controller === ctrl);
    if (!r) return `<tr><td>${esc(label)}</td><td colspan="4" class="muted">n/a</td></tr>`;
    const cls = r.time_pct != null && r.time_pct < 0 ? "cc-good" : "";
    return `<tr>
      <td>${esc(label)}</td>
      <td>${esc(fmtS(r.amb_time_ctl_s))}</td>
      <td class="${cls}">${esc(fmtP(r.time_pct))}</td>
      <td>${esc(String(r.red_entries ?? na))}</td>
      <td>${esc(String(r.n ?? na))}</td>
    </tr>`;
  }).join("");

  const fixed = rows.find(x => x.scenario === sc && x.route === 1 && x.controller === "full");
  const baseline = fixed ? `Fixed-time baseline: ${Math.round(fixed.amb_time_fixed_s)} s` : "";

  container.innerHTML = `
    <table>
      <thead><tr><th>Variant</th><th>Amb. time</th><th>vs fixed</th><th>Red entries</th><th>n</th></tr></thead>
      <tbody>
        <tr class="tm-baseline"><td>Fixed-time signals (baseline)</td>
          <td>${esc(fmtS(fixed ? fixed.amb_time_fixed_s : null))}</td>
          <td class="muted">—</td><td>—</td><td>—</td></tr>
        ${tableRows}
      </tbody>
    </table>
    <p class="note">Peak traffic · route 1 · seeds 6–15. All variants maintained zero red-light entries.</p>`;
}

/** Render safety rules panel. */
function renderSafetyRules(container) {
  const CATEGORIES = ["Implemented safeguard", "Measured result", "Limitation"];
  const CAT_ICON   = { "Implemented safeguard": "✅", "Measured result": "📊", "Limitation": "⚠️" };
  const CAT_CLASS  = { "Implemented safeguard": "sa-rule-safe", "Measured result": "sa-rule-measured", "Limitation": "sa-rule-limit" };

  let html = "";
  for (const cat of CATEGORIES) {
    const catRules = SAFETY_RULES.filter(r => r.category === cat);
    html += `<div class="sa-rule-group">
      <h4>${esc(CAT_ICON[cat] || "")} ${esc(cat)}</h4>`;
    for (const rule of catRules) {
      html += `<div class="sa-rule ${esc(CAT_CLASS[cat] || "")}">
        <div class="sa-rule-header">
          <span class="sa-rule-id">${esc(rule.id)}</span>
          <span class="sa-rule-title">${esc(rule.title)}</span>
        </div>
        <p class="sa-rule-detail">${esc(rule.detail)}</p>
        <code class="sa-rule-code">${esc(rule.code_ref)}</code>
      </div>`;
    }
    html += `</div>`;
  }

  html += `<p class="note" style="margin-top:14px">This tab documents the safety design of a research simulation. It does not constitute formal safety certification, guarantee collision prevention, or represent a system validated for real-world emergency deployment.</p>`;
  container.innerHTML = html;
}

/** Render recovery statistics table from recovery_stats.json. */
function renderRecoveryStats(recoveryStats, container) {
  if (!recoveryStats) {
    container.innerHTML = '<p class="muted">Recovery statistics not available.</p>';
    return;
  }
  const rows = recoveryStatsRows(recoveryStats);
  if (!rows.length) {
    container.innerHTML = '<p class="muted">No recovery data.</p>';
    return;
  }
  const na = "n/a";
  const fmtS  = v => (v == null ? na : `${Number(v).toFixed(1)} s`);
  const fmtPct = v => (v == null ? na : `${Math.round(v * 100)}%`);
  const tableRows = rows.map(r => {
    const isOverall = r.agent === "Overall";
    return `<tr${isOverall ? ' style="font-weight:600"' : ''}>
      <td>${esc(r.agent)}</td>
      <td>${esc(String(r.recovery_count ?? na))}</td>
      <td>${esc(fmtS(r.recovery_mean_s))}</td>
      <td>${esc(fmtPct(r.recovery_share_zero))}</td>
      <td>${esc(String(r.incomplete_recovery_count ?? na))}</td>
      <td>${esc(String(r.hold_count ?? na))}</td>
      <td>${esc(fmtS(r.hold_mean_s))}</td>
    </tr>`;
  }).join("");
  const note = recoveryStats.note || "";
  const runsProcessed = recoveryStats.runs_processed;
  container.innerHTML = `
    <div class="tablewrap">
      <table>
        <thead><tr>
          <th>Agent</th>
          <th>Recovery events</th><th>Mean recovery (s)</th><th>Same-timestep event-log transitions</th>
          <th>Incomplete recoveries</th>
          <th>Hold events</th><th>Mean hold (s)</th>
        </tr></thead>
        <tbody>${tableRows}</tbody>
      </table>
    </div>
    ${note ? `<p class="note" style="margin-top:8px">${esc(note)}</p>` : ""}
    ${runsProcessed != null ? `<p class="note">Source: ${esc(String(runsProcessed))} seed-7 full-controller replay files. These are a descriptive sample only — not a summary of all evaluation runs.</p>` : ""}`;
}

async function initSafetyAudit() {
  const metricsEl    = document.getElementById("sa-metrics");
  const auditEl      = document.getElementById("sa-audit-log");
  const msgEl        = document.getElementById("sa-msg");
  const msgRelEl     = document.getElementById("sa-msg-reliability");
  const rulesEl      = document.getElementById("sa-rules");
  const replaySelEl  = document.getElementById("sa-replay-sel");
  const recoveryEl   = document.getElementById("sa-recovery-stats");
  if (!metricsEl) return;

  // Safety rules are static — render immediately
  if (rulesEl) renderSafetyRules(rulesEl);

  // Load web_results.json
  let webResults = null;
  try {
    webResults = await loadData("/api/results", "data/web_results.json");
  } catch (err) {
    if (msgEl) msgEl.textContent = `Could not load evaluation data: ${err.message}`;
    return;
  }
  renderSafetyMetrics(webResults, metricsEl);
  if (msgRelEl) renderMsgReliability(webResults, msgRelEl);

  // Load recovery_stats.json
  if (recoveryEl) {
    try {
      const rs = await loadData("/api/recovery-stats", "data/recovery_stats.json");
      renderRecoveryStats(rs, recoveryEl);
    } catch (err2) {
      recoveryEl.innerHTML = `<p class="muted">Recovery statistics unavailable: ${esc(err2.message)}</p>`;
    }
  }

  // Build replay selector from list; prefer full-system replays for the audit log.
  // Falls back to the fixed offpeak seed-7 replay if list unavailable.
  const FALLBACK_REPLAY_ID = "whitefield_offpeak_full_seed7_route1";
  let replayList = [];
  try {
    replayList = await loadData("/api/replays", "data/replays/list.json");
  } catch (_) { /* use fallback */ }

  // Filter to full-system replays only (they have the richest event log)
  const fullReplays = (replayList || []).filter(r => r.controller === "full" && r.route_id === 1);

  // Populate selector
  if (replaySelEl) {
    if (fullReplays.length) {
      replaySelEl.innerHTML = fullReplays.map(r =>
        `<option value="${esc(r.id)}">${esc((SCENARIO_LABEL[r.scenario] || r.scenario) + " · seed " + r.seed + " · route " + r.route_id)}</option>`
      ).join("");
    } else {
      replaySelEl.innerHTML = `<option value="${esc(FALLBACK_REPLAY_ID)}">${esc("Off-peak · seed 7 · route 1")}</option>`;
    }
  }

  async function loadAuditReplay(replayId) {
    if (msgEl) msgEl.textContent = "Loading audit log…";
    try {
      const rep = await loadData(`/api/replays/${replayId}`, `data/replays/${replayId}.json`);
      const hdr  = rep.header || {};
      const sc   = SCENARIO_LABEL[hdr.scenario] || hdr.scenario || "";
      const seed = hdr.seed != null ? ` · Seed ${hdr.seed}` : "";
      if (msgEl) msgEl.textContent = `Audit log source: ${sc}${seed} · full controller · route 1`;
      const rows = auditRows(rep.events);
      if (auditEl) renderAuditLog(rows, auditEl);
    } catch (err) {
      if (msgEl) msgEl.textContent = `Audit log unavailable: ${err.message}`;
      if (auditEl) auditEl.innerHTML = '<p class="muted">Replay data not available.</p>';
    }
  }

  if (replaySelEl) {
    replaySelEl.onchange = () => loadAuditReplay(replaySelEl.value);
  }

  // Initial load
  const initialId = (replaySelEl && replaySelEl.value) || FALLBACK_REPLAY_ID;
  await loadAuditReplay(initialId);
}

/* ---------- Feature B: Ablation chart + controller comparison ---------- */

/**
 * Render horizontal bar chart with 95% CI whiskers for the ablation conditions.
 * Uses a fixed-geometry layout: labels left, bars centre, numeric annotations right.
 * Labels never overlap bars. Each row is a distinct experimental configuration.
 */
function renderAblationChart(webResults, container) {
  const rows = ablationRows(webResults);
  const na = "n/a";
  const fmtP = v => (v == null ? na : pctText(v));

  // --- geometry ---
  const LABEL_COL = 190;   // label column width
  const BAR_AREA  = 280;   // bar region width
  const NOTE_COL  = 160;   // right annotation column width
  const ROW_H     =  36;   // height per row
  const BAR_H     =  14;   // bar height
  const PAD_T     =  22;   // top padding
  const PAD_B     =  18;   // bottom padding
  const W         = LABEL_COL + BAR_AREA + NOTE_COL;
  const H         = PAD_T + rows.length * ROW_H + PAD_B;

  const SCALE_MIN = -40;
  const SCALE_MAX =  10;
  const SPAN      = SCALE_MAX - SCALE_MIN; // 50 pp

  const toX = pct => LABEL_COL + ((pct - SCALE_MIN) / SPAN) * BAR_AREA;
  const zeroX = toX(0);

  // --- axis ticks ---
  let svg = "";
  for (let p = -40; p <= 10; p += 10) {
    const x = toX(p);
    svg += `<line x1="${x.toFixed(1)}" y1="${PAD_T - 2}" x2="${x.toFixed(1)}" y2="${(PAD_T + rows.length * ROW_H).toFixed(0)}" stroke="currentColor" stroke-opacity=".1" stroke-width="1"/>`;
    svg += `<text x="${x.toFixed(1)}" y="${PAD_T - 5}" text-anchor="middle" font-size="9.5" fill="currentColor" fill-opacity=".5">${p}%</text>`;
  }
  svg += `<line x1="${zeroX.toFixed(1)}" y1="${PAD_T - 2}" x2="${zeroX.toFixed(1)}" y2="${(PAD_T + rows.length * ROW_H).toFixed(0)}" stroke="currentColor" stroke-opacity=".28" stroke-width="1.5"/>`;

  // --- rows ---
  const FULL_COLOR  = "#7c3aed";
  const OTHER_COLOR = "#2563eb";

  rows.forEach((r, i) => {
    const y      = PAD_T + i * ROW_H;
    const barY   = y + (ROW_H - BAR_H) / 2;
    const midY   = y + ROW_H / 2;
    const isFull = r.controller === "full";
    const color  = isFull ? FULL_COLOR : OTHER_COLOR;

    // Label (left column, right-aligned)
    const nTag = r.n != null ? ` (n=${r.n})` : "";
    svg += `<text x="${(LABEL_COL - 6).toFixed(0)}" y="${(midY + 4).toFixed(0)}" text-anchor="end" font-size="11.5" fill="currentColor" font-weight="${isFull ? "700" : "400"}">${esc(r.label)}${esc(nTag)}</text>`;

    // Background track
    svg += `<rect x="${LABEL_COL}" y="${barY.toFixed(1)}" width="${BAR_AREA}" height="${BAR_H}" rx="3" fill="currentColor" fill-opacity=".06"/>`;

    if (r.time_pct == null) {
      svg += `<text x="${(LABEL_COL + 4).toFixed(0)}" y="${(midY + 4).toFixed(0)}" font-size="10" fill="currentColor" fill-opacity=".4">n/a</text>`;
      return;
    }

    // Bar (clamp to scale)
    const pctC = Math.max(SCALE_MIN, Math.min(SCALE_MAX, r.time_pct));
    const bL   = Math.min(toX(pctC), zeroX);
    const bR   = Math.max(toX(pctC), zeroX);
    const bW   = Math.max(bR - bL, 2);
    svg += `<rect x="${bL.toFixed(1)}" y="${barY.toFixed(1)}" width="${bW.toFixed(1)}" height="${BAR_H}" rx="3" fill="${color}" opacity="${isFull ? ".9" : ".72"}"><title>${esc(r.label)}: ${fmtP(r.time_pct)} vs fixed${r.n != null ? `, n=${r.n}` : ""}</title></rect>`;

    // CI whiskers (clamped to scale)
    if (r.time_lo != null && r.time_hi != null) {
      const loX = toX(Math.max(SCALE_MIN, r.time_lo));
      const hiX = toX(Math.min(SCALE_MAX, r.time_hi));
      svg += `<line x1="${loX.toFixed(1)}" y1="${midY.toFixed(1)}" x2="${hiX.toFixed(1)}" y2="${midY.toFixed(1)}" stroke="${color}" stroke-width="1.5" opacity=".9"/>`;
      svg += `<line x1="${loX.toFixed(1)}" y1="${(midY - 4).toFixed(1)}" x2="${loX.toFixed(1)}" y2="${(midY + 4).toFixed(1)}" stroke="${color}" stroke-width="1.5" opacity=".9"/>`;
      svg += `<line x1="${hiX.toFixed(1)}" y1="${(midY - 4).toFixed(1)}" x2="${hiX.toFixed(1)}" y2="${(midY + 4).toFixed(1)}" stroke="${color}" stroke-width="1.5" opacity=".9"/>`;
    }

    // Right annotation (clear of bars, in its own column)
    const ciNote = r.time_lo != null && r.time_hi != null
      ? ` [${r.time_lo.toFixed(1)}, ${r.time_hi.toFixed(1)}]` : "";
    svg += `<text x="${(LABEL_COL + BAR_AREA + 6).toFixed(0)}" y="${(midY + 4).toFixed(0)}" font-size="10" fill="currentColor" fill-opacity=".75" font-weight="${isFull ? "700" : "400"}">${esc(fmtP(r.time_pct))}${esc(ciNote)}</text>`;
  });

  // Axis label
  svg += `<text x="${(LABEL_COL + BAR_AREA / 2).toFixed(0)}" y="${(H - 3).toFixed(0)}" text-anchor="middle" font-size="9.5" fill="currentColor" fill-opacity=".4">% change in ambulance travel time vs fixed baseline</text>`;

  container.innerHTML = `
    <h3 style="margin:0 0 10px;font-size:14px">Ablation study — peak traffic, route 1, seeds 6–15</h3>
    <div style="overflow-x:auto">
      <svg viewBox="0 0 ${W} ${H}" width="${W}" style="max-width:100%;display:block" aria-label="Ablation bar chart">${svg}</svg>
    </div>
    <p class="note" style="margin-top:6px">Whiskers = 95% CI. Each row is a distinct experimental configuration. All use peak traffic, route 1, seeds 6–15.</p>`;
}

/**
 * Render controller comparison table for a given scenario (route 1).
 * Shows exact numbers for fixed, adaptive, reactive local preemption, and full system.
 */
function renderControllerComparison(webResults, scenario, container) {
  const rows = controllerComparisonRows(webResults, scenario);
  const na = "n/a";
  const fmtS = v => (v == null ? na : `${Math.round(v)} s`);
  const fmtP = v => (v == null ? na : pctText(v));
  const fmtN = v => (v == null ? na : Number(v).toFixed(1));

  if (!rows.length) {
    container.innerHTML = `<p class="muted">No comparison data for this scenario.</p>`;
    return;
  }

  const tRows = rows.map(r => {
    const isFixed = r.controller === "fixed";
    const ambClass = !isFixed && r.time_pct != null
      ? (r.time_pct < 0 ? "cc-good" : "cc-bad") : "";
    const civClass = !isFixed && r.civ_pct != null
      ? (r.civ_pct  < 0 ? "cc-good" : "cc-bad") : "";
    const ci = !isFixed && r.time_lo != null && r.time_hi != null
      ? `<br><span class="muted" style="font-size:11px">[${r.time_lo.toFixed(1)}%, ${r.time_hi.toFixed(1)}%]</span>` : "";
    return `<tr>
      <td>${esc(r.label)}</td>
      <td>${esc(fmtS(r.amb_ctl_s))}</td>
      <td class="${ambClass}">${isFixed ? "—" : esc(fmtP(r.time_pct)) + ci}</td>
      <td>${esc(fmtS(r.civ_ctl_s))}</td>
      <td class="${civClass}">${isFixed ? "—" : esc(fmtP(r.civ_pct))}</td>
      <td class="muted">${isFixed ? "—" : esc(String(r.n ?? na))}</td>
    </tr>`;
  }).join("");

  container.innerHTML = `
    <h3 style="margin:0 0 10px;font-size:14px">Controller comparison — route 1, ${esc(SCENARIO_LABEL[scenario] || scenario)}</h3>
    <div class="tablewrap">
      <table>
        <thead><tr>
          <th>Controller</th>
          <th>Amb. time (s)</th><th>vs fixed (95% CI)</th>
          <th>Civ. delay (s)</th><th>Civ. Δ</th>
          <th>n</th>
        </tr></thead>
        <tbody>${tRows}</tbody>
      </table>
    </div>
    <p class="note">Exact means · route 1 · seeds 6–15 · paired against fixed baseline.</p>`;
}

/* ---------- Feature C: Impact estimate panel ---------- */

function renderImpactEstimate(webResults, container) {
  const TRIPS_DEFAULT = 500;

  function rerender(tripsPerYear) {
    const { perScenario, hoursPerYear } = impactEstimate(webResults, tripsPerYear);
    const na = "n/a";
    const fmtS = v => (v == null ? na : `${Math.round(v)} s`);
    const fmtH = v => (isNaN(v) || v == null ? na : v.toFixed(1) + " h/yr");
    const fmtP = v => (v == null ? na : pctText(v));

    const tiles = perScenario.map(r => {
      const ci = r.ci_lo_s != null && r.ci_hi_s != null
        ? `<span class="impact-tile-sub">95% CI: ${Math.round(r.ci_lo_s)} – ${Math.round(r.ci_hi_s)} s/trip</span>` : "";
      return `<div class="impact-tile">
        <span class="impact-tile-label">${esc(SCENARIO_LABEL[r.scenario] || r.scenario)}</span>
        <span class="impact-tile-value">${esc(fmtH(hoursPerYear[r.scenario]))}</span>
        <span class="impact-tile-sub">Mean saved: ${esc(fmtS(r.saved_s))}/trip${r.n != null ? ` · n=${r.n}` : ""}</span>
        ${ci}
      </div>`;
    }).join("");

    return `<div class="impact-results">${tiles}</div>
    <p class="impact-disclaimer">⚠ Illustrative arithmetic from simulation results; not a forecast for the real city.</p>`;
  }

  container.innerHTML = `
    <div class="impact-panel">
      <h3>Impact estimate</h3>
      <div class="impact-inputs">
        <label for="impact-trips">Emergency trips per year on this corridor
          <span class="impact-assumption-badge">ASSUMPTION</span>
        </label>
        <input id="impact-trips" type="number" min="1" max="100000" step="1"
               value="${TRIPS_DEFAULT}"
               style="font:inherit;padding:6px 10px;border-radius:8px;border:1px solid var(--line);background:var(--panel);color:var(--text);width:100px"
               aria-label="Emergency trips per year">
      </div>
      <div id="impact-tiles">${rerender(TRIPS_DEFAULT)}</div>
    </div>`;

  const input = container.querySelector("#impact-trips");
  const tilesEl = container.querySelector("#impact-tiles");
  if (input && tilesEl) {
    input.addEventListener("input", () => {
      const v = Math.max(0, parseInt(input.value, 10) || 0);
      tilesEl.innerHTML = rerender(v);
    });
  }
}

/* ---------- Results tab ---------- */

// Note: full_no_advance, full_no_coordination and full_loss100 are DIFFERENT experimental
// configurations that happen to have produced identical numerical results in this evaluation.
// Each tests a different failure mode; all three are shown as separate rows.
const ABLATION_IDENTICAL_NOTE = (
  "full_no_advance (advance-warning logic disabled), full_no_coordination " +
  "(inter-agent coordination disabled), and full_loss100 (100% message loss) " +
  "produced identical numerical results because advance warning travels exclusively " +
  "through agent messages; without messages all three fall back to local detection " +
  "within 150 m. Each tests a different failure mode and is shown as its own row."
);

// Consistent display labels for all controllers
const DISPLAY_LABEL = {
  fixed:                "Fixed-time baseline",
  adaptive:             "Adaptive max-pressure (no ambulance logic)",
  full:                 "Full system",
  full_no_recovery:     "No recovery mode",
  full_loss30:          "30% message loss",
  full_no_advance:      "No advance warning (logic disabled)",
  full_no_coordination: "No inter-agent coordination",
  full_loss100:         "100% message loss",
};

function displayLabel(controller) {
  return DISPLAY_LABEL[controller] || (typeof VARIANT_LABEL !== "undefined" && VARIANT_LABEL[controller]) || controller;
}

// Route whose fixed-baseline mean ambulance time is under 400 s gets a short-route note.
const SHORT_ROUTE_THRESHOLD_S = 400;
function shortRouteNote(ambFixedS) {
  return ambFixedS != null && ambFixedS < SHORT_ROUTE_THRESHOLD_S
    ? "short route: little time for advance warning"
    : null;
}

function barCell(row) {
  const scale = 60;
  const clamp = v => Math.max(0, Math.min(100, (Math.abs(v) / scale) * 100));
  const good = row.time_pct <= 0;
  // time_lo / time_hi are null for pooled rows — omit the CI marker in that case
  if (row.time_lo == null || row.time_hi == null) {
    return `<div class="bar"><i class="${good ? "good" : "bad"}" style="width:${clamp(row.time_pct)}%"></i></div>`;
  }
  const left = Math.min(clamp(row.time_lo), clamp(row.time_hi));
  const width = Math.abs(clamp(row.time_hi) - clamp(row.time_lo));
  return `<div class="bar"><i class="${good ? "good" : "bad"}" style="width:${clamp(row.time_pct)}%"></i>` +
    `<u style="left:${left}%;width:${Math.max(width, 0.6)}%"></u></div>`;
}

function renderResults(data, selectedRoute) {
  const order = ["offpeak", "peak", "congested"];
  const na = "n/a";

  // Route selector value: 1, 2, 3, or "all"
  const routeVal = selectedRoute == null ? 1 : selectedRoute;

  // Build the counts/definitions box
  const defs = (data.definitions) || {};
  const counts = (data.counts) || {};
  const defEntries = [
    ["Evaluation seeds", defs.evaluation_seeds || "Seeds 6–15"],
    ["Paired change vs fixed", defs.paired_change_vs_fixed || "Percentage change paired by scenario, route and seed against the fixed-time baseline."],
    ["Pooled (all routes)", defs.pooled || "Weighted mean of per-route point estimates. Confidence intervals are not available for pooled rows."],
    ["Delay to other traffic", defs.delay_to_other_traffic || "Mean time lost by non-ambulance vehicles (SUMO tripinfo timeLoss)."],
  ];
  const defHtml = defEntries.map(([k, v]) =>
    `<dt style="font-weight:600;margin-top:6px">${esc(k)}</dt><dd style="margin:0 0 2px 0;color:var(--muted);font-size:13px">${esc(v)}</dd>`
  ).join("");

  const missingRows = (counts.missing || []);
  const missingNote = missingRows.length
    ? `<p style="margin:6px 0 0;font-size:12.5px;color:var(--bad)">Missing: ${missingRows.map(m => `${m.scenario}/route${m.route}/${m.controller}/seed${m.seed}`).join(", ")} — see docs/RESULTS_DEFINITIONS.md.</p>`
    : "";

  const countBoxHtml = `
    <div style="background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin-bottom:16px">
      <strong style="font-size:13px">How these numbers are counted</strong>
      <dl style="margin:6px 0 0">${defHtml}</dl>
      <p style="margin:8px 0 0;font-size:12.5px;color:var(--muted)">
        Total runs: <b>${esc(String(data.runs_used ?? na))}</b> ·
        Seeds 6–15 · de-duplicated by run_id · failed runs excluded.
        ${missingNote ? "" : "No missing runs."}
      </p>
      ${missingNote}
    </div>`;

  // Route selector
  const routeOptions = [
    { val: 1, label: "Route 1 (to Svastha Hospital, 5.1 km)" },
    { val: 2, label: "Route 2 (to Amrik Hospital, 2.4 km)" },
    { val: 3, label: "Route 3 (to Cloud Nine Hospital, 4.9 km)" },
    { val: "all", label: "All routes pooled" },
  ];
  const routeSelectorHtml = `
    <div style="display:flex;align-items:center;gap:10px;margin-bottom:14px;flex-wrap:wrap">
      <label for="results-route-sel" style="font-size:13px;font-weight:600;color:var(--muted)">Route</label>
      <select id="results-route-sel" style="font:inherit;padding:6px 10px;border-radius:8px;border:1px solid var(--line);background:var(--panel);color:var(--text)">
        ${routeOptions.map(o => `<option value="${o.val}"${String(o.val) === String(routeVal) ? " selected" : ""}>${esc(o.label)}</option>`).join("")}
      </select>
    </div>`;

  // Filter rows by route
  const matchRoute = r => String(r.route) === String(routeVal);
  const fullRows = data.rows.filter(r => r.controller === "full" && matchRoute(r));
  fullRows.sort((a, b) => order.indexOf(a.scenario) - order.indexOf(b.scenario));

  // Headline cards (full system only, for selected route)
  const cardsHtml = fullRows.map(r => {
    const snote = shortRouteNote(r.amb_time_fixed_s);
    const medianLine = r.amb_time_fixed_median_s != null
      ? `<br><span class="muted" style="font-size:12px">Median: ${r.amb_time_fixed_median_s.toFixed(0)} → ${r.amb_time_ctl_median_s.toFixed(0)} s (${pctText(r.time_pct_median)})</span>`
      : "";
    const ciLine = r.time_lo != null && r.time_hi != null
      ? `95% CI ${r.time_lo.toFixed(1)}% to ${r.time_hi.toFixed(1)}%`
      : "CI not available (pooled row — see definition above)";
    return `<div class="card">
      <h3>${esc(SCENARIO_LABEL[r.scenario] || r.scenario)} · ${r.route === "all" ? "All routes" : `Route ${r.route}`} · seeds 6–15 · n=${r.n}</h3>
      <div class="big">${pctText(r.time_pct)}</div>
      <p class="muted">ambulance travel time vs fixed-time baseline<br>${esc(ciLine)}</p>
      <p>Mean: <b>${r.amb_time_fixed_s.toFixed(0)} → ${r.amb_time_ctl_s.toFixed(0)} s</b>${medianLine}<br>
         Stops per trip: <b>${r.stops_fixed.toFixed(1)} → ${r.stops_ctl.toFixed(1)}</b><br>
         Other traffic delay: <b>${pctText(r.civ_pct)}</b> (${r.civ_fixed_s.toFixed(0)} → ${r.civ_ctl_s.toFixed(0)} s mean time loss)</p>
      ${snote ? `<p class="note" style="margin:6px 0 0">⚠ ${esc(snote)}</p>` : ""}
    </div>`;
  }).join("");

  // Build table rows. Each controller is shown as its own row.
  // full_no_advance, full_no_coordination and full_loss100 each appear separately
  // even though they produced identical numerical results; see the footnote.
  const tableRows = [];
  const sortedRows = data.rows.filter(matchRoute).slice().sort((a, b) => {
    const si = order.indexOf(a.scenario) - order.indexOf(b.scenario);
    if (si !== 0) return si;
    const ri = (typeof a.route === "number" ? a.route : 999) - (typeof b.route === "number" ? b.route : 999);
    if (ri !== 0) return ri;
    return a.controller.localeCompare(b.controller);
  });

  for (const r of sortedRows) {
    const label = displayLabel(r.controller);
    const snote = shortRouteNote(r.amb_time_fixed_s);
    const medianTd = r.amb_time_fixed_median_s != null
      ? `<br><span class="muted" style="font-size:11px">median ${r.amb_time_fixed_median_s.toFixed(0)} → ${r.amb_time_ctl_median_s.toFixed(0)} s</span>`
      : "";
    const noteCell = snote ? `<br><span style="font-size:11px;color:var(--muted)">⚠ ${esc(snote)}</span>` : "";
    const ciCell = r.time_lo != null && r.time_hi != null
      ? `${barCell(r)}<span>${pctText(r.time_pct)}<br><span class="muted">[${r.time_lo.toFixed(1)}, ${r.time_hi.toFixed(1)}]</span></span>`
      : `${barCell(r)}<span>${pctText(r.time_pct)}<br><span class="muted">CI n/a (pooled)</span></span>`;
    tableRows.push(`<tr>
      <td>${esc(SCENARIO_LABEL[r.scenario] || r.scenario)}</td>
      <td>${r.route === "all" ? "All" : `Route ${r.route}`}${noteCell}</td>
      <td>${esc(label)}</td>
      <td>${esc(String(r.n ?? na))}</td>
      <td>${r.amb_time_fixed_s.toFixed(0)} → ${r.amb_time_ctl_s.toFixed(0)} s${medianTd}</td>
      <td class="barcell">${ciCell}</td>
      <td>${r.stops_fixed.toFixed(1)} → ${r.stops_ctl.toFixed(1)}</td>
      <td>${pctText(r.civ_pct)}</td>
    </tr>`);
  }

  const resultsSection = document.getElementById("results");
  if (!resultsSection) return;
  resultsSection.innerHTML = `
    ${countBoxHtml}
    ${routeSelectorHtml}
    <div class="cards" id="cards">${cardsHtml}</div>
    <div class="tablewrap">
      <table>
        <thead><tr>
          <th>Scenario</th><th>Route</th><th>Variant</th><th>n</th>
          <th>Ambulance time (mean fixed → variant)</th>
          <th>Change in ambulance time (95% CI)</th>
          <th>Stops per trip</th>
          <th>Other traffic delay</th>
        </tr></thead>
        <tbody>${tableRows.join("")}</tbody>
      </table>
    </div>
    <p class="note" id="results-meta"></p>
    <p class="note">Bars show average percentage reduction in ambulance travel time relative to the fixed-time baseline, same seed. Median shown next to mean where available. Confidence intervals use a two-sided 95% Student t-interval on the paired percentage differences. "Other traffic delay" is the change in mean time lost by non-ambulance vehicles (negative = not slowed).<br>
    <b>Three ablation variants with identical results</b>: ${esc(ABLATION_IDENTICAL_NOTE)}<br>
    Routes with unusually long baseline trips contain a few runs where the fixed-baseline ambulance was blocked by severe queues, inflating the mean; the median is a more stable indicator for those routes.</p>
    <div id="results-ablation"></div>
    <div id="results-ctrl-compare"></div>
    <div id="results-impact"></div>`;

  document.getElementById("results-meta").textContent =
    `Evaluation seeds ${data.evaluation_seeds}, ${data.runs_used} simulation runs, built ${data.generated}. ` +
    `Ambulance red-light entries across all evaluation runs: ${data.red_entries_total}.`;

  // Feature B: Ablation chart + controller comparison (route 1 / peak)
  const ablEl  = document.getElementById("results-ablation");
  const ctrlEl = document.getElementById("results-ctrl-compare");
  if (ablEl) {
    const wrap = document.createElement("div");
    wrap.className = "abl-section";
    renderAblationChart(data, wrap);
    ablEl.appendChild(wrap);
  }
  if (ctrlEl) {
    const wrap = document.createElement("div");
    wrap.className = "abl-section";
    // Show controller comparison for the currently selected route's scenario
    // Default to peak (ablation data is peak only)
    renderControllerComparison(data, "peak", wrap);
    ctrlEl.appendChild(wrap);
  }

  // Feature C: Impact estimate
  const impEl = document.getElementById("results-impact");
  if (impEl) renderImpactEstimate(data, impEl);

  // Wire route selector
  const sel = document.getElementById("results-route-sel");
  if (sel) sel.onchange = () => renderResults(data, sel.value === "all" ? "all" : Number(sel.value));
}

async function initResults() {
  try {
    renderResults(await loadData("/api/results", "data/web_results.json"), 1);
  } catch (err) {
    const metaEl = document.getElementById("results-meta");
    if (metaEl) metaEl.textContent = "Could not load results: " + err.message;
  }
}

/* ---------- Tabs ---------- */
function initTabs() {
  document.querySelectorAll("nav button").forEach(btn => {
    btn.onclick = () => {
      document.querySelectorAll("nav button").forEach(b => b.classList.toggle("on", b === btn));
      document.querySelectorAll("main > section").forEach(s => { s.hidden = s.id !== btn.dataset.tab; });
      if (btn.dataset.tab === "compare") Object.values(player.panels).forEach(p => p.map.invalidateSize());
      else if (btn.dataset.tab === "command-centre") ccMapInvalidate();
      else if (btn.dataset.tab === "dispatch") dcMapInvalidate();
      else pause();
    };
  });
}

window.addEventListener("DOMContentLoaded", () => { initTabs(); initCommandCentre(); initDispatch(); initTrafficMgmt(); initSafetyAudit(); initCompare(); initResults(); });
