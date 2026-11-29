// Global Flight Disruption Monitor dashboard. Reads the API only (same origin): /summary,
// /alerts, /alerts/{id}, /flights/live and /flights/{id}/track. Refreshes every minute.
// All times are UTC (D23). Airports and airlines are shown with IATA codes.
"use strict";

const REFRESH_MS = 60_000;
const STALE_MIN = 30; // Q18: highlight anything without new data for more than 30 min
const NEW_FOR_MIN = 10; // how long a newly arrived alert keeps its "New" badge

const STATE = {
  confirmed: ["Confirmed", "--confirmed"],
  possible: ["Possible", "--possible"],
  landed: ["Landed", "--landed"],
  closed: ["Closed", "--closed"],
};
const ORDER = ["confirmed", "possible", "landed"]; // alert center order (by phase)
const TYPE = { diversion: "Diversion", return_to_origin: "Return to origin" };
const BAND = { baixa: 1, media: 2, alta: 3 };
const BAND_PT = { baixa: "low", media: "medium", alta: "high" };
const CLOSURE = {
  post_landing_window_elapsed: "30 min after landing",
  dismissed: "Dismissed",
  no_landing_reported: "No landing reported",
};
const EVIDENCE = {
  provider_diversion_status: "Provider: diverted",
  provider_destination_change: "Provider: destination",
  trajectory_heading: "Trajectory",
  approach_to_airport: "Seen on ground",
  holding_pattern: "Holding",
  flight_plan_alternate: "Flight plan",
  landing_reported: "Provider: landed",
};
const PLANE = "M0,-11 L2,-4 L10,1 L10,3 L2,1 L1.5,7 L4,9 L4,10.5 L0,9.5 L-4,10.5 L-4,9 L-1.5,7 L-2,1 L-10,3 L-10,1 L-2,-4 Z";
const MOON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5Z"/></svg>';
const SUN = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>';

// ---------------------------------------------------------------- helpers
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
// The API speaks ICAO; the dashboard shows IATA everywhere (Matheus's choice).
// Airports carry their IATA code; airlines need this table (ICAO -> IATA).
// Filled from GET /airlines (list and catalog); VLG→VY is the fallback for older APIs.
const AIRLINE_IATA = { VLG: "VY" };
const AIRLINE_ICAO = { VY: "VLG" };
function learnAirlines(list) {
  for (const a of list) if (a.icao && a.iata) { AIRLINE_IATA[a.icao] = a.iata; AIRLINE_ICAO[a.iata] = a.icao; }
}
const airline = (icao) => AIRLINE_IATA[icao] || icao;
const iata = (a) => (a ? a.iata || a.icao : "—"); // a few small airports have no IATA code
const code = (a) => esc(iata(a));
const hm = (iso) => (iso ? new Date(iso).toISOString().slice(11, 16) + "Z" : "—");
const dmy = (iso) => (iso ? iso.slice(0, 10).split("-").reverse().join("/") : "—");
const ago = (iso) => (iso ? Math.max(0, Math.round((Date.now() - new Date(iso)) / 60000)) : null);
const agoTxt = (m) => (m == null ? "—" : m < 1 ? "just now" : m < 60 ? `${m} min ago` : `${Math.floor(m / 60)} h ${m % 60} min ago`);
const sv = (s) => `var(${(STATE[s] || STATE.closed)[1]})`;
const stateName = (s) => (STATE[s] || [s])[0];
const fl = (x) => `${esc(airline(x.airline_code))} ${esc(x.flight_number)}`;
const nf = new Intl.NumberFormat("en-US");
const ll = (p) => [p.longitude, p.latitude];

async function api(path) {
  const r = await fetch(path, { headers: { Accept: "application/json" } });
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json();
}

// ---------------------------------------------------------------- state
const S = {
  summary: null,
  alerts: [],
  live: [],
  detail: null,
  route: { view: "live", id: null },
  onlyAlerts: false,
  focus: null, // flight without an alert that was clicked: { flight, track }
  seen: null, // alert ids already seen; null until the first load
  newSince: new Map(), // id -> when it showed up
  fitted: false,
  methods: null, // GET /collection-method, or null when the API doesn't have it
  airlines: null, // GET /airlines, or null when the API doesn't have it
  catalog: [],
};

// ---------------------------------------------------------------- theme
function setTheme(light) {
  if (light) document.documentElement.dataset.theme = "light";
  else delete document.documentElement.dataset.theme;
  try { localStorage.setItem("theme", light ? "light" : "dark"); } catch (e) { /* no storage */ }
  $("theme").innerHTML = light ? MOON : SUN;
}
$("theme").onclick = () => setTheme(document.documentElement.dataset.theme !== "light");
setTheme(document.documentElement.dataset.theme === "light");

// ---------------------------------------------------------------- system menu
// Links to the raw API pages, plus a dot for GET /health.
$("sysbtn").onclick = (e) => {
  e.stopPropagation();
  const open = $("sysmenu").hidden;
  $("sysmenu").hidden = !open;
  $("sysbtn").setAttribute("aria-expanded", open);
  if (open) checkHealth();
};
document.addEventListener("pointerdown", (e) => { // pointerdown: the map zoom swallows clicks
  if (!$("sysmenu").hidden && !e.target.closest(".sys")) { $("sysmenu").hidden = true; $("sysbtn").setAttribute("aria-expanded", false); }
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("sysmenu").hidden) { $("sysmenu").hidden = true; $("sysbtn").setAttribute("aria-expanded", false); $("sysbtn").focus(); } });
async function checkHealth() {
  let ok = false, v = "";
  try { const h = await api("/health"); ok = h.status === "ok"; v = h.version || ""; } catch (e) { /* down */ }
  $("health").className = "dot " + (ok ? "up" : "down");
  $("syshead").innerHTML = ok ? `<b class="up">API is up</b>${v ? ` · version ${esc(v)}` : ""} · checked ${hm(new Date().toISOString())}` : `<b class="down">API not answering</b> · checked ${hm(new Date().toISOString())}`;
}

// ---------------------------------------------------------------- header
function renderTop() {
  $("clock").textContent = hm(new Date().toISOString());
  const s = S.summary;
  if (!s) return;
  const m = ago(s.last_cycle_at);
  const stale = m == null || m > STALE_MIN;
  $("kpis").innerHTML = `
    <div class="kpi"><label>Tracked flights</label><b>${s.flights_tracked}</b></div>
    <div class="kpi alert"><label>Active alerts</label><b>${s.active_alerts}</b></div>
    <div class="kpi ${stale ? "stale" : ""}"><label>Last cycle</label><b>${m == null ? "—" : `${m}<em>min ago</em>`}</b><small class="month next" id="nextc"></small></div>${credits(s)}${openskyKpi(s)}${methodKpi()}`;
  tick();
  $("n-all").textContent = S.live.length;
  $("n-alert").textContent = S.live.filter((f) => f.alert_id).length;
}

// FR24 credits spent in the last 24 h against the daily cap (only when FR24 is the provider).
function credits(s) {
  // Older APIs only send the numbers with FR24 active; newer ones send a note when there is no number.
  if (s.fr24_credits_24h == null && !s.fr24_credits_note) return "";
  if (s.fr24_credits_24h == null)
    return `<div class="kpi credits" title="${esc(s.fr24_credits_note)}"><label>FR24 credits 24h</label><b>—${s.fr24_credit_cap ? `<em>/ ${nf.format(s.fr24_credit_cap)}</em>` : ""}</b><small class="month why">${esc(s.fr24_credits_note)}</small></div>`;
  const used = s.fr24_credits_24h, cap = s.fr24_credit_cap;
  const pct = cap ? Math.min(100, Math.round((used / cap) * 100)) : null;
  const level = pct == null ? "" : pct >= 100 ? "full" : pct >= 80 ? "high" : "";
  // Last 30 days against the monthly plan allowance, only if the API sends it.
  const month = s.fr24_credits_month, allowance = s.fr24_monthly_allowance;
  const mpct = month != null && allowance ? Math.round((month / allowance) * 100) : null;
  return `<div class="kpi credits ${level}" title="FR24 credits spent in the last 24 h${cap ? "; collection pauses at the daily cap" : ""}">
    <label>FR24 credits 24h</label><b>${nf.format(used)}${cap ? `<em>/ ${nf.format(cap)}</em>` : ""}</b>
    ${pct == null ? "" : `<i class="bar"><i style="width:${pct}%"></i></i>`}
    ${mpct == null ? "" : `<small class="month ${mpct >= 100 ? "full" : mpct >= 80 ? "high" : ""}">30 days ${nf.format(month)} / ${nf.format(allowance)} (${mpct}%)</small>`}${spend(s)}</div>`;
}

// OpenSky credits left today (resets 00:00 UTC). Positions pause below the reserve.
function openskyKpi(s) {
  if (s.opensky_daily_credits == null) return "";
  const left = s.opensky_credits_remaining, total = s.opensky_daily_credits, reserve = s.opensky_credit_reserve || 0;
  const pct = left == null ? null : Math.max(0, Math.min(100, Math.round((left / total) * 100)));
  const level = left == null ? "" : left <= reserve ? "full" : pct <= 20 ? "high" : "";
  const read = s.opensky_remaining_at ? `, read ${hm(s.opensky_remaining_at)}` : "";
  return `<div class="kpi credits ${level}" title="OpenSky credits left today${read}. Resets at 00:00 UTC; positions pause below ${nf.format(reserve)}.">
    <label>OpenSky left today</label><b>${left == null ? "—" : nf.format(left)}<em>/ ${nf.format(total)}</em></b>
    ${pct == null ? `<small class="month">no call yet</small>` : `<i class="bar"><i style="width:${pct}%"></i></i>`}
    ${left != null && left <= reserve ? `<small class="month full">paused until 00:00Z</small>` : ""}</div>`;
}

// Spend per cycle and per hour, as the API counts it (all calls, follow-up cycles included).
function spend(s) {
  const bits = [];
  if (s.last_cycle_credits != null) bits.push(`last cycle ${nf.format(s.last_cycle_credits)}`);
  if (s.credits_last_hour != null) bits.push(`last hour ${nf.format(s.credits_last_hour)}`);
  return bits.length ? `<small class="month">${bits.join(" · ")}</small>` : "";
}

// ---------------------------------------------------------------- collection method
// Short names for the method tags. Unknown ids show as sent by the API.
const METHOD_SHORT = { fr24: "FR24", hybrid: "FR24+OpenSky", simulator: "Simulator" };
const methodName = (id) => METHOD_SHORT[id] || id;
const methodTag = (id) => (id ? `<span class="mtag m-${esc(id)}" title="Collected with ${esc(methodName(id))}">${esc(methodName(id))}</span>` : "");

function methodKpi() {
  const m = S.methods;
  if (!m) return "";
  const opt = m.options.find((o) => o.id === m.active);
  return `<button class="kpi method" id="mbtn" title="Change how the monitor collects data">
    <label>Collection method</label><b>${esc(opt ? opt.label : methodName(m.active))}</b><small>${opt && opt.interval_minutes != null ? `every ${opt.interval_minutes} min · ` : ""}Change ▾</small></button>`;
}
async function loadMethods() {
  try { S.methods = await api("/collection-method"); } catch (e) { S.methods = null; }
  renderTop();
  fillMethodFilter();
}
function fillMethodFilter() {
  const wrap = $("f-method-wrap"), sel = $("f-method");
  wrap.hidden = !S.methods;
  if (!S.methods) return;
  const cur = sel.value;
  sel.innerHTML = `<option value="">All</option>` + S.methods.options.map((o) => `<option value="${esc(o.id)}">${esc(methodName(o.id))}</option>`).join("");
  sel.value = cur;
}

let picked = null;
const ivs = {}; // option id -> interval typed in the dialog
const FR24_SHARED = ["fr24", "hybrid"]; // both FR24 methods share one interval
const optOf = (id) => S.methods.options.find((o) => o.id === id);
const hasIv = (o) => o && o.interval_minutes != null;
// Live estimate while typing, scaled from the API's own figure at the saved interval,
// so the dashboard never hard-codes FR24 prices. Hybrid barely depends on the interval.
function estimate(o, iv) {
  if (!o || o.fr24_credits_per_day == null) return null;
  if (o.id === "fr24" && iv && o.interval_minutes) return Math.round(o.fr24_credits_per_day * (o.interval_minutes / iv));
  return o.fr24_credits_per_day;
}
function openMethods() {
  const m = S.methods;
  if (!m) return;
  picked = m.active;
  for (const o of m.options) if (hasIv(o)) ivs[o.id] = o.interval_minutes;
  $("merr").hidden = true;
  $("mopts").innerHTML = m.options.map((o) => `
    <label class="mopt ${o.available ? "" : "off"}">
      <input type="radio" name="method" value="${esc(o.id)}" ${o.id === m.active ? "checked" : ""} ${o.available ? "" : "disabled"}>
      <span><b>${esc(o.label)}${o.id === m.active ? ` <em>active</em>` : ""}</b>
      <span>${esc(o.description || "")}</span>
      ${hasIv(o) ? `<span class="every">Every <input type="number" class="iv" data-id="${esc(o.id)}" value="${o.interval_minutes}" min="${o.min_interval_minutes ?? 1}" max="${o.max_interval_minutes ?? 120}" step="1" ${o.available ? "" : "disabled"} aria-label="Minutes between cycles for ${esc(o.label)}"> min</span>` : ""}
      <span class="cost" data-cost="${esc(o.id)}">${esc(o.credits_note || "")}</span>
      ${o.available ? "" : `<span class="why">${esc(o.unavailable_reason || "Not available right now.")}</span>`}</span>
    </label>`).join("");
  pickMethod();
  $("mdlg").showModal();
}
function ivProblem(o) {
  if (!hasIv(o)) return null;
  const v = ivs[o.id], lo = o.min_interval_minutes ?? 1, hi = o.max_interval_minutes ?? 120;
  return Number.isInteger(v) && v >= lo && v <= hi ? null : `Pick a whole number of minutes from ${lo} to ${hi}.`;
}
function pickMethod() {
  const m = S.methods, opt = optOf(picked);
  // Recompute every option's cost line from what is typed.
  for (const o of m.options) {
    const el = document.querySelector(`[data-cost="${CSS.escape(o.id)}"]`);
    if (!el || !hasIv(o) || ivs[o.id] === o.interval_minutes || ivProblem(o)) { if (el) el.textContent = o.credits_note || ""; continue; }
    const est = estimate(o, ivs[o.id]);
    el.textContent = est == null ? (o.credits_note || "") : `≈ ${nf.format(est)} FR24 credits/day`;
  }
  const ivChanged = hasIv(opt) && ivs[picked] !== opt.interval_minutes;
  const change = picked !== m.active || ivChanged;
  const bad = ivProblem(opt);
  $("mok").disabled = !change || !!bad;
  $("mok").textContent = !opt || !change ? "Save" : picked !== m.active ? `Switch to ${opt.label}` : `Save every ${ivs[picked]} min`;
  $("mwarn").hidden = !change && !bad;
  if (bad) { $("mwarn").innerHTML = `<b>Check the interval</b> ${esc(bad)}`; return; }
  if (!change || !opt) return;
  const est = hasIv(opt) ? estimate(opt, ivs[picked]) : opt.fr24_credits_per_day ?? null;
  const cap = opt.fr24_daily_credit_cap;
  const cost = est != null ? `≈ ${nf.format(est)} FR24 credits/day${cap ? ` (daily cap ${nf.format(cap)})` : ""}` : opt.credits_note || "";
  const over = est != null && cap && est > cap;
  $("mwarn").innerHTML = `<b>Confirm the ${picked !== m.active ? "switch" : "new interval"}</b> It takes effect on the next collection cycle.${picked !== m.active ? " Alerts already open keep their current tag." : ""}${cost ? `<br><span class="cost">Credit cost: ${esc(cost)}</span>` : ""}${over ? `<br><span class="over">Above the daily cap: collection pauses before the day ends.</span>` : ""}`;
}
$("mopts").addEventListener("change", (e) => { if (e.target.name === "method") { picked = e.target.value; pickMethod(); } });
$("mopts").addEventListener("input", (e) => {
  const inp = e.target.closest(".iv");
  if (!inp) return;
  selectOpt(inp.dataset.id);
  const v = inp.value === "" ? NaN : Number(inp.value);
  const ids = FR24_SHARED.includes(inp.dataset.id) ? FR24_SHARED : [inp.dataset.id];
  for (const id of ids) {
    ivs[id] = v;
    const other = document.querySelector(`.iv[data-id="${CSS.escape(id)}"]`);
    if (other && other !== inp) other.value = inp.value;
  }
  pickMethod();
});
// Typing in an option's interval picks that option.
function selectOpt(id) {
  const r = document.querySelector(`input[name="method"][value="${CSS.escape(id)}"]`);
  if (r && !r.disabled && !r.checked) { r.checked = true; picked = id; }
}
$("mopts").addEventListener("focusin", (e) => { const inp = e.target.closest(".iv"); if (inp) { selectOpt(inp.dataset.id); pickMethod(); } });
$("kpis").addEventListener("click", (e) => { if (e.target.closest("#mbtn")) openMethods(); });
$("mform").addEventListener("submit", async (e) => {
  if (e.submitter && e.submitter.value !== "ok") return; // Cancel closes the dialog
  e.preventDefault();
  $("mok").disabled = true;
  const body = { method: picked };
  if (hasIv(optOf(picked))) body.interval_minutes = ivs[picked];
  try {
    const r = await fetch("/collection-method", { method: "PUT", headers: { "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : `The API answered ${r.status}.`);
    S.methods = j;
    $("mdlg").close();
    renderTop();
  } catch (err) {
    $("merr").textContent = `Could not save: ${err.message}`;
    $("merr").hidden = false;
    $("mok").disabled = false;
  }
});

// ---------------------------------------------------------------- airlines
// GET /airlines may answer a list or {airlines, catalog}; the catalog may also live at /airlines/catalog.
async function loadAirlines() {
  try {
    const r = await api("/airlines");
    S.airlines = Array.isArray(r) ? r : r.airlines || [];
    if (!Array.isArray(r) && r.catalog) S.catalog = r.catalog;
    if (!S.catalog.length) S.catalog = await api("/airlines/catalog").catch(() => []);
    learnAirlines(S.catalog);
    learnAirlines(S.airlines);
  } catch (e) { S.airlines = null; }
  const on = (S.airlines || []).filter((a) => a.enabled);
  $("airbtn").hidden = !S.airlines;
  $("airn").textContent = !on.length ? "none" : on.length <= 3 ? on.map((a) => a.iata || a.icao).join(" ") : `${on.length} on`;
  if ($("adlg").open) renderAirlines();
}
function renderAirlines() {
  const list = S.airlines || [];
  $("alist").innerHTML = list.length ? list.map((a) => {
    const m = ago(a.last_searched_at || a.last_fetched_at);
    const bits = [
      a.flights_in_air != null ? `${a.flights_in_air} in the air` : null,
      a.credits_per_hour != null ? `≈ ${nf.format(a.credits_per_hour)} FR24 credits/h` : null,
      m != null ? `searched ${agoTxt(m)}` : "not searched yet",
    ].filter(Boolean).join(" · ");
    return `<li class="${a.enabled ? "" : "off"}">
      <label class="tgl"><input type="checkbox" data-icao="${esc(a.icao)}" ${a.enabled ? "checked" : ""} aria-label="Monitor ${esc(a.name || a.icao)}"><i></i></label>
      <div><b>${esc(a.iata || a.icao)}</b> <span>${esc(a.name || "")}</span><small>${bits}</small></div>
      <button type="button" class="rm" data-rm="${esc(a.icao)}" aria-label="Remove ${esc(a.name || a.icao)}" title="Remove from the list">×</button></li>`;
  }).join("") : `<li class="empty">No airlines yet. Add one below.</li>`;
  const have = new Set(list.map((a) => a.icao));
  $("acat").innerHTML = S.catalog.filter((c) => !have.has(c.icao)).map((c) => `<option value="${esc(c.iata || c.icao)}">${esc(c.iata || "")} ${esc(c.icao)} · ${esc(c.name)}</option>`).join("");
  const perH = list.filter((a) => a.enabled && a.credits_per_hour != null).reduce((t, a) => t + a.credits_per_hour, 0);
  $("anote").textContent = perH ? `Switched-on airlines: ≈ ${nf.format(perH * 24)} FR24 credits/day at the current pace.` : "";
}
async function airlineCall(method, path, body) {
  $("aerr").hidden = true;
  try {
    const r = await fetch(path, { method, headers: { "Content-Type": "application/json", Accept: "application/json" }, body: body ? JSON.stringify(body) : undefined });
    if (!r.ok) {
      const j = await r.json().catch(() => ({}));
      throw new Error(typeof j.detail === "string" ? j.detail : `The API answered ${r.status}.`);
    }
    await loadAirlines();
    renderAirlines();
    loadLive();
    return true;
  } catch (err) {
    $("aerr").textContent = err.message;
    $("aerr").hidden = false;
    renderAirlines();
    return false;
  }
}
$("airbtn").onclick = () => { $("aerr").hidden = true; renderAirlines(); $("adlg").showModal(); };
$("alist").addEventListener("change", (e) => {
  const c = e.target.closest("input[data-icao]");
  if (c) airlineCall("PATCH", `/airlines/${encodeURIComponent(c.dataset.icao)}`, { enabled: c.checked });
});
$("alist").addEventListener("click", (e) => {
  const b = e.target.closest("[data-rm]");
  if (b) airlineCall("DELETE", `/airlines/${encodeURIComponent(b.dataset.rm)}`);
});
async function addAirline() {
  const code = $("acode").value.trim().split(/\s+/)[0].toUpperCase();
  if (!code) return;
  if (await airlineCall("POST", "/airlines", { code })) $("acode").value = "";
}
$("aaddbtn").onclick = addAirline;
$("acode").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); addAirline(); } });

// ---------------------------------------------------------------- alert center
function meter(a) {
  if (a.candidate_confirmed) return `<span class="tag ok">confirmed</span>`;
  const n = BAND[a.confidence_band] || 0;
  return `<span class="meter" title="Confidence ${BAND_PT[a.confidence_band] || "—"}">${[1, 2, 3].map((i) => `<s class="${i <= n ? "on" : ""}"></s>`).join("")}<span>${BAND_PT[a.confidence_band] || "—"}</span></span>`;
}
const isNew = (id) => S.newSince.has(id) && Date.now() - S.newSince.get(id) < NEW_FOR_MIN * 60000;

function renderCenter() {
  const c = $("center");
  if (!S.alerts.length) {
    c.innerHTML = `<div class="ch"><h2>Alert center</h2><span>none open</span></div><div class="empty">No diversions in progress right now. Tracked flights are on the map.</div>`;
    return;
  }
  const groups = ORDER.map((s) => [s, S.alerts.filter((a) => a.state === s).sort((x, y) => new Date(y.detected_at) - new Date(x.detected_at))]).filter((g) => g[1].length);
  c.innerHTML = `<div class="ch"><h2>Alert center</h2><span>${S.alerts.length} open</span></div>
    <div class="scroll">${groups.map(([s, list]) => `<section class="group" style="--state:${sv(s)}"><h3>${stateName(s)}<span>${list.length}</span></h3>
      <ul class="alerts">${list.map(card).join("")}</ul></section>`).join("")}</div>`;
}
function card(a) {
  const m = ago(a.last_data_at), stale = m == null || m > STALE_MIN, fresh = isNew(a.id);
  const right = fresh ? `<span class="pill" style="--state:var(--possible)">New</span>`
    : a.event_type === "return_to_origin" ? `<span class="tag rto">return to origin</span>`
    : `<span class="route">${code(a.origin)} → <s>${code(a.planned_destination)}</s></span>`;
  const to = a.candidate_airport ? `<b>${code(a.candidate_airport)}</b> ${esc(a.candidate_airport.name)}` : "<b>—</b>";
  return `<li><button class="card ${fresh ? "new" : ""}" data-id="${esc(a.id)}" style="--state:${sv(a.state)}">
    <div class="row"><span class="flight">${fl(a)}</span>${right}</div>
    <div class="row"><span class="to">${a.state === "landed" ? "Landed at" : "Heading to"} ${to}</span>${a.candidate_airport ? meter(a) : ""}</div>
    <div class="row"><span class="upd ${stale ? "is-stale" : ""}">${stale ? "⚠ no new data, " : "updated "}${agoTxt(m)}</span><span class="upd">${methodTag(a.collection_method)}detected ${hm(a.detected_at)}</span></div>
  </button></li>`;
}
$("center").addEventListener("click", (e) => {
  const b = e.target.closest(".card");
  if (b) location.hash = "alert-" + b.dataset.id;
});

// ---------------------------------------------------------------- alert page
function renderAlertPage() {
  const a = S.detail;
  if (!a) { $("ahead").innerHTML = `<a class="back" href="#map">← Back to map</a>`; $("adetail").innerHTML = `<div class="empty">Loading alert…</div>`; return; }
  const est = !a.candidate_confirmed;
  const last = a.track.at(-1) || a.position;
  const facts = [
    ["Planned route", `${code(a.origin)} → ${code(a.planned_destination)}`],
    ["Detected", hm(a.detected_at)],
    ["Confidence", a.candidate_confirmed ? "confirmed" : a.confidence != null ? `${BAND_PT[a.confidence_band] || "—"} · ${a.confidence.toFixed(2).replace(".", ",")}` : "—"],
    ...flightFacts(a, null).filter(([k]) => ["Aircraft", "Callsign", "Squawk", "Took off", "ETA"].includes(k)),
    ["Altitude · speed", last && last.altitude_ft != null ? `${nf.format(last.altitude_ft)} ft${last.ground_speed_kt != null ? ` · ${last.ground_speed_kt} kt` : ""}` : "—"],
    ["Actual landing", a.actual_landing_at ? `${hm(a.actual_landing_at)}${a.actual_landing_airport ? " · " + code(a.actual_landing_airport) : ""}` : "—"],
    [a.status === "closed" ? "Closed" : "Leaves the list", a.status === "closed" ? `${hm(a.closed_at)} · ${CLOSURE[a.closure_reason] || esc(a.closure_reason)}` : a.closes_at ? hm(a.closes_at) : "30 min after landing"],
    ["Last data", agoTxt(ago(a.last_data_at))],
  ];
  const cand = a.candidate_airport;
  const known = {}; // ICAO -> IATA for the airports this alert mentions
  for (const ap of [a.origin, a.planned_destination, cand, a.actual_landing_airport]) if (ap) known[ap.icao] = iata(ap);
  $("ahead").innerHTML = `<a class="back" href="#map">← Back to map</a>
    <span class="flight">${fl(a)}</span><span class="pill" style="--state:${sv(a.state)}">${stateName(a.state)}</span>
    <span class="type">${TYPE[a.event_type] || esc(a.event_type)} · ${dmy(a.operational_date)}</span>${methodTag(a.collection_method)}`;
  $("adetail").innerHTML = `<div class="scroll">
    <div class="dhead" style="--state:${sv(a.state)}">
      <div class="legs">
        <div class="leg"><b>${code(a.origin)}</b><span>${esc(a.origin.name)}</span></div>
        <svg class="arc" viewBox="0 0 64 22" aria-hidden="true"><path d="M2 18 Q 32 -6 62 18" fill="none" stroke="var(--line-2)" stroke-width="1.5" stroke-dasharray="2 3"/><path d="M58 13 l4 5 l-6 1" fill="none" stroke="var(--line-2)" stroke-width="1.5"/></svg>
        <div class="leg r ${est ? "est" : ""}"><b>${code(cand)}</b><span>${cand ? `${esc(cand.name)} · ${est ? "estimated" : "confirmed"}` : "airport not known yet"}</span></div>
      </div>
      ${a.planned_destination ? `<div class="planned-note">Planned destination: <s>${code(a.planned_destination)} · ${esc(a.planned_destination.name)}</s></div>` : ""}
    </div>
    <dl class="facts">${facts.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}</dl>
    <div class="sect"><h4>Timeline · UTC</h4><ol class="tl">${a.timeline.map((t) => `
      <li style="--state:${sv(t.to_state)}"><time>${hm(t.changed_at)}</time><span class="node"></span><div><b>${stateName(t.to_state)}${t.candidate_icao ? ` · ${esc(known[t.candidate_icao] || t.candidate_icao)} ${t.candidate_confirmed ? "confirmed" : "estimated"}` : ""}</b><p>${esc(t.reason)}</p></div></li>`).join("")}</ol></div>
    <div class="sect"><h4>Evidence</h4>${a.evidence.length ? `<ul class="ev">${a.evidence.map((e) => `
      <li><span class="src">${EVIDENCE[e.kind] || esc(e.kind)}</span><span>${esc(e.description)}</span><time>${hm(e.observed_at)}</time></li>`).join("")}</ul>` : `<p class="empty">No evidence recorded.</p>`}</div>
  </div>`;
}

// ---------------------------------------------------------------- map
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
  // Panning stops at the edges of the world (with some room around it).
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
  // Screen heading: the provider's heading if given, otherwise from the track.
  if (pos.heading_deg != null) {
    const [x0, y0] = M.proj(ll(pos));
    const r = (pos.heading_deg * Math.PI) / 180;
    const [x1, y1] = M.proj([pos.longitude + Math.sin(r) * 0.1, pos.latitude + Math.cos(r) * 0.1]);
    return (Math.atan2(y1 - y0, x1 - x0) * 180) / Math.PI + 90;
  }
  if (prev) {
    const [x0, y0] = M.proj(ll(prev)), [x1, y1] = M.proj(ll(pos));
    return (Math.atan2(y1 - y0, x1 - x0) * 180) / Math.PI + 90;
  }
  return 0;
}
function airportDot(ap, label) {
  const g = cs(ap.longitude, ap.latitude);
  g.append("circle").attr("class", "ap-dot").attr("r", 3.5);
  if (label) g.append("text").attr("class", "ap-label").attr("x", 7).attr("y", -6).text(iata(ap));
}
function candidateMark(ap, confirmed) {
  const g = cs(ap.longitude, ap.latitude);
  if (confirmed) g.append("circle").attr("r", 6).attr("fill", "var(--confirmed)").attr("stroke", "var(--sea)").attr("stroke-width", 2);
  else g.append("circle").attr("r", 10).attr("fill", "color-mix(in srgb, var(--possible) 12%, transparent)").attr("stroke", "var(--possible)").attr("stroke-width", 1.6).attr("stroke-dasharray", "3 3");
  g.append("text").attr("class", "ap-label hot").attr("x", 10).attr("y", 15).text(iata(ap));
}
function alertPlane(pos, prev, state, label, onClick, pulse) {
  const col = sv(state);
  const g = cs(pos.longitude, pos.latitude, "cs plane").attr("tabindex", 0).attr("role", "button").attr("aria-label", `${label}, ${stateName(state)}`);
  if (pulse) g.append("circle").attr("class", "ring pulse").attr("r", 14).attr("stroke", col);
  g.append("circle").attr("r", 14).attr("fill", `color-mix(in srgb, ${col} 18%, transparent)`);
  g.append("path").attr("d", PLANE).attr("fill", col).attr("stroke", "var(--sea)").attr("stroke-width", 1.2).attr("transform", `rotate(${headingOf(pos, prev)}) scale(.95)`);
  g.append("text").attr("class", "fl-label").attr("x", 17).attr("y", -8).attr("fill", col).text(label);
  if (onClick) g.on("click", (e) => { e.stopPropagation(); onClick(); }).on("keydown", (e) => { if (e.key === "Enter") onClick(); });
}

function drawOverlay() {
  if (!M.svg || !M.W) return;
  M.over.selectAll("*").remove();
  if (S.route.view === "alert") { $("nolive").hidden = true; return drawAlertOverlay(); }

  // alert airports: origin and planned destination (dot), candidate (its own mark)
  const cands = new Set(S.alerts.filter((a) => a.candidate_airport).map((a) => a.candidate_airport.icao));
  const aps = new Map();
  for (const a of S.alerts) for (const ap of [a.origin, a.planned_destination]) if (ap && !cands.has(ap.icao)) aps.set(ap.icao, ap);
  for (const ap of aps.values()) airportDot(ap, true);
  for (const a of S.alerts) if (a.candidate_airport) candidateMark(a.candidate_airport, a.candidate_confirmed);

  // flights without an alert: small and translucent; they fade as their data gets older
  // path of the clicked flight: planned route (dashed) and the track flown so far
  const fo = S.focus && S.live.find((f) => f.flight_id === S.focus.flight.flight_id);
  if (fo) {
    if (fo.planned_destination) M.over.append("path").attr("class", "planned").attr("d", M.path({ type: "LineString", coordinates: [ll(fo.origin), ll(fo.planned_destination)] }));
    const pts = (S.focus.track || []).map(ll);
    pts.push(ll(fo.position));
    if (pts.length > 1) M.over.append("path").attr("class", "track").attr("d", M.path({ type: "LineString", coordinates: pts }));
    for (const ap of [fo.origin, fo.planned_destination]) if (ap && !cands.has(ap.icao)) airportDot(ap, true);
  }
  if (!S.onlyAlerts) for (const f of S.live) {
    if (f.alert_id) continue;
    const p = f.position, age = ago(p.observed_at) ?? 0;
    const g = cs(p.longitude, p.latitude, "cs plane normal" + (fo && fo.flight_id === f.flight_id ? " focused" : "")).attr("tabindex", 0).attr("role", "button").attr("aria-label", `${airline(f.airline_code)} ${f.flight_number}`);
    g.append("circle").attr("class", "hit").attr("r", 10);
    g.append("path").attr("d", PLANE).attr("transform", `rotate(${headingOf(p)}) scale(.62)`).attr("opacity", Math.max(0.35, 1 - age / 60));
    g.append("title").text(`${f.airline_code} ${f.flight_number} · ${iata(f.origin)} → ${iata(f.planned_destination)}`);
    g.on("click", (e) => { e.stopPropagation(); focusFlight(f, e); });
  }
  $("nolive").hidden = S.live.length > 0 || !S.summary;
  // flights with an alert: larger, colored by phase, labelled with the flight number
  for (const f of S.live) {
    if (!f.alert_id) continue;
    alertPlane(f.position, null, f.alert_state, `${airline(f.airline_code)} ${f.flight_number}`, () => { location.hash = "alert-" + f.alert_id; }, true);
  }
}

function drawAlertOverlay() {
  const a = S.detail;
  if (!a) return;
  if (a.planned_destination) M.over.append("path").attr("class", "planned").attr("d", M.path({ type: "LineString", coordinates: [ll(a.origin), ll(a.planned_destination)] }));
  if (a.track.length > 1) {
    const tp = M.over.append("path").attr("class", "track").attr("d", M.path({ type: "LineString", coordinates: a.track.map(ll) }));
    if (!S.trackDrawn && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
      const L = tp.node().getTotalLength();
      tp.attr("stroke-dasharray", `${L} ${L}`).attr("stroke-dashoffset", L).transition().delay(300).duration(900).attr("stroke-dashoffset", 0).on("end", () => tp.attr("stroke-dasharray", null));
    }
    S.trackDrawn = true;
  }
  const cand = a.candidate_airport;
  for (const ap of [a.origin, a.planned_destination]) if (ap && (!cand || ap.icao !== cand.icao)) airportDot(ap, true);
  if (cand) candidateMark(cand, a.candidate_confirmed);
  const last = a.track.at(-1), prev = a.track.at(-2);
  if (last && !last.on_ground && a.status === "active") alertPlane(last, prev, a.state, `${airline(a.airline_code)} ${a.flight_number}`, null, a.state !== "landed");
}

function fit(animate) {
  if (!M.svg || !M.W) return;
  let pts;
  if (S.route.view === "alert") {
    const a = S.detail;
    if (!a) return;
    pts = [a.origin, a.planned_destination, a.candidate_airport, ...a.track].filter(Boolean).map(ll);
  } else {
    pts = S.live.map((f) => ll(f.position));
    for (const a of S.alerts) for (const ap of [a.origin, a.candidate_airport]) if (ap) pts.push(ll(ap));
  }
  let t = d3.zoomIdentity;
  if (pts.length) {
    const xy = pts.map((p) => M.proj(p));
    const [x0, x1] = d3.extent(xy, (p) => p[0]), [y0, y1] = d3.extent(xy, (p) => p[1]);
    const share = S.route.view === "alert" ? 0.6 : 0.8;
    const s = Math.max(1, Math.min(80, share / Math.max((x1 - x0 || 1) / M.W, (y1 - y0 || 1) / M.H, 0.02)));
    t = d3.zoomIdentity.translate(M.W / 2, M.H / 2).scale(s).translate(-(x0 + x1) / 2, -(y0 + y1) / 2);
  }
  (animate ? M.svg.transition().duration(750) : M.svg).call(M.zoom.transform, t);
}

// Flight facts shown on the map card and the alert page: only what the API sends.
const EMERGENCY = { "7500": "hijack", "7600": "radio failure", "7700": "emergency" };
function flightFacts(f, pos) {
  const rows = [];
  const add = (k, v) => { if (v != null && v !== "") rows.push([k, v]); };
  add("Aircraft", [f.aircraft_type, f.registration].filter(Boolean).map(esc).join(" · ") || null);
  add("Callsign", f.callsign ? `<span class="mono">${esc(f.callsign)}</span>` : null);
  if (pos) {
    const vr = pos.vertical_rate_fpm;
    const trend = vr == null || Math.abs(vr) < 300 ? "" : vr > 0 ? ` <span class="vr">▲ ${nf.format(vr)} fpm</span>` : ` <span class="vr">▼ ${nf.format(-vr)} fpm</span>`;
    add("Altitude", pos.altitude_ft != null ? `${nf.format(pos.altitude_ft)} ft${trend}` : null);
    add("Speed", pos.ground_speed_kt != null ? `${pos.ground_speed_kt} kt` : null);
    add("Heading", pos.heading_deg != null ? `${pos.heading_deg}°` : null);
  }
  if (f.squawk) add("Squawk", EMERGENCY[f.squawk] ? `<b class="sq">${esc(f.squawk)} · ${EMERGENCY[f.squawk]}</b>` : esc(f.squawk));
  add("Took off", f.takeoff_at ? hm(f.takeoff_at) : null);
  add("ETA", f.eta ? hm(f.eta) : null);
  const src = f.source || (f.collection_method === "hybrid" ? "OpenSky" : null);
  if (pos) add("Last data", `${agoTxt(ago(pos.observed_at))}${pos.observed_at ? ` · ${new Date(pos.observed_at).toISOString().slice(11, 19)}Z` : ""}${src ? ` · ${esc(src === "fr24" ? "FR24" : src === "opensky" ? "OpenSky" : src)}` : ""}`);
  return rows;
}
function showPopup(f, e) {
  const p = $("popup"), host = $("map").getBoundingClientRect(), pos = f.position;
  const rows = [["Route", `${code(f.origin)} → ${code(f.planned_destination)}`], ...flightFacts(f, pos)];
  p.innerHTML = `<button class="x" aria-label="Close">×</button><div class="flight">${fl(f)}</div>
    <dl>${rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}</dl>`;
  p.hidden = false;
  p.style.left = Math.max(8, Math.min(e.clientX - host.left + 14, host.width - 274)) + "px";
  p.style.top = Math.max(8, Math.min(e.clientY - host.top + 14, host.height - p.offsetHeight - 10)) + "px";
  p.querySelector(".x").onclick = hidePopup;
}
function hidePopup() { $("popup").hidden = true; }

async function focusFlight(f, e) {
  S.focus = { flight: f, track: null };
  showPopup(f, e);
  drawOverlay();
  loadFocusTrack();
}
async function loadFocusTrack() {
  const id = S.focus && S.focus.flight.flight_id;
  if (!id) return;
  try {
    const track = await api(`/flights/${encodeURIComponent(id)}/track`);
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

// ---------------------------------------------------------------- history
async function loadHistory() {
  const q = new URLSearchParams({ status: "closed" });
  if ($("f-from").value) q.set("date_from", $("f-from").value);
  if ($("f-to").value) q.set("date_to", $("f-to").value);
  const air = $("f-air").value.trim().toUpperCase();
  if (air) q.set("airline", AIRLINE_ICAO[air] || air);
  if ($("f-method").value) q.set("method", $("f-method").value);
  try {
    const rows = await api("/alerts?" + q);
    $("hcount").textContent = `${rows.length} closed`;
    $("hbody").innerHTML = rows.length ? rows.map((a) => `<tr data-id="${esc(a.id)}">
      <td class="mono">${dmy(a.operational_date)}</td><td class="mono"><b>${fl(a)}</b></td>
      <td class="mono">${code(a.origin)} → ${code(a.planned_destination)}</td><td>${TYPE[a.event_type] || esc(a.event_type)}</td><td>${methodTag(a.collection_method) || "—"}</td>
      <td class="mono">${a.actual_landing_airport ? `${code(a.actual_landing_airport)} · ${esc(a.actual_landing_airport.name)}` : "—"}</td>
      <td class="mono">${hm(a.actual_landing_at)}</td><td class="mono">${hm(a.detected_at)}</td><td class="mono">${hm(a.closed_at)}</td>
      <td>${CLOSURE[a.closure_reason] || esc(a.closure_reason || "—")}</td></tr>`).join("")
      : `<tr><td colspan="10" class="empty">No closed diversions in this period.</td></tr>`;
  } catch (e) {
    $("hbody").innerHTML = `<tr><td colspan="10" class="empty">Could not load the history. Is the API running?</td></tr>`;
  }
}
$("hf").addEventListener("input", loadHistory);
$("hf").addEventListener("submit", (e) => e.preventDefault());
$("hbody").addEventListener("click", (e) => { const tr = e.target.closest("tr[data-id]"); if (tr) location.hash = "alert-" + tr.dataset.id; });

// ---------------------------------------------------------------- data and navigation
function showError(msg) { $("err").textContent = msg; $("err").hidden = !msg; }

async function loadLive() {
  try {
    const [summary, alerts, live] = await Promise.all([api("/summary"), api("/alerts?status=active"), api("/flights/live")]);
    if (S.seen) for (const a of alerts) if (!S.seen.has(a.id)) S.newSince.set(a.id, Date.now());
    S.seen = new Set(alerts.map((a) => a.id));
    const off = new Set((S.airlines || []).filter((a) => !a.enabled).map((a) => a.icao));
    Object.assign(S, { summary, alerts: alerts.filter((a) => !off.has(a.airline_code)), live: live.filter((f) => !off.has(f.airline_code)) });
    if (S.focus) {
      if (live.some((f) => f.flight_id === S.focus.flight.flight_id && !f.alert_id)) loadFocusTrack();
      else S.focus = null;
    }
    showError("");
  } catch (e) {
    showError("No response from the API. Retrying in 1 min.");
  }
  renderTop();
  if (S.route.view === "live") {
    renderCenter();
    drawOverlay();
    if (!S.fitted && M.svg) { fit(false); S.fitted = true; }
  }
}

async function loadDetail(id) {
  try {
    const d = await api(`/alerts/${encodeURIComponent(id)}`);
    if (S.route.id !== id) return;
    const first = !S.detail || S.detail.id !== id;
    S.detail = d;
    renderAlertPage();
    drawOverlay();
    if (first) fit(true);
  } catch (e) {
    if (S.route.id !== id) return;
    $("adetail").innerHTML = `<div class="empty">Alert not found.</div>`;
  }
}

function route() {
  const h = location.hash.slice(1);
  const m = h.match(/^alert-([0-9a-f-]{36})$/i);
  const view = m ? "alert" : h === "history" ? "hist" : "live";
  S.route = { view, id: m ? m[1] : null };
  S.focus = null;
  hidePopup();
  $("view-live").hidden = view !== "live";
  $("view-alert").hidden = view !== "alert";
  $("view-hist").hidden = view !== "hist";
  $("tab-live").setAttribute("aria-selected", view !== "hist");
  $("tab-hist").setAttribute("aria-selected", view === "hist");
  document.querySelector(".chips").hidden = view === "alert";
  const map = $("map");
  if (view === "alert") {
    S.newSince.delete(S.route.id);
    if (!S.detail || S.detail.id !== S.route.id) { S.detail = null; S.trackDrawn = false; }
    $("agrid").prepend(map);
    renderAlertPage();
    loadDetail(S.route.id);
  } else if (view === "live") {
    $("view-live").prepend(map);
    S.detail = null;
    renderCenter();
    requestAnimationFrame(() => { layoutMap(); fit(true); });
  } else {
    loadHistory();
  }
}
$("tab-live").onclick = () => { location.hash = "map"; };
$("tab-hist").onclick = () => { location.hash = "history"; };
window.addEventListener("hashchange", route);

// History opens on the last 7 days.
const today = new Date();
$("f-to").value = today.toISOString().slice(0, 10);
$("f-from").value = new Date(today - 7 * 86400000).toISOString().slice(0, 10);
// FR24 data is kept for 30 days at most, so the history can't go further back.
const oldest = new Date(today - 30 * 86400000).toISOString().slice(0, 10);
for (const id of ["f-from", "f-to"]) { $(id).min = oldest; $(id).max = $("f-to").value; }
$("f-from").addEventListener("change", () => { if ($("f-from").value < oldest) $("f-from").value = oldest; });

route();
fetch("world.json")
  .then((r) => r.json())
  .then((world) => { initMap(world); route(); return loadLive(); })
  .catch(() => { $("map").insertAdjacentHTML("afterbegin", `<p class="empty">Could not load the map outline.</p>`); loadLive(); });
loadMethods();
loadAirlines();
checkHealth();
setInterval(() => {
  loadAirlines();
  checkHealth();
  loadLive();
  loadMethods();
  if (S.route.view === "alert") loadDetail(S.route.id);
  if (S.route.view === "hist") loadHistory();
}, REFRESH_MS);
setInterval(renderTop, 15_000);

// Countdown to the next collection cycle. Uses /summary.next_cycle_at when the API sends it,
// otherwise the last cycle plus the active method's interval.
let reloadedFor = null;
function nextCycleAt() {
  const s = S.summary;
  if (!s) return null;
  if (s.next_cycle_at) return new Date(s.next_cycle_at);
  const opt = S.methods && S.methods.options.find((o) => o.id === S.methods.active);
  if (!s.last_cycle_at || !opt || opt.interval_minutes == null) return null;
  return new Date(new Date(s.last_cycle_at).getTime() + opt.interval_minutes * 60000);
}
function tick() {
  const el = $("nextc");
  if (!el) return;
  const last = S.summary && S.summary.last_cycle_at ? `last ${new Date(S.summary.last_cycle_at).toISOString().slice(11, 19)}Z` : "";
  const at = nextCycleAt();
  if (!at) { el.textContent = last; return; }
  const sec = Math.round((at - Date.now()) / 1000);
  const pre = last ? last + " · " : "";
  if (sec > 0) {
    const h = Math.floor(sec / 3600), mm = Math.floor((sec % 3600) / 60), ss = String(sec % 60).padStart(2, "0");
    el.textContent = `${pre}next in ${h ? `${h}:${String(mm).padStart(2, "0")}` : mm}:${ss}`;
    el.classList.remove("due");
  } else {
    el.textContent = pre + (sec > -300 ? "next cycle running…" : "next cycle overdue: is the worker running?");
    el.classList.add("due");
    // Fetch the new numbers shortly after the cycle should have finished (once per cycle).
    if (sec <= -20 && reloadedFor !== at.getTime()) { reloadedFor = at.getTime(); loadLive(); loadMethods(); }
  }
  if (S.summary && S.summary.next_follow_up_at) {
    const f = Math.round((new Date(S.summary.next_follow_up_at) - Date.now()) / 1000);
    if (f > 0 && f < sec) el.textContent += ` · alert check in ${f}s`;
  }
}
setInterval(tick, 1000);
