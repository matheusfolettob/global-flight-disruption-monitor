// Global Flight Disruption Monitor dashboard. Same look as the first version (v0-legacy):
// D3 vector world map, dark by default. Reads the API only (same origin): /api/summary,
// /api/live, /api/events, /api/events/{id} and /api/flights/{id}/track. Refreshes every 30 s.
// All times are UTC. Airports are shown with IATA codes.
"use strict";

const REFRESH_MS = 30_000;
const STALE_MIN = 30; // highlight an alert without new data for more than 30 min

const STATE = {
  confirmed: ["Confirmed", "--confirmed"],
  possible: ["Possible", "--possible"],
  landed: ["Landed", "--landed"],
  closed: ["Closed", "--closed"],
};
const ORDER = ["confirmed", "possible", "landed"];
const KIND = { diversion: "Diversion", return_to_origin: "Return to origin" };
const BAND = { low: 1, medium: 2, high: 3 };
const BASIS = { inferred: "estimated", observed: "seen on the ground", provider: "reported by provider" };
const CLOSURE = { post_landing_window_elapsed: "30 min after landing", no_landing_reported: "No data for 3 h", dismissed: "Dismissed", route_corrected: "Route was wrong (corrected)" };
const ROUTE_SOURCE = { fr24: "checked with FR24", routebook: "routes file, unverified" };
const SOURCE = { opensky: "OpenSky", wingbits: "Wingbits", fr24: "FR24", aeroapi: "AeroAPI" };
const PLANE = "M0,-11 L2,-4 L10,1 L10,3 L2,1 L1.5,7 L4,9 L4,10.5 L0,9.5 L-4,10.5 L-4,9 L-1.5,7 L-2,1 L-10,3 L-10,1 L-2,-4 Z";
const MOON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5Z"/></svg>';
const SUN = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>';
const EMERGENCY = { "7500": "hijack", "7600": "radio failure", "7700": "emergency" };

// ---------------------------------------------------------------- helpers
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const iata = (a) => (a ? a.iata || a.icao : "—");
const code = (a) => esc(iata(a));
const hasPos = (a) => a && a.lat != null && a.lon != null;
const hm = (iso) => (iso ? new Date(iso).toISOString().slice(11, 16) + "Z" : "—");
const ago = (iso) => (iso ? Math.max(0, Math.round((Date.now() - new Date(iso)) / 60000)) : null);
const agoTxt = (m) => (m == null ? "—" : m < 1 ? "just now" : m < 60 ? `${m} min ago` : `${Math.floor(m / 60)} h ${m % 60} min ago`);
const sv = (s) => `var(${(STATE[s] || STATE.closed)[1]})`;
const stateName = (s) => (STATE[s] || [s])[0];
const flName = (x) => esc(x.flight_number || x.callsign || "—");
const nf = new Intl.NumberFormat("en-US");
const ll = (p) => [p.lon, p.lat];
const srcName = (s) => { if (!s) return ""; const base = s.replace(/-path$/, ""); return (SOURCE[base] || base) + (s.endsWith("-path") ? " (path)" : ""); };

async function api(path) {
  const r = await fetch(path, { cache: "no-store" });
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json();
}

const S = {
  summary: null,
  live: [],
  alerts: [],
  detail: null, // the alert open in the panel (its route is drawn on the map)
  focus: null, // a normal flight clicked on the map: { flight, track }
  onlyAlerts: false,
  tab: "live",
  fitted: false,
  trackDrawn: false,
};

// ---------------------------------------------------------------- theme and clock
function setTheme(light) {
  if (light) document.documentElement.dataset.theme = "light";
  else delete document.documentElement.dataset.theme;
  try { localStorage.setItem("theme", light ? "light" : "dark"); } catch (e) { /* private mode */ }
  $("theme").innerHTML = light ? MOON : SUN;
  document.querySelector('meta[name="theme-color"]').content = light ? "#EEF2F7" : "#0A1120";
}
$("theme").onclick = () => setTheme(document.documentElement.dataset.theme !== "light");
setTheme(document.documentElement.dataset.theme === "light");
const tickClock = () => { $("clock").textContent = new Date().toISOString().slice(11, 16) + "Z"; };
tickClock();
setInterval(tickClock, 10_000);

// ---------------------------------------------------------------- header and sources
function renderTop() {
  const s = S.summary;
  if (!s) return;
  const c = s.last_cycle;
  const stale = !c || Date.now() - new Date(c.started_at) > s.interval_seconds * 2500;
  $("dot").className = "dot" + (stale ? " bad" : "");
  $("sub").textContent = c
    ? `${stale ? "Stalled" : "Live"} · last cycle ${agoTxt(ago(c.started_at))} via ${srcName(c.source) || "no source"} · ${s.airlines.join(", ")}`
    : "No cycle yet: is the worker running?";
  const k = [
    ["Airborne now", c ? c.aircraft : 0, ""],
    ["Open alerts", s.open_events, s.open_events ? "alert" : ""],
    ["Flights today", s.flights_today, ""],
    ["Cycles 24 h", s.cycles_24h, ""],
  ];
  $("kpis").innerHTML = k.map(([l, v, cl]) => `<div class="kpi ${cl}"><label>${l}</label><b>${nf.format(v ?? 0)}</b></div>`).join("");
  const fmt = (x, v) => (x.unit === "usd" ? "US$ " + Number(v).toFixed(2) : nf.format(Math.round(v)));
  const errs = c ? Object.entries(c.errors || {}) : [];
  $("sources").innerHTML = `<h2>Sources · spending</h2>` + s.spend.map((x) => {
    const pct = x.limit ? Math.min(100, (x.used / x.limit) * 100) : 0;
    return `<span class="src-item"><b>${esc(SOURCE[x.source] || x.source)}</b>${x.configured ? "" : ' <span class="upd">(no key)</span>'}
      <span class="src-bar"><i class="${pct > 80 ? "hot" : ""}" style="width:${pct.toFixed(1)}%"></i></span>
      <span class="src-num">${fmt(x, x.used)} / ${fmt(x, x.limit)} ${x.unit === "usd" ? "" : esc(x.unit)} · ${esc(x.period)}</span></span>`;
  }).join("") + routeChecks(s) + (errs.length ? `<span class="err">Last cycle: ${errs.map(([k, v]) => `${esc(k)}: ${esc(v)}`).join(" · ")}</span>` : "");
}

function routeChecks(s) {
  const r = s.route_checks_24h;
  if (!r) return "";
  return `<span class="src-item" title="Suspects checked with FR24 before any alert (B11), last 24 h"><b>Route checks</b>
    <span class="src-num">${r.routes_checked} checked · ${r.routes_corrected} corrected · ${r.held} held · 24 h</span></span>`;
}

// ---------------------------------------------------------------- alert center
function meter(a) {
  if (a.basis !== "inferred") return `<span class="tag ok">${esc(BASIS[a.basis] || a.basis)}</span>`;
  const n = BAND[a.band] || 0;
  return `<span class="meter" title="Confidence ${esc(a.band)}">${[1, 2, 3].map((i) => `<s class="${i <= n ? "on" : ""}"></s>`).join("")}<span>${esc(a.band)}</span></span>`;
}
function card(a) {
  const m = ago(a.last_data_at), stale = m == null || m > STALE_MIN;
  const right = a.kind === "return_to_origin" ? `<span class="tag rto">return to origin</span>`
    : `<span class="route">${esc(a.origin || "?")} → <s>${esc(a.planned || "?")}</s></span>`;
  const ap = a.candidate_ap;
  const to = a.airport ? `<b>${esc(a.airport)}</b> ${esc(ap && ap.name ? ap.name : "")}` : "<b>—</b>";
  return `<li><button class="card" data-id="${a.id}" style="--state:${sv(a.state)}">
    <div class="row"><span class="flight">${flName(a)}</span>${right}</div>
    <div class="row"><span class="to">${a.state === "landed" ? "Landed at" : "Heading to"} ${to}</span>${a.airport ? meter(a) : ""}</div>
    <div class="row"><span class="upd ${stale ? "is-stale" : ""}">${stale ? "⚠ no new data, " : "updated "}${agoTxt(m)}</span><span class="upd">opened ${hm(a.opened_at)}</span></div>
  </button></li>`;
}
function renderCenter() {
  if (S.detail) return renderDetail();
  const c = $("center");
  if (!S.alerts.length) {
    c.innerHTML = `<div class="ch"><h2>Alert center</h2><span>none open</span></div><div class="empty">No diversions in progress right now. Every monitored flight is heading to its planned destination; they are all on the map.</div>`;
    return;
  }
  const groups = ORDER.map((s) => [s, S.alerts.filter((a) => a.state === s)]).filter((g) => g[1].length);
  c.innerHTML = `<div class="ch"><h2>Alert center</h2><span>${S.alerts.length} open</span></div>
    <div class="scroll">${groups.map(([s, list]) => `<section class="group" style="--state:${sv(s)}"><h3>${stateName(s)}<span>${list.length}</span></h3>
      <ul class="alerts">${list.map(card).join("")}</ul></section>`).join("")}</div>`;
}
$("center").addEventListener("click", (e) => {
  const b = e.target.closest(".card");
  if (b) location.hash = "alert-" + b.dataset.id;
  if (e.target.closest(".back")) location.hash = "";
});

function renderDetail() {
  const a = S.detail, ap = a.airports;
  const est = a.basis === "inferred";
  const rows = [
    ["Type", KIND[a.kind] || a.kind],
    ["Airport", `${esc(a.airport || "—")} · ${esc(BASIS[a.basis] || a.basis)}`],
    ["Confidence", `${esc(a.band)} (${a.confidence})`],
    ["Callsign", esc(a.callsign)],
    ["Transponder", esc(a.registration_hex || "—")],
    ["Opened", hm(a.opened_at)],
    a.confirmed_at && ["Confirmed", hm(a.confirmed_at)],
    a.landed && ["Landed", `${esc(a.landed)} · ${hm(a.landed_at)}`],
    a.closed_at && ["Closed", `${hm(a.closed_at)} · ${esc(CLOSURE[a.closure] || a.closure || "")}`],
    ["Last data", agoTxt(ago(a.last_data_at))],
  ].filter(Boolean);
  const hist = (a.history || []).slice().reverse();
  $("center").innerHTML = `<div class="ch"><button class="back">← All alerts</button><span class="pill" style="--state:${sv(a.state)}">${stateName(a.state)}</span></div>
  <div class="scroll" style="--state:${sv(a.state)}">
    <div class="dhead">
      <div><div class="flight">${flName(a)}</div><div class="type">${esc(KIND[a.kind] || a.kind)}</div></div>
      <div class="legs">
        <div class="leg"><b>${code(ap.origin)}</b><span>${esc(ap.origin && ap.origin.name || "Origin")}</span></div>
        <svg class="arc" viewBox="0 0 64 22"><path d="M2 20 Q32 -6 62 20" fill="none" stroke="var(--line-2)" stroke-width="1.5" stroke-dasharray="3 3"/></svg>
        <div class="leg r ${est ? "est" : ""}"><b>${code(ap.candidate)}</b><span>${esc(ap.candidate && ap.candidate.name || (est ? "Estimated" : "Diverted to"))}</span></div>
      </div>
      <div class="planned-note">Planned destination: <s>${code(ap.planned)}</s> ${esc(ap.planned && ap.planned.name || "")}</div>
    </div>
    <dl class="facts">${rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}</dl>
    <div class="sect"><h4>Timeline</h4><ol class="tl">${hist.length ? hist.map((h) => `<li style="--state:${sv(h.state)}"><time>${hm(h.at)}</time><i class="node"></i><div><b>${stateName(h.state)}${h.airport ? " · " + esc(h.airport) : ""}</b><p>${esc((h.reasons || []).join("; "))}</p></div></li>`).join("") : "<li><time></time><i></i><div><p>No changes yet</p></div></li>"}</ol></div>
    <div class="sect"><h4>Evidence</h4><ul class="ev">${(a.evidence || []).map((x) => `<li><span class="src">${esc(srcName(x.source) || "—")}</span><span>${esc(x.description)}</span><time>${hm(x.at)}</time></li>`).join("") || "<li><span></span><span>None</span></li>"}</ul></div>
  </div>`;
}

// ---------------------------------------------------------------- map (D3, same as v0-legacy)
const M = { svg: null, root: null, base: null, over: null, proj: null, path: null, zoom: null, world: null, W: 0, H: 0, k: 1 };

function initMap(world) {
  M.world = world;
  const host = $("map");
  M.svg = d3.select(host).insert("svg", ":first-child").attr("role", "img").attr("aria-label", "Flight map");
  M.root = M.svg.append("g");
  M.base = M.root.append("g");
  M.over = M.root.append("g");
  M.proj = d3.geoMercator();
  M.path = d3.geoPath(M.proj);
  M.zoom = d3.zoom().scaleExtent([1, 160]).on("zoom", (ev) => {
    M.k = ev.transform.k;
    M.root.attr("transform", ev.transform);
    M.over.selectAll(".cs").attr("transform", function () { return `translate(${this.dataset.x},${this.dataset.y}) scale(${1 / M.k})`; });
    hidePopup();
  });
  M.svg.call(M.zoom).on("click", (e) => { if (!e.target.closest(".plane")) clearFocus(); });
  $("zin").onclick = () => M.svg.transition().call(M.zoom.scaleBy, 1.6);
  $("zout").onclick = () => M.svg.transition().call(M.zoom.scaleBy, 1 / 1.6);
  $("zfit").onclick = () => fit(true);
  new ResizeObserver(() => { layoutMap(); fit(false); }).observe(host);
  layoutMap();
}

function layoutMap() {
  const host = $("map");
  if (!M.svg || !host.clientWidth) return;
  M.W = host.clientWidth;
  M.H = host.clientHeight;
  // Fixed projection over the whole world; framing is done by zooming.
  M.proj.fitExtent([[0, 0], [M.W, M.H]], { type: "MultiPoint", coordinates: [[-180, -56], [180, -56], [-180, 78], [180, 78]] });
  const [[wx0, wy0], [wx1, wy1]] = [M.proj([-180, 78]), M.proj([180, -56])];
  M.zoom.translateExtent([[Math.min(wx0, 0), Math.min(wy0, 0)], [Math.max(wx1, M.W), Math.max(wy1, M.H)]]);
  M.base.selectAll("*").remove();
  M.base.append("path").attr("class", "grat").attr("d", M.path(d3.geoGraticule().step([10, 10])()));
  M.base.append("g").selectAll("path").data(M.world.features).join("path").attr("class", "land").attr("d", M.path);
  drawOverlay();
}

function cs(lon, lat, cls = "cs") {
  const [x, y] = M.proj([lon, lat]);
  return M.over.append("g").attr("class", cls).attr("data-x", x).attr("data-y", y).attr("transform", `translate(${x},${y}) scale(${1 / M.k})`);
}
function headingOf(pos, prev) {
  // Screen heading: the reported heading if given, otherwise from the track.
  const hdg = pos.heading;
  if (hdg != null) {
    const [x0, y0] = M.proj(ll(pos));
    const r = (hdg * Math.PI) / 180;
    const [x1, y1] = M.proj([pos.lon + Math.sin(r) * 0.1, pos.lat + Math.cos(r) * 0.1]);
    return (Math.atan2(y1 - y0, x1 - x0) * 180) / Math.PI + 90;
  }
  if (prev) {
    const [x0, y0] = M.proj(ll(prev)), [x1, y1] = M.proj(ll(pos));
    return (Math.atan2(y1 - y0, x1 - x0) * 180) / Math.PI + 90;
  }
  return 0;
}
function airportDot(ap) {
  if (!hasPos(ap)) return;
  const g = cs(ap.lon, ap.lat);
  g.append("circle").attr("class", "ap-dot").attr("r", 3.5);
  g.append("text").attr("class", "ap-label").attr("x", 7).attr("y", -6).text(iata(ap));
}
function candidateMark(ap, confirmed) {
  if (!hasPos(ap)) return;
  const g = cs(ap.lon, ap.lat);
  if (confirmed) g.append("circle").attr("r", 6).attr("fill", "var(--confirmed)").attr("stroke", "var(--sea)").attr("stroke-width", 2);
  else g.append("circle").attr("r", 10).attr("fill", "color-mix(in srgb, var(--possible) 12%, transparent)").attr("stroke", "var(--possible)").attr("stroke-width", 1.6).attr("stroke-dasharray", "3 3");
  g.append("text").attr("class", "ap-label hot").attr("x", 10).attr("y", 15).text(iata(ap));
}
function alertPlane(pos, prev, state, label, onClick, pulse) {
  const col = sv(state);
  const g = cs(pos.lon, pos.lat, "cs plane").attr("tabindex", 0).attr("role", "button").attr("aria-label", `${label}, ${stateName(state)}`);
  if (pulse) g.append("circle").attr("class", "ring pulse").attr("r", 14).attr("stroke", col);
  g.append("circle").attr("r", 14).attr("fill", `color-mix(in srgb, ${col} 18%, transparent)`);
  g.append("path").attr("d", PLANE).attr("fill", col).attr("stroke", "var(--sea)").attr("stroke-width", 1.2).attr("transform", `rotate(${headingOf(pos, prev)}) scale(.95)`);
  g.append("text").attr("class", "fl-label").attr("x", 17).attr("y", -8).attr("fill", col).text(label);
  if (onClick) g.on("click", (e) => { e.stopPropagation(); onClick(); }).on("keydown", (e) => { if (e.key === "Enter") onClick(); });
}
const line = (pts, cls) => { if (pts.length > 1) return M.over.append("path").attr("class", cls).attr("d", M.path({ type: "LineString", coordinates: pts })); };

function drawOverlay() {
  if (!M.svg || !M.W) return;
  M.over.selectAll("*").remove();
  if (S.detail) { $("nolive").hidden = true; return drawAlertOverlay(); }

  // airports of the open alerts: origin and planned destination (dot), candidate (its own mark)
  const cands = new Set(S.alerts.filter((a) => a.candidate_ap).map((a) => a.candidate_ap.icao));
  const aps = new Map();
  for (const a of S.alerts) for (const ap of [a.origin_ap, a.planned_ap]) if (ap && !cands.has(ap.icao)) aps.set(ap.icao, ap);
  for (const ap of aps.values()) airportDot(ap);
  for (const a of S.alerts) if (a.candidate_ap) candidateMark(a.candidate_ap, a.basis !== "inferred");

  // clicked flight: planned route (dashed) and the track flown so far
  const fo = S.focus && S.live.find((f) => f.flight_id === S.focus.flight.flight_id);
  if (fo) {
    if (hasPos(fo.origin_ap) && hasPos(fo.destination_ap)) line([ll(fo.origin_ap), ll(fo.destination_ap)], "planned");
    const pts = (S.focus.track || []).map(ll);
    pts.push(ll(fo));
    line(pts, "track");
    for (const ap of [fo.origin_ap, fo.destination_ap]) if (ap && !cands.has(ap.icao)) airportDot(ap);
  }
  // flights without an alert: small and translucent
  if (!S.onlyAlerts) for (const f of S.live) {
    if (f.event) continue;
    const age = ago(f.at) ?? 0;
    const g = cs(f.lon, f.lat, "cs plane normal" + (fo && fo.flight_id === f.flight_id ? " focused" : "")).attr("tabindex", 0).attr("role", "button").attr("aria-label", f.flight_number || f.callsign);
    g.append("circle").attr("class", "hit").attr("r", 10);
    g.append("path").attr("d", PLANE).attr("transform", `rotate(${headingOf(f)}) scale(.62)`).attr("opacity", Math.max(0.35, 1 - age / 30));
    g.append("title").text(`${f.flight_number || f.callsign} · ${f.origin || "?"} → ${f.destination || "?"}`);
    g.on("click", (e) => { e.stopPropagation(); focusFlight(f, e); });
  }
  $("nolive").hidden = S.live.length > 0 || !S.summary;
  // flights with an alert: larger, colored by phase, labelled with the flight number
  for (const f of S.live) {
    if (!f.event) continue;
    alertPlane(f, null, f.event, f.flight_number || f.callsign, () => { location.hash = "alert-" + f.event_id; }, f.event !== "landed");
  }
}

function drawAlertOverlay() {
  const a = S.detail, ap = a.airports;
  if (hasPos(ap.origin) && hasPos(ap.planned)) line([ll(ap.origin), ll(ap.planned)], "planned");
  const live = a.track.filter((p) => !String(p.source).endsWith("-path"));
  const path = a.track.filter((p) => String(p.source).endsWith("-path"));
  line(path.map(ll), "track path");
  const tp = line(live.map(ll), "track");
  if (tp && !S.trackDrawn && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
    const L = tp.node().getTotalLength();
    tp.attr("stroke-dasharray", `${L} ${L}`).attr("stroke-dashoffset", L).transition().delay(300).duration(900).attr("stroke-dashoffset", 0).on("end", () => tp.attr("stroke-dasharray", null));
  }
  S.trackDrawn = true;
  const cand = ap.candidate;
  for (const x of [ap.origin, ap.planned]) if (x && (!cand || x.icao !== cand.icao)) airportDot(x);
  if (cand) candidateMark(cand, a.basis !== "inferred");
  const last = live.at(-1), prev = live.at(-2);
  if (last && !last.on_ground && a.state !== "closed") alertPlane(last, prev, a.state, a.flight_number || a.callsign, null, a.state !== "landed");
}

function fit(animate) {
  if (!M.svg || !M.W) return;
  let pts;
  if (S.detail) {
    const ap = S.detail.airports;
    pts = [ap.origin, ap.planned, ap.candidate, ...S.detail.track].filter(hasPos).map(ll);
  } else {
    pts = S.live.map(ll);
    for (const a of S.alerts) for (const ap of [a.origin_ap, a.candidate_ap]) if (hasPos(ap)) pts.push(ll(ap));
  }
  let t = d3.zoomIdentity;
  if (pts.length) {
    const xy = pts.map((p) => M.proj(p));
    const [x0, x1] = d3.extent(xy, (p) => p[0]), [y0, y1] = d3.extent(xy, (p) => p[1]);
    const share = S.detail ? 0.6 : 0.8;
    const s = Math.max(1, Math.min(80, share / Math.max((x1 - x0 || 1) / M.W, (y1 - y0 || 1) / M.H, 0.02)));
    t = d3.zoomIdentity.translate(M.W / 2, M.H / 2).scale(s).translate(-(x0 + x1) / 2, -(y0 + y1) / 2);
  }
  (animate ? M.svg.transition().duration(750) : M.svg).call(M.zoom.transform, t);
}

// ---------------------------------------------------------------- popup of a clicked flight
function flightFacts(f) {
  const rows = [];
  const add = (k, v) => { if (v != null && v !== "") rows.push([k, v]); };
  add("Route", `${esc(f.origin || "?")} → ${esc(f.destination || "?")}`);
  add("Route from", f.route_source ? `<span class="${f.route_verified ? "" : "unv"}">${esc(ROUTE_SOURCE[f.route_source] || f.route_source)}</span>` : null);
  add("Callsign", esc(f.callsign));
  if (f.on_ground) add("Status", "on the ground");
  const vr = f.vertical_rate_fpm;
  const trend = vr == null || Math.abs(vr) < 300 ? "" : vr > 0 ? ` <span class="vr">▲ ${nf.format(Math.round(vr))} fpm</span>` : ` <span class="vr">▼ ${nf.format(Math.round(-vr))} fpm</span>`;
  add("Altitude", f.altitude_ft != null ? `${nf.format(Math.round(f.altitude_ft))} ft${trend}` : null);
  add("Speed", f.speed_kt != null ? `${Math.round(f.speed_kt)} kt` : null);
  add("Heading", f.heading != null ? `${Math.round(f.heading)}°` : null);
  if (f.squawk) add("Squawk", EMERGENCY[f.squawk] ? `<b class="sq">${esc(f.squawk)} · ${EMERGENCY[f.squawk]}</b>` : esc(f.squawk));
  add("Last data", `${agoTxt(ago(f.at))}${f.at ? ` · ${new Date(f.at).toISOString().slice(11, 19)}Z` : ""}${f.source ? ` · ${esc(srcName(f.source))}` : ""}`);
  return rows;
}
function showPopup(f, e) {
  const p = $("popup"), host = $("map").getBoundingClientRect();
  p.innerHTML = `<button class="x" aria-label="Close">×</button><div class="flight">${flName(f)}</div>
    <dl>${flightFacts(f).map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}</dl>`;
  p.hidden = false;
  p.style.left = Math.max(8, Math.min(e.clientX - host.left + 14, host.width - 274)) + "px";
  p.style.top = Math.max(8, Math.min(e.clientY - host.top + 14, host.height - p.offsetHeight - 10)) + "px";
  p.querySelector(".x").onclick = hidePopup;
}
function hidePopup() { $("popup").hidden = true; }

function focusFlight(f, e) {
  S.focus = { flight: f, track: null };
  showPopup(f, e);
  drawOverlay();
  loadFocusTrack();
}
async function loadFocusTrack() {
  const id = S.focus && S.focus.flight.flight_id;
  if (!id) return;
  try {
    const track = await api(`/api/flights/${id}/track`);
    if (!S.focus || S.focus.flight.flight_id !== id) return;
    S.focus.track = track;
    drawOverlay();
  } catch (err) { /* the planned route still shows */ }
}
function clearFocus() {
  hidePopup();
  if (!S.focus) return;
  S.focus = null;
  drawOverlay();
}

for (const [id, only] of [["c-all", false], ["c-alert", true]]) $(id).onclick = () => {
  S.onlyAlerts = only;
  $("c-all").setAttribute("aria-pressed", !only);
  $("c-alert").setAttribute("aria-pressed", only);
  hidePopup();
  drawOverlay();
};

// ---------------------------------------------------------------- history tab
async function loadHistory() {
  const list = await api("/api/events?status=recent");
  $("hcount").textContent = `${list.length} alert${list.length === 1 ? "" : "s"}`;
  $("hbody").innerHTML = list.length ? list.map((a) => `<tr data-id="${a.id}">
    <td>${esc((a.opened_at || "").slice(0, 10))} ${hm(a.opened_at)}</td><td>${flName(a)}</td>
    <td>${esc(a.origin || "?")} → <s>${esc(a.planned || "?")}</s></td><td>${esc(a.airport || "—")}</td>
    <td><span class="pill" style="--state:${sv(a.state)}">${stateName(a.state)}</span></td>
    <td>${esc(BASIS[a.basis] || a.basis)}</td><td>${a.closed_at ? hm(a.closed_at) : "—"}</td></tr>`).join("")
    : `<tr><td colspan="7" style="color:var(--muted)">No alerts in the last 7 days.</td></tr>`;
}
$("hbody").addEventListener("click", (e) => {
  const r = e.target.closest("tr[data-id]");
  if (r) { showTab("live"); location.hash = "alert-" + r.dataset.id; }
});
function showTab(t) {
  S.tab = t;
  for (const v of ["live", "hist", "cov", "xc"]) {
    $("view-" + v).hidden = t !== v;
    $("tab-" + v).setAttribute("aria-selected", t === v);
  }
  if (t === "hist") loadHistory().catch(() => {});
  else if (t === "cov") loadCoverage().catch(() => {});
  else if (t === "xc") loadCrosscheck().catch(() => {});
  else { layoutMap(); fit(false); }
}
$("tab-live").onclick = () => showTab("live");
$("tab-hist").onclick = () => showTab("hist");
$("tab-cov").onclick = () => showTab("cov");
$("tab-xc").onclick = () => showTab("xc");

// ---------------------------------------------------------------- crosscheck tab (B15)
const OUTCOME = {
  detected: ["Detected", "#3ECF8E"], late: ["Late", "var(--possible)"], missed: ["Missed", "var(--confirmed)"],
  false_alarm: ["False alarm", "var(--confirmed)"], ok: ["OK", "var(--closed)"],
};
const CAT = { diverted: "Diverted", returned: "Returned", normal: "Normal" };
const X = { day: null };
async function loadCrosscheck() {
  const runs = await api("/api/crosscheck");
  $("xcount").textContent = runs.length ? `${runs.length} day${runs.length === 1 ? "" : "s"}` : "";
  if (!runs.length) {
    $("xdays").innerHTML = `<div class="empty">No day checked yet. The first check runs after 03:00 UTC for the previous day (service "crosscheck").</div>`;
    return;
  }
  $("xdays").innerHTML = runs.map((r) => `<button class="xd ${X.day === r.day ? "sel" : ""}" data-day="${r.day}">
    <div class="row"><b>${esc(r.day)} · ${esc(r.airline)}</b><span class="upd">${nf.format(r.flights)} flights${r.complete ? "" : " · incomplete"}</span></div>
    <div class="xnums"><span>diverted ${r.diverted}</span><span>returned ${r.returned}</span>
      <span class="g">detected ${r.detected}</span><span class="y">late ${r.late}</span><span class="r">missed ${r.missed}</span><span class="r">false alarms ${r.false_alarms}</span></div>
    <div class="xnums"><span>coverage ${r.coverage_pct ?? "—"}%</span><span>${r.credits ?? "—"} FR24 credits</span></div>
  </button>`).join("");
  if (!X.day) X.day = runs[0].day;
  loadXDay(runs.find((r) => r.day === X.day) || runs[0]);
  X.runs = runs;
}
$("xdays").addEventListener("click", (e) => {
  const b = e.target.closest(".xd");
  if (!b) return;
  X.day = b.dataset.day;
  document.querySelectorAll(".xd").forEach((x) => x.classList.toggle("sel", x === b));
  loadXDay(X.runs.find((r) => r.day === X.day));
});
async function loadXDay(run) {
  const d = await api(`/api/crosscheck/${run.day}`);
  const events = run.diverted + run.returned;
  const leads = d.flights.filter((f) => f.outcome === "detected").map((f) => f.lead_minutes).sort((a, b) => a - b);
  const median = leads.length ? leads[Math.floor(leads.length / 2)] : null;
  const cb = d.coverage_buckets, tot = Object.values(cb).reduce((a, b) => a + b, 0) || 1;
  const seg = (v, col, label) => (v ? `<span style="width:${(v / tot) * 100}%;background:${col}" title="${label}: ${v}">${v / tot > 0.07 ? v : ""}</span>` : "");
  const rows = d.flights.map((f) => {
    const o = OUTCOME[f.outcome];
    return `<tr><td>${esc(f.flight || f.callsign)}<br><span class="upd">${esc(f.callsign || "")}</span></td>
      <td>${esc(f.origin || "?")} → <s>${f.category === "normal" ? "" : esc(f.planned || "?")}</s> ${esc(f.actual || "?")}<br><span class="upd">${esc(CAT[f.category])} · landed ${hm(f.landed_at)}</span></td>
      <td><span class="pill" style="--state:${o[1]}">${o[0]}</span></td>
      <td>${f.opened_at ? `${hm(f.opened_at)}${f.lead_minutes != null ? `<br><span class="upd">${f.lead_minutes > 0 ? f.lead_minutes + " min before landing" : Math.abs(f.lead_minutes) + " min after"}</span>` : ""}` : "—"}</td>
      <td>${f.event_airport ? `${esc(f.event_airport)} ${f.airport_right === true ? "✓" : f.airport_right === false ? "✗" : ""}` : "—"}</td>
      <td><span class="mini"><i style="width:${f.coverage_pct || 0}%"></i></span>${f.coverage_pct ?? 0}%<br><span class="upd">OS ${f.opensky_points} · WB ${f.wingbits_points}</span></td></tr>`;
  }).join("");
  $("xday").innerHTML = `<div class="ch"><h2>${esc(run.day)} · ${esc(run.airline)} · FR24 vs us</h2><span>${run.credits ?? "—"} credits</span></div>
    <div class="xkpis">
      <div><label>Diverted + returned (FR24)</label><b>${events}</b></div>
      <div><label>Detected before landing</label><b style="color:#3ECF8E">${run.detected}${events ? ` / ${events}` : ""}</b></div>
      <div><label>Median lead time</label><b>${median != null ? median + " min" : "—"}</b></div>
      <div><label>False alarms</label><b style="color:var(--confirmed)">${run.false_alarms}</b></div>
    </div>
    <div class="sect"><h4>How much of each flight our free sources saw (${nf.format(run.flights)} flights)</h4>
      <div class="cbar">${seg(cb["0"], "var(--confirmed)", "Not seen")}${seg(cb["1-49"], "var(--possible)", "1-49%")}${seg(cb["50-89"], "#74A9FF", "50-89%")}${seg(cb["90-100"], "#3ECF8E", "90-100%")}</div>
      <div class="xnums" style="margin-top:8px"><span class="r">not seen ${cb["0"]}</span><span class="y">1–49% ${cb["1-49"]}</span><span>50–89% ${cb["50-89"]}</span><span class="g">90–100% ${cb["90-100"]}</span></div>
    </div>
    <div class="sect"><h4>Diversions, returns and false alarms</h4>${rows ? `<table class="ht"><thead><tr><th>Flight</th><th>Route (FR24)</th><th>Result</th><th>Our alert</th><th>Our airport</th><th>Seen</th></tr></thead><tbody>${rows}</tbody></table>` : `<div class="empty">None that day. ${d.ok_flights} normal flights, no alert.</div>`}</div>`;
}
// ---------------------------------------------------------------- coverage tab: world map of cells (B13)
const CSTAT = {
  opensky_covers: ["OpenSky covers", "#3ECF8E"],
  wingbits_adds: ["Wingbits adds · collected", "#39C4D6"],
  unseen: ["Nobody sees", "#FF6A55"],
  unknown: ["Testing", "#F5C542"],
};
const C = { svg: null, root: null, base: null, cells: null, proj: null, path: null, zoom: null, data: null, sel: null, fitted: false };
const cstat = (c) => (c.status === "unknown" || (c.candidate && c.candidate !== c.status) ? "unknown" : c.status);

function initCovMap() {
  if (C.svg || !M.world) return;
  const host = $("covmap");
  C.svg = d3.select(host).insert("svg", ":first-child").attr("role", "img").attr("aria-label", "Coverage map");
  C.root = C.svg.append("g");
  C.base = C.root.append("g");
  C.cells = C.root.append("g");
  C.proj = d3.geoMercator();
  C.path = d3.geoPath(C.proj);
  C.zoom = d3.zoom().scaleExtent([1, 60]).on("zoom", (ev) => C.root.attr("transform", ev.transform));
  C.svg.call(C.zoom);
  $("czin").onclick = () => C.svg.transition().call(C.zoom.scaleBy, 1.6);
  $("czout").onclick = () => C.svg.transition().call(C.zoom.scaleBy, 1 / 1.6);
  $("czfit").onclick = () => covFit(true);
  new ResizeObserver(() => { covLayout(); covFit(false); }).observe(host);
  covLayout();
}
function covLayout() {
  const host = $("covmap");
  if (!C.svg || !host.clientWidth) return;
  const W = host.clientWidth, H = host.clientHeight;
  C.W = W; C.H = H;
  C.proj.fitExtent([[0, 0], [W, H]], { type: "MultiPoint", coordinates: [[-180, -56], [180, -56], [-180, 78], [180, 78]] });
  C.base.selectAll("*").remove();
  C.base.append("path").attr("class", "grat").attr("d", C.path(d3.geoGraticule().step([10, 10])()));
  C.base.append("g").selectAll("path").data(M.world.features).join("path").attr("class", "land").attr("d", C.path);
  drawCells();
}
function drawCells() {
  if (!C.svg || !C.data) return;
  const rows = C.data.scope.map((c) => {
    const [la0, lo0, la1, lo1] = c.bounds;
    const [x0, y0] = C.proj([lo0, Math.min(la1, 85)]), [x1, y1] = C.proj([lo1, Math.max(la0, -85)]);
    return { c, x: x0, y: y0, w: Math.max(0.5, x1 - x0), h: Math.max(0.5, y1 - y0) };
  });
  C.cells.selectAll("rect").data(rows, (d) => d.c.cell).join("rect")
    .attr("class", (d) => "cell" + (C.sel === d.c.cell ? " sel" : ""))
    .attr("x", (d) => d.x).attr("y", (d) => d.y).attr("width", (d) => d.w).attr("height", (d) => d.h)
    .attr("fill", (d) => CSTAT[cstat(d.c)][1]).attr("fill-opacity", (d) => (cstat(d.c) === "unknown" ? 0.35 : 0.5))
    .attr("stroke", (d) => CSTAT[cstat(d.c)][1])
    .on("click", (e, d) => { e.stopPropagation(); C.sel = d.c.cell; drawCells(); covPanel(); });
  $("covempty").hidden = rows.length > 0;
}
function covFit(animate) {
  if (!C.svg || !C.data || !C.data.scope.length) return;
  const xs = [], ys = [];
  for (const c of C.data.scope) {
    const [la0, lo0, la1, lo1] = c.bounds;
    for (const p of [C.proj([lo0, Math.min(la1, 85)]), C.proj([lo1, Math.max(la0, -85)])]) { xs.push(p[0]); ys.push(p[1]); }
  }
  const [x0, x1] = d3.extent(xs), [y0, y1] = d3.extent(ys);
  const k = Math.max(1, Math.min(40, 0.9 / Math.max((x1 - x0) / C.W, (y1 - y0) / C.H)));
  const t = d3.zoomIdentity.translate(C.W / 2, C.H / 2).scale(k).translate(-(x0 + x1) / 2, -(y0 + y1) / 2);
  (animate ? C.svg.transition().duration(750) : C.svg).call(C.zoom.transform, t);
}
function streak(c) {
  if (!c.candidate || c.candidate === c.status) return "";
  return `<span class="streak" title="${c.streak} of 3 agreeing tests">${[1, 2, 3].map((i) => `<s class="${i <= c.streak ? "on" : ""}"></s>`).join("")}</span>`;
}
function covPanel() {
  const d = C.data;
  if (!d) return;
  const n = (k) => d.by_status[k] || 0;
  const testing = d.scope.filter((c) => cstat(c) === "unknown").length;
  const lc = d.last_cycle || {};
  const kp = [
    ["Cells in scope", d.cells, null],
    ["Wingbits requests · 24 h", d.wingbits_requests_24h, null],
    [CSTAT.opensky_covers[0], n("opensky_covers") - d.scope.filter((c) => c.status === "opensky_covers" && cstat(c) === "unknown").length, CSTAT.opensky_covers[1]],
    [CSTAT.wingbits_adds[0], d.scope.filter((c) => c.status === "wingbits_adds").length, CSTAT.wingbits_adds[1]],
    [CSTAT.unseen[0], d.scope.filter((c) => c.status === "unseen" && cstat(c) !== "unknown").length, CSTAT.unseen[1]],
    [CSTAT.unknown[0], testing, CSTAT.unknown[1]],
  ];
  const head = `<div class="ch"><h2>Coverage scope</h2><span>${esc(Object.keys(d.by_reason).length ? "" : "")}updated ${d.updated_at ? hm(d.updated_at) : "—"}</span></div>
    <div class="ckpis">${kp.map(([l, v, col]) => `<div><label>${col ? `<i class="sw" style="--c:${col}"></i>` : ""}${l}</label><b>${nf.format(v || 0)}</b></div>`).join("")}</div>
    <div class="cnote">${lc.learning ? "Still learning: unknown cells are tested every 2 min (80 per request). " : ""}Last cycle: ${lc.collect || 0} cells collected, ${lc.probe || 0} tested${lc.stretch > 1 ? `, intervals ×${lc.stretch} to stay in the monthly plan` : ""}. Click a cell for details.</div>`;
  const c = C.sel && d.scope.find((x) => x.cell === C.sel);
  if (!c) { $("covpanel").innerHTML = head; return; }
  const mf = c.monitored_flights, r = c.last_result || {};
  const rows = [
    ["Why in scope", c.reason === "both" ? "routes and flights seen" : c.reason === "planned" ? "routes of the airlines" : "flights seen"],
    ["Airlines", esc(c.airlines.join(", ") || "—")],
    ["Routes crossing", nf.format(c.planned_routes)],
    ["Monitored flights / day", c.observed_per_day],
    [`Monitored flights · ${d.hours} h`, `${mf.only_opensky} only OS · ${mf.both} both · ${mf.only_wingbits} only WB`],
    ["OpenSky sees (all)", `${c.opensky_per_snapshot} per snapshot · ${c.opensky_low_per_snapshot} low`],
    ["Lost by OpenSky", `${c.lost} (${c.lost_low} low) · found again ${c.found}`],
    ["Last test", c.last_test_at ? `${hm(c.last_test_at)} · OS ${r.opensky ?? "—"} · WB ${r.wingbits ?? "—"} · only WB ${r.only_wingbits ?? "—"} (monitored ${r.monitored_only_wingbits ?? "—"})` : "not tested yet"],
    ["Tests", `${c.tests}${c.next_test_at ? ` · next ${hm(c.next_test_at)}` : ""}`],
  ];
  $("covpanel").innerHTML = head + `<div class="scroll"><div class="chead">
      <div class="flight">${esc(c.cell)}</div>
      <div><span class="pill" style="--state:${CSTAT[cstat(c)][1]}">${CSTAT[cstat(c)][0]}</span>${c.candidate && c.candidate !== c.status ? ` <span class="upd">→ ${esc((CSTAT[c.candidate] || [c.candidate])[0])}</span>${streak(c)}` : ""}</div>
      ${c.airports.length ? `<div class="aps">${c.airports.map(esc).join(" · ")}</div>` : ""}
    </div><dl class="facts">${rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}</dl></div>`;
}
async function loadCoverage() {
  C.data = await api("/api/scope?hours=24");
  initCovMap();
  drawCells();
  if (!C.fitted && C.data.scope.length) { covFit(false); C.fitted = true; }
  covPanel();
}

// ---------------------------------------------------------------- data and routing
async function loadDetail(id, refit) {
  S.detail = await api(`/api/events/${id}`);
  if (refit) S.trackDrawn = false;
  clearFocus();
  renderCenter();
  drawOverlay();
  if (refit) fit(true);
}
async function route() {
  const m = location.hash.match(/^#alert-(\d+)$/);
  if (m) {
    try { await loadDetail(m[1], true); } catch (e) { location.hash = ""; }
  } else if (S.detail) {
    S.detail = null;
    renderCenter();
    drawOverlay();
    fit(true);
  }
}
window.addEventListener("hashchange", route);

async function refresh() {
  const [summary, live, alerts] = await Promise.allSettled([api("/api/summary"), api("/api/live"), api("/api/events?status=open")]);
  if (summary.status === "fulfilled") S.summary = summary.value;
  if (live.status === "fulfilled") S.live = live.value;
  if (alerts.status === "fulfilled") S.alerts = alerts.value;
  if (summary.status === "rejected") { $("dot").className = "dot bad"; $("sub").textContent = "API not answering: is the app running? scripts/logs.sh"; }
  else renderTop();
  $("n-all").textContent = S.live.length;
  $("n-alert").textContent = S.live.filter((f) => f.event).length;
  if (S.detail) { try { await loadDetail(S.detail.id, false); } catch (e) { /* keep the last one */ } }
  else renderCenter();
  drawOverlay();
  if (!S.fitted && S.live.length) { fit(false); S.fitted = true; }
  if (S.tab === "hist") loadHistory().catch(() => {});
  if (S.tab === "cov") loadCoverage().catch(() => {});
}

(async function start() {
  try {
    initMap(await api("/static/world.json"));
  } catch (e) {
    $("map").insertAdjacentHTML("beforeend", '<div class="nolive"><b>Map unavailable</b><span>The world map did not load. Alerts and sources still update.</span></div>');
  }
  await refresh();
  await route();
  setInterval(() => refresh().catch(() => {}), REFRESH_MS);
})();
