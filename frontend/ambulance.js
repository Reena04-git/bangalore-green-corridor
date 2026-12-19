/* Ambulance marker: a clear red dot with a cross and a direction arrow.
   Replaces the rotated emoji. Self-contained: injects its own CSS.
   Usage from app.js:  updateAmbulance(panel, lat, lon, nextLat, nextLon, stopped)  and  resetAmbulance(panel)  */
(function () {
  const css = `
  .amb-marker { background: none; border: 0; }
  .amb-wrap { position: relative; width: 36px; height: 36px; }
  .amb-arrow { position: absolute; inset: 0; transform-origin: 50% 50%; }
  .amb-arrow::before { content: ""; position: absolute; left: 50%; top: -2px; margin-left: -7px;
    border-left: 7px solid transparent; border-right: 7px solid transparent; border-bottom: 12px solid #d64545; }
  .amb-dot { position: absolute; left: 7px; top: 7px; width: 22px; height: 22px; border-radius: 50%;
    background: #d64545; border: 2px solid #fff; box-shadow: 0 1px 5px rgba(0,0,0,.55); color: #fff;
    font: 900 17px/18px system-ui, sans-serif; text-align: center; }
  .amb-marker.stopped .amb-dot { background: #6b7280; }
  .amb-marker.stopped .amb-arrow::before { border-bottom-color: #6b7280; }`;
  if (typeof document !== "undefined" && document.head) {
    const style = document.createElement("style");
    style.textContent = css;
    document.head.appendChild(style);
  }

  // Compass bearing in degrees (0 = north, 90 = east) from point 1 to point 2.
  function bearingDeg(lat1, lon1, lat2, lon2) {
    const toRad = d => (d * Math.PI) / 180;
    const dLon = toRad(lon2 - lon1);
    const y = Math.sin(dLon) * Math.cos(toRad(lat2));
    const x = Math.cos(toRad(lat1)) * Math.sin(toRad(lat2)) - Math.sin(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.cos(dLon);
    return (((Math.atan2(y, x) * 180) / Math.PI) + 360) % 360;
  }

  function metres(lat1, lon1, lat2, lon2) {
    const dLat = (lat2 - lat1) * 111320;
    const dLon = (lon2 - lon1) * 111320 * Math.cos((lat1 * Math.PI) / 180);
    return Math.hypot(dLat, dLon);
  }

  function makeIcon() {
    return L.divIcon({
      className: "amb-marker",
      html: '<div class="amb-wrap"><div class="amb-arrow"></div><div class="amb-dot">+</div></div>',
      iconSize: [36, 36], iconAnchor: [18, 18]
    });
  }

  function resetAmbulance(panel) {
    if (panel.amb) { panel.amb.remove(); panel.amb = null; }
    panel.bearing = 0;
  }

  // Creates the marker once, then only moves it and rotates the arrow (no icon re-creation, so no flicker).
  // The heading is kept while the ambulance is stopped, so the arrow never snaps back to north.
  function updateAmbulance(panel, lat, lon, nextLat, nextLon, stopped) {
    if (!panel.amb) {
      panel.amb = L.marker([lat, lon], { icon: makeIcon(), zIndexOffset: 1000, interactive: false }).addTo(panel.map);
    } else {
      panel.amb.setLatLng([lat, lon]);
    }
    if (nextLat != null && nextLon != null && metres(lat, lon, nextLat, nextLon) > 1.5) {
      panel.bearing = bearingDeg(lat, lon, nextLat, nextLon);
    }
    const el = panel.amb.getElement && panel.amb.getElement();
    if (el) {
      const arrow = el.querySelector(".amb-arrow");
      if (arrow) arrow.style.transform = `rotate(${(panel.bearing || 0).toFixed(0)}deg)`;
      el.classList.toggle("stopped", !!stopped);
    }
  }

  const api = { bearingDeg, updateAmbulance, resetAmbulance };
  if (typeof window !== "undefined") Object.assign(window, api);
  if (typeof module !== "undefined") module.exports = api;
})();
