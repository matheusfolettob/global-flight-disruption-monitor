// Global Flight Disruption Monitor dashboard. Same look as the first version (v0-legacy):
// D3 vector world map, dark by default. Reads the API only (same origin): /api/summary,
// /api/live, /api/events, /api/watches, /api/coverage and /api/closure. Refreshes every 30 s.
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
const KIND = { diversion: "Diversion", return_to_origin: "Return to origin", holding: "Holding" };
const BAND = { low: 1, medium: 2, high: 3 };
const BASIS = { inferred: "estimated", observed: "seen on the ground", provider: "reported by provider" };
const CLOSURE = { post_landing_window_elapsed: "30 min after landing", no_landing_reported: "No data for 3 h", dismissed: "Dismissed" };
const SOURCE = { fr24: "FR24", wingbits: "Wingbits" };
const POS_KIND = { snapshot: "Wingbits snapshot", watch: "Wingbits watch", path: "Wingbits path" };
const WATCH = { receding: "moving away from destination", off_track: "off track", low: "low, far from airports", holding: "holding near destination", emergency: "emergency squawk", alert: "open alert" };
const JOB = { listing: "FR24 list", snapshot: "Snapshot", watch: "Watch", closure: "Closure" };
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
const srcName = (s) => { if (!s) return ""; const [base, kind] = s.split("-"); return kind ? POS_KIND[kind] || s : SOURCE[base] || base; };
const isPath = (p) => p.kind === "path";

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
  const snap = s.runs.snapshot;
  const stale = !snap || Date.now() - new Date(snap.started_at) > s.every_minutes.snapshot * 2 * 60000;
  $("dot").className = "dot" + (stale ? " bad" : "");
  const st = snap ? snap.stats : {};
  $("sub").textContent = snap
    ? `${stale ? "Stalled" : "Live"} · snapshot ${agoTxt(ago(snap.started_at))} · ${st.seen_airborne ?? 0}/${st.expected_airborne ?? 0} seen · ${s.airlines.join(", ")}`
    : "No snapshot yet: is the worker running?";
  const k = [
    ["Airborne now", s.airborne, ""],
    ["Watched", s.watched, s.watched ? "watch" : ""],
    ["Open alerts", s.open_events, s.open_events ? "alert" : ""],
    ["Listed today", s.listed_today, ""],
  ];
  $("kpis").innerHTML = k.map(([l, v, cl]) => `<div class="kpi ${cl}"><label>${l}</label><b>${nf.format(v ?? 0)}</b></div>`).join("");
  const fmt = (v) => nf.format(Math.round(v));
  const spend = s.spend.map((x) => {
    const pct = x.limit ? Math.min(100, (x.used / x.limit) * 100) : 0;
    return `<span class="src-item"><b>${esc(SOURCE[x.source] || x.source)}</b>${x.configured ? "" : ' <span class="upd">(no key)</span>'}
      <span class="src-bar"><i class="${pct > 80 ? "hot" : ""}" style="width:${pct.toFixed(1)}%"></i></span>
      <span class="src-num">${fmt(x.used)} / ${fmt(x.limit)} ${esc(x.unit)} · ${esc(x.period)}</span></span>`;
  }).join("");
  const jobs = Object.entries(s.runs).filter(([, r]) => r).map(([name, r]) => {
    const bad = !r.ok;
    return `<span class="src-item" title="${esc(Object.entries(r.errors || {}).map(([k, v]) => `${k}: ${v}`).join(" · "))}"><b class="${bad ? "bad" : ""}">${esc(JOB[name] || name)}</b><span class="src-num">${hm(r.started_at)}${bad ? " · error" : ""}</span></span>`;
  }).join("");
  const errs = Object.entries(s.runs).filter(([, r]) => r && !r.ok).flatMap(([name, r]) => Object.entries(r.errors || {}).map(([k, v]) => `${JOB[name] || name} · ${k}: ${v}`));
  $("sources").innerHTML = `<h2>Sources · spending</h2>${spend}<h2>Last runs</h2>${jobs}` + (errs.length ? `<span class="err">${errs.map(esc).join(" · ")}</span>` : "");
}

// ---------------------------------------------------------------- alert center
function meter(a) {
  if (a.basis !== "inferred") return `<span class="tag ok">${esc(BASIS[a.basis] || a.basis)}</span>`;
  const n = BAND[a.band] || 0;
  return `<span class="meter" title="Confidence ${esc(a.band)}">${[1, 2, 3].map((i) => `<s class="${i <= n ? "on" : ""}"></s>`).join("")}<span>${esc(a.band)}</span></span>`;
}
function card(a) {
  // A landed aircraft stops sending data: that is not a problem, so no warning then.
  const m = ago(a.last_data_at), stale = a.state !== "landed" && (m == null || m > STALE_MIN);
  const right = a.kind === "return_to_origin" ? `<span class="tag rto">return to origin</span>`
    : a.kind === "holding" ? `<span class="route">${esc(a.origin || "?")} → ${esc(a.planned || "?")}</span>`
    : `<span class="route">${esc(a.origin || "?")} → <s>${esc(a.planned || "?")}</s></span>`;
  const ap = a.candidate_ap;
  const to = a.airport ? `<b>${esc(a.airport)}</b> ${esc(ap && ap.name ? ap.name : "")}` : "<b>—</b>";
  return `<li><button class="card" data-id="${a.id}" style="--state:${sv(a.state)}">
    <div class="row"><span class="flight">${flName(a)}</span>${right}</div>
    <div class="row"><span class="to">${a.kind === "holding" && !a.airport ? `Circling near <b>${esc(a.planned || "?")}</b>` : `${a.state === "landed" ? "Landed at" : "Heading to"} ${to}`}</span>${a.airport || a.kind === "holding" ? meter(a) : ""}</div>
    <div class="row"><span class="upd ${stale ? "is-stale" : ""}">${a.state === "landed" && a.landed_at ? `landed ${hm(a.landed_at)}` : `${stale ? "⚠ no new data, " : "updated "}${agoTxt(m)}`}</span><span class="upd">opened ${hm(a.opened_at)}</span></div>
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
    ["Aircraft", `${esc(a.registration || "—")} · ${esc(a.icao24 || "—")}`],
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
        ${!ap.candidate && a.kind === "holding"
          ? `<div class="leg r est"><b>${code(ap.planned)}</b><span>Circling near ${esc(ap.planned && ap.planned.name || "the destination")}</span></div>`
          : `<div class="leg r ${est ? "est" : ""}"><b>${code(ap.candidate)}</b><span>${esc(ap.candidate && ap.candidate.name || (est ? "Estimated" : "Diverted to"))}</span></div>`}
      </div>
      ${!ap.candidate && a.kind === "holding" ? "" : `<div class="planned-note">Planned destination: <s>${code(ap.planned)}</s> ${esc(ap.planned && ap.planned.name || "")}</div>`}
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
  // flights without an alert: small and translucent (a snapshot every 15 min); watched ones
  // get a dashed ring and their flight number
  for (const f of S.live) {
    if (f.event || (S.onlyAlerts && !f.watch)) continue;
    const age = ago(f.at) ?? 0;
    const g = cs(f.lon, f.lat, "cs plane normal" + (f.watch ? " watched" : "") + (fo && fo.flight_id === f.flight_id ? " focused" : "")).attr("tabindex", 0).attr("role", "button").attr("aria-label", f.flight_number || f.callsign);
    g.append("circle").attr("class", "hit").attr("r", 10);
    if (f.watch) {
      g.append("circle").attr("class", "watch-ring").attr("r", 12);
      g.append("text").attr("class", "fl-label").attr("x", 15).attr("y", -8).attr("fill", "var(--accent)").text(f.flight_number || f.callsign);
    }
    g.append("path").attr("d", PLANE).attr("transform", `rotate(${headingOf(f)}) scale(.62)`).attr("opacity", f.watch ? 1 : Math.max(0.35, 1 - age / 45));
    g.append("title").text(`${f.flight_number || f.callsign} · ${f.origin || "?"} → ${f.destination || "?"}${f.watch ? " · watched: " + (WATCH[f.watch.reason] || f.watch.reason) : ""}`);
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
  const live = a.track.filter((p) => !isPath(p));
  const path = a.track.filter(isPath);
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
  add("Route", `${esc(f.origin || "?")} → ${esc(f.destination || "?")} <span class="upd">FR24</span>`);
  if (f.watch) add("Watched", `<b class="wt">${esc(WATCH[f.watch.reason] || f.watch.reason)}</b> · since ${hm(f.watch.since)}`);
  add("Callsign", esc(f.callsign));
  add("Aircraft", [f.registration, f.aircraft_type].filter(Boolean).map(esc).join(" · ") || null);
  if (f.on_ground) add("Status", "on the ground");
  const vr = f.vertical_rate_fpm;
  const trend = vr == null || Math.abs(vr) < 300 ? "" : vr > 0 ? ` <span class="vr">▲ ${nf.format(Math.round(vr))} fpm</span>` : ` <span class="vr">▼ ${nf.format(Math.round(-vr))} fpm</span>`;
  add("Altitude", f.altitude_ft != null ? `${nf.format(Math.round(f.altitude_ft))} ft${trend}` : null);
  add("Speed", f.speed_kt != null ? `${Math.round(f.speed_kt)} kt` : null);
  add("Heading", f.heading != null ? `${Math.round(f.heading)}°` : null);
  if (f.squawk) add("Squawk", EMERGENCY[f.squawk] ? `<b class="sq">${esc(f.squawk)} · ${EMERGENCY[f.squawk]}</b>` : esc(f.squawk));
  add("Last data", `${agoTxt(ago(f.at))}${f.at ? ` · ${new Date(f.at).toISOString().slice(11, 19)}Z` : ""}${f.kind ? ` · ${esc(POS_KIND[f.kind] || f.kind)}` : ""}`);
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
  const [list, watches] = await Promise.all([api("/api/events?status=recent"), api("/api/watches?hours=24")]);
  $("hcount").textContent = `${list.length} alert${list.length === 1 ? "" : "s"}`;
  $("hbody").innerHTML = list.length ? list.map((a) => `<tr data-id="${a.id}">
    <td>${esc((a.opened_at || "").slice(0, 10))} ${hm(a.opened_at)}</td><td>${flName(a)}</td>
    <td>${esc(a.origin || "?")} → <s>${esc(a.planned || "?")}</s></td><td>${esc(a.airport || "—")}</td>
    <td><span class="pill" style="--state:${sv(a.state)}">${stateName(a.state)}</span></td>
    <td>${esc(BASIS[a.basis] || a.basis)}</td><td>${a.closed_at ? hm(a.closed_at) : "—"}</td></tr>`).join("")
    : `<tr><td colspan="7" style="color:var(--muted)">No alerts in the last 7 days.</td></tr>`;
  $("wcount").textContent = `${watches.length} flight${watches.length === 1 ? "" : "s"}`;
  $("wbody").innerHTML = watches.length ? watches.map((w) => `<tr>
    <td>${hm(w.started_at)}</td><td>${esc(w.flight || "—")}</td><td>${esc(w.origin || "?")} → ${esc(w.destination || "?")}</td>
    <td>${esc(WATCH[w.reason] || w.reason)}<br><span class="upd wrap" title="${esc(w.detail)}">${esc(w.detail)}</span></td>
    <td>${w.ended_at ? `${hm(w.ended_at)} · ${esc(w.end_reason || "")}` : '<b class="wt">watching</b>'}</td></tr>`).join("")
    : `<tr><td colspan="5" style="color:var(--muted)">No flight was put on watch in the last 24 h.</td></tr>`;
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
  else if (t === "xc") loadClosure().catch(() => {});
  else { layoutMap(); fit(false); }
}
$("tab-live").onclick = () => showTab("live");
$("tab-hist").onclick = () => showTab("hist");
$("tab-cov").onclick = () => showTab("cov");
$("tab-xc").onclick = () => showTab("xc");

// ---------------------------------------------------------------- crosscheck tab: daily closure (B21)
const OUTCOME = {
  detected: ["Detected", "#3ECF8E"], late: ["Late", "var(--possible)"], missed: ["Missed", "var(--confirmed)"],
  false_alarm: ["False alarm", "var(--confirmed)"], unknown: ["Not settled", "var(--closed)"], ok: ["OK", "var(--closed)"],
};
const CAT = { diverted: "Diverted", returned: "Returned", normal: "Normal", unknown: "Unknown" };
const SETTLED = { chain: ["Chain", "#3ECF8E"], arrival: ["Seen arriving", "#39C4D6"], fr24: ["FR24", "#74A9FF"], none: ["Not settled", "var(--confirmed)"] };
const CHAIN = { linked: "next flight from the planned destination", broken: "next flight from elsewhere", no_next: "no next flight", no_registration: "no registration" };
const X = { day: null, days: [] };
const bar = (parts, total) => parts.map(([v, col, label]) => (v ? `<span style="width:${(v / total) * 100}%;background:${col}" title="${esc(label)}: ${v}">${v / total > 0.07 ? v : ""}</span>` : "")).join("");

async function loadClosure() {
  X.days = await api("/api/closure");
  $("xcount").textContent = X.days.length ? `${X.days.length} day${X.days.length === 1 ? "" : "s"}` : "";
  if (!X.days.length) {
    $("xdays").innerHTML = `<div class="empty">No day closed yet. Each day is closed the next morning after 10:00 UTC, once every aircraft has flown again. The first full day is the one after the worker started.</div>`;
    $("xday").innerHTML = `<div class="empty">How it works: an aircraft takes off from where it landed. If its next flight leaves from the planned destination, the flight is settled for free; otherwise FR24 is asked (2 credits).</div>`;
    return;
  }
  $("xdays").innerHTML = X.days.map((r) => `<button class="xd ${X.day === r.day ? "sel" : ""}" data-day="${r.day}">
    <div class="row"><b>${esc(r.day)} · ${esc(r.airline)}</b><span class="upd">${nf.format(r.flights)} flights${r.complete ? "" : " · incomplete"}</span></div>
    <div class="xnums"><span>diverted ${r.diverted}</span><span>returned ${r.returned}</span>
      <span class="g">detected ${r.detected}</span><span class="y">late ${r.late}</span><span class="r">missed ${r.missed}</span><span class="r">false alarms ${r.false_alarms}</span></div>
    <div class="xnums"><span>free ${r.settled_free}</span><span>FR24 ${r.checked} · ${r.credits} credits</span><span>seen ${r.coverage_pct ?? "—"}%</span></div>
  </button>`).join("");
  if (!X.day) X.day = X.days[0].day;
  loadXDay(X.days.find((r) => r.day === X.day) || X.days[0]);
}
$("xdays").addEventListener("click", (e) => {
  const b = e.target.closest(".xd");
  if (!b) return;
  X.day = b.dataset.day;
  document.querySelectorAll(".xd").forEach((x) => x.classList.toggle("sel", x === b));
  loadXDay(X.days.find((r) => r.day === X.day));
});
async function loadXDay(run) {
  const d = await api(`/api/closure/${run.day}`);
  const events = run.diverted + run.returned;
  const leads = d.flights.filter((f) => f.outcome === "detected" && f.lead_minutes != null).map((f) => f.lead_minutes).sort((a, b) => a - b);
  const median = leads.length ? leads[Math.floor(leads.length / 2)] : null;
  const sb = d.settled_by, stot = Object.values(sb).reduce((a, b) => a + b, 0) || 1;
  const cb = d.coverage_buckets, ctot = Object.values(cb).reduce((a, b) => a + b, 0) || 1;
  const rows = d.flights.map((f) => {
    const o = OUTCOME[f.outcome] || [f.outcome, "var(--closed)"];
    const landed = f.category === "normal" || f.category === "unknown" ? esc(f.planned || "?") : `<s>${esc(f.planned || "?")}</s> ${esc(f.actual || "?")}`;
    return `<tr data-event="${f.event_id ?? ""}"><td>${esc(f.flight || f.callsign)}<br><span class="upd">${esc(f.registration || "no registration")}</span></td>
      <td>${esc(f.origin || "?")} → ${landed}<br><span class="upd">${esc(CAT[f.category] || f.category)}${f.landed_at ? ` · landed ${hm(f.landed_at)}` : ""}</span></td>
      <td>${esc(CHAIN[f.chain] || f.chain)}${f.next_origin ? ` (${esc(f.next_origin)})` : ""}<br><span class="upd">${f.settled_by === "none" ? "not settled: no FR24 answer" : "settled by " + esc((SETTLED[f.settled_by] || [f.settled_by])[0])}</span></td>
      <td><span class="pill" style="--state:${o[1]}">${o[0]}</span></td>
      <td>${f.opened_at ? `${hm(f.opened_at)} · ${esc(f.event_airport || "—")} ${f.airport_right === true ? "✓" : f.airport_right === false ? "✗" : ""}${f.lead_minutes != null ? `<br><span class="upd">${f.lead_minutes > 0 ? f.lead_minutes + " min before landing" : Math.abs(f.lead_minutes) + " min after"}</span>` : ""}` : "—"}</td>
      <td><span class="mini"><i style="width:${f.coverage_pct || 0}%"></i></span>${f.coverage_pct ?? "—"}%</td></tr>`;
  }).join("");
  $("xday").innerHTML = `<div class="ch"><h2>${esc(run.day)} · ${esc(run.airline)} · closed by chaining each aircraft</h2><span>${run.credits} FR24 credits</span></div>
    <div class="xkpis">
      <div><label>Diverted + returned</label><b>${events}</b></div>
      <div><label>Detected before landing</label><b style="color:#3ECF8E">${run.detected}${events ? ` / ${events}` : ""}</b></div>
      <div><label>Median lead time</label><b>${median != null ? median + " min" : "—"}</b></div>
      <div><label>False alarms</label><b style="color:var(--confirmed)">${run.false_alarms}</b></div>
    </div>
    <div class="sect"><h4>How the ${nf.format(run.flights)} flights were settled</h4>
      <div class="cbar">${bar(Object.entries(SETTLED).map(([k, [label, col]]) => [sb[k] || 0, col, label]), stot)}</div>
      <div class="xnums" style="margin-top:8px">${Object.entries(SETTLED).map(([k, [label]]) => `<span>${label} ${sb[k] || 0}</span>`).join("")}</div>
    </div>
    <div class="sect"><h4>Snapshots that saw each flight while it flew</h4>
      <div class="cbar">${bar([[cb["0"], "var(--confirmed)", "Never seen"], [cb["1-49"], "var(--possible)", "1-49%"], [cb["50-89"], "#74A9FF", "50-89%"], [cb["90-100"], "#3ECF8E", "90-100%"]], ctot)}</div>
      <div class="xnums" style="margin-top:8px"><span class="r">never ${cb["0"]}</span><span class="y">1–49% ${cb["1-49"]}</span><span>50–89% ${cb["50-89"]}</span><span class="g">90–100% ${cb["90-100"]}</span></div>
    </div>
    <div class="sect"><h4>Diversions, returns, false alarms and unsettled flights</h4>${rows ? `<table class="ht"><thead><tr><th>Flight</th><th>Route</th><th>Chain</th><th>Result</th><th>Our alert</th><th>Seen</th></tr></thead><tbody>${rows}</tbody></table>` : `<div class="empty">None that day. ${d.ok_flights} normal flights, no alert.</div>`}</div>`;
}
$("xday").addEventListener("click", (e) => {
  const r = e.target.closest("tr[data-event]");
  if (r && r.dataset.event) { showTab("live"); location.hash = "alert-" + r.dataset.event; }
});

// ---------------------------------------------------------------- coverage tab: what Wingbits saw of the list (B20)
const C = { svg: null, root: null, base: null, lines: null, proj: null, path: null, zoom: null, data: null, sel: null, fitted: false };
const covColor = (pct) => (pct == null ? "var(--closed)" : pct >= 90 ? "#3ECF8E" : pct >= 50 ? "#F5C542" : "#FF6A55");
const rkey = (r) => `${r.origin ? r.origin.icao : "?"}-${r.destination ? r.destination.icao : "?"}`;

function initCovMap() {
  if (C.svg || !M.world) return;
  const host = $("covmap");
  C.svg = d3.select(host).insert("svg", ":first-child").attr("role", "img").attr("aria-label", "Coverage of each route");
  C.root = C.svg.append("g");
  C.base = C.root.append("g");
  C.lines = C.root.append("g");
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
  C.W = host.clientWidth; C.H = host.clientHeight;
  C.proj.fitExtent([[0, 0], [C.W, C.H]], { type: "MultiPoint", coordinates: [[-180, -56], [180, -56], [-180, 78], [180, 78]] });
  C.base.selectAll("*").remove();
  C.base.append("path").attr("class", "grat").attr("d", C.path(d3.geoGraticule().step([10, 10])()));
  C.base.append("g").selectAll("path").data(M.world.features).join("path").attr("class", "land").attr("d", C.path);
  drawRoutes();
}
const drawable = (r) => hasPos(r.origin) && hasPos(r.destination);
function drawRoutes() {
  if (!C.svg || !C.data) return;
  const routes = C.data.routes.filter(drawable);
  C.lines.selectAll("path").data(routes, rkey).join("path")
    .attr("class", (r) => "route" + (C.sel === rkey(r) ? " sel" : ""))
    .attr("d", (r) => C.path({ type: "LineString", coordinates: [ll(r.origin), ll(r.destination)] }))
    .attr("stroke", (r) => covColor(r.pct))
    .attr("stroke-width", (r) => Math.min(6, 1.2 + Math.sqrt(r.flights)))
    .on("click", (e, r) => { C.sel = rkey(r); drawRoutes(); covPanel(); })
    .selectAll("title").data((r) => [r]).join("title").text((r) => `${iata(r.origin)} → ${iata(r.destination)} · ${r.pct ?? "—"}% of snapshots`);
  $("covempty").hidden = routes.length > 0;
}
function covFit(animate) {
  if (!C.svg || !C.data || !C.W) return;
  const pts = C.data.routes.filter(drawable).flatMap((r) => [ll(r.origin), ll(r.destination)]);
  let t = d3.zoomIdentity;
  if (pts.length) {
    const xy = pts.map((p) => C.proj(p));
    const [x0, x1] = d3.extent(xy, (p) => p[0]), [y0, y1] = d3.extent(xy, (p) => p[1]);
    const s = Math.max(1, Math.min(40, 0.85 / Math.max((x1 - x0 || 1) / C.W, (y1 - y0 || 1) / C.H, 0.02)));
    t = d3.zoomIdentity.translate(C.W / 2, C.H / 2).scale(s).translate(-(x0 + x1) / 2, -(y0 + y1) / 2);
  }
  (animate ? C.svg.transition().duration(750) : C.svg).call(C.zoom.transform, t);
}
function series(points) {
  // bars: flights expected in the air per snapshot (light) and seen (accent)
  if (!points.length) return `<div class="empty">No snapshot yet.</div>`;
  const W = 360, H = 70, n = points.length, bw = W / n;
  const max = Math.max(1, ...points.map((p) => p.expected));
  const y = (v) => H - (v / max) * (H - 4);
  return `<svg class="series" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="Expected and seen flights per snapshot">${points.map((p, i) => `
    <rect x="${i * bw + 0.5}" y="${y(p.expected)}" width="${Math.max(1, bw - 1)}" height="${H - y(p.expected)}" fill="var(--line-2)"><title>${hm(p.at)} · ${p.seen} of ${p.expected} seen${p.unlisted ? ` · ${p.unlisted} not in the list` : ""}</title></rect>
    <rect x="${i * bw + 0.5}" y="${y(p.seen)}" width="${Math.max(1, bw - 1)}" height="${H - y(p.seen)}" fill="var(--accent)" pointer-events="none"></rect>`).join("")}</svg>`;
}
function covPanel() {
  const d = C.data;
  if (!d) return;
  const last = d.series.at(-1) || {};
  const kp = [
    ["Coverage", d.pct != null ? d.pct + "%" : "—"],
    ["Flights landed", nf.format(d.flights)],
    ["Never seen", nf.format(d.never_seen)],
    ["Not in FR24 list", nf.format(last.unlisted || 0)],
  ];
  const sel = C.sel && d.routes.find((r) => rkey(r) === C.sel);
  const route = (r) => `${esc(iata(r.origin))} → ${esc(iata(r.destination))}`;
  $("covpanel").innerHTML = `<div class="ch"><h2>Coverage · last ${d.hours} h</h2><span>${d.series.length} snapshots</span></div>
    <div class="ckpis">${kp.map(([l, v]) => `<div><label>${l}</label><b>${v}</b></div>`).join("")}</div>
    <div class="scroll">
      <div class="sect"><h4>Each snapshot: expected in the air vs seen</h4>${series(d.series)}</div>
      ${sel ? `<div class="sect"><h4>${route(sel)}</h4><dl class="facts"><dt>Flights</dt><dd>${sel.flights}</dd><dt>Snapshots while flying</dt><dd>${sel.snapshots}</dd><dt>Saw the flight</dt><dd>${sel.seen} (${sel.pct ?? "—"}%)</dd><dt>Never seen</dt><dd>${sel.never_seen}</dd></dl></div>` : ""}
      <div class="sect"><h4>Routes, least seen first</h4><table class="ht"><thead><tr><th>Route</th><th>Flights</th><th>Seen</th></tr></thead><tbody>${d.routes.slice(0, 60).map((r) => `<tr data-k="${esc(rkey(r))}"><td>${route(r)}</td><td>${r.flights}</td><td><span class="mini"><i style="width:${r.pct || 0}%;background:${covColor(r.pct)}"></i></span>${r.pct ?? "—"}%</td></tr>`).join("") || `<tr><td colspan="3" style="color:var(--muted)">No flight ended in the last ${d.hours} h.</td></tr>`}</tbody></table></div>
      <div class="cnote">A flight counts the snapshots taken while it was expected in the air (FR24 takeoff, or first seen + 15 min, until landing or an estimate from the route length). Expected times are estimates; the daily closure settles what happened.</div>
    </div>`;
}
$("covpanel").addEventListener("click", (e) => {
  const r = e.target.closest("tr[data-k]");
  if (r) { C.sel = r.dataset.k; drawRoutes(); covPanel(); }
});
async function loadCoverage() {
  C.data = await api("/api/coverage?hours=24");
  initCovMap();
  drawRoutes();
  if (!C.fitted && C.data.routes.length) { covFit(false); C.fitted = true; }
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
  $("n-alert").textContent = S.live.filter((f) => f.event || f.watch).length;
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
