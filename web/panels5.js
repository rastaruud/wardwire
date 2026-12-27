"use strict";
// 0.18.0: click on a country (side panel) and the Radar tab (live map + request log with the rule behind every answer).
(() => {
  const { $, esc, fmt } = window.WW;
  async function api(path, body) {
    const opt = { credentials: "same-origin" };
    if (body !== undefined) Object.assign(opt, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const r = await fetch(path, opt);
    if (r.status === 401) { location.href = "/login"; throw new Error("auth"); }
    let j = {};
    try { j = await r.json(); } catch {}
    if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
    return j;
  }
  const isAdmin = () => !document.body.classList.contains("ro");
  const cname = (cc) => ((window.WW.names() || { names: {} }).names || {})[cc] || cc;
  const store = (k, v) => { try { localStorage.setItem(k, v); } catch {} };
  const fetchStore = (k, d) => { try { const v = localStorage.getItem(k); return v === null ? d : v; } catch { return d; } };

  // ------------------------------------------------------------ country panel
  let lastFocus = null, cpDest = null;
  function closePanel() { const p = $("cpanel"); if (p.hidden) return; p.hidden = true; if (lastFocus && lastFocus.focus) lastFocus.focus(); }
  function openPanel(title, sub, html) {
    $("cp-title").textContent = title; $("cp-sub").textContent = sub; $("cp-body").innerHTML = html; $("cp-msg").textContent = "";
    $("cpanel").hidden = false; $("cp-close").focus();
  }
  async function countryPanel(cc, kind) {
    const D = window.WW.getData();
    if (kind === "dns") {
      if (!cpDest) { try { cpDest = await api("/api/pihole/destinations"); } catch { return; } }
      const e = (cpDest.countries || []).find((c) => c.cc === cc);
      const rows = (e && e.list) || [];
      openPanel(cname(cc), e ? `${fmt(e.count)} DNS requests to ${rows.length} popular domains here (allowed, weighted by query count)` : "No data", rows.length ? rows.map((r) =>
        `<div class="cprow"><code>${esc(r.domain)}</code><span class="small muted">${fmt(r.count)}</span><div class="acts">
          <button class="btn ghost small" data-cp="lookup" data-d="${esc(r.domain)}" type="button">Look up</button>` +
        (isAdmin() ? `<button class="btn ghost small" data-cp="block" data-d="${esc(r.domain)}" type="button">Block…</button>
          <button class="btn ghost small" data-cp="allow" data-d="${esc(r.domain)}" type="button">Allow…</button>` : "") + `</div></div>`).join("")
        : `<p class="muted">Nothing to show.</p>`);
    } else {
      const bc = (D && D.ips && D.ips.by_country && D.ips.by_country[cc]) || null;
      const tot = ((D && D.ips && D.ips.countries) || []).find((c) => c.cc === cc);
      const list = (t, a, f) => (a && a.length ? `<h3 class="small">${t}</h3>` + a.map((x) => `<div class="cprow"><span>${esc(f(x))}</span><span class="small muted">${fmt(x.count)}</span></div>`).join("") : "");
      openPanel(cname(cc), tot ? `${fmt(tot.count)} blocked IP entries are hosted here` : "No data",
        bc ? list("Networks", bc.asns, (x) => `AS${x.asn} ${x.org || ""}`) + list("Feeds that list them", bc.feeds, (x) => x.name) : `<p class="muted">No breakdown for this country (only the 60 largest are kept).</p>`);
    }
  }
  document.addEventListener("click", (e) => {
    const c = e.target.closest("svg .cc[data-cc]");
    if (c) { lastFocus = c; countryPanel(c.dataset.cc, c.closest("svg").dataset.kind); return; }
    const b = e.target.closest("[data-cp]");
    if (!b) return;
    const d = b.dataset.d;
    if (b.dataset.cp === "lookup") { closePanel(); location.hash = "#overview"; window.WW.doLookup(d); return; }
    newRule(b.dataset.cp === "block" ? "deny" : "allow", d, $("cp-msg"));
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closePanel();
    if ((e.key === "Enter" || e.key === " ") && e.target.matches && e.target.matches("svg .cc[data-cc]")) { e.preventDefault(); e.target.dispatchEvent(new MouseEvent("click", { bubbles: true })); }
  });
  $("cp-close").addEventListener("click", closePanel);

  // create an exact-domain rule (asks first; the server may ask again for risky ones)
  async function newRule(type, domain, msgEl) {
    const verb = type === "deny" ? "Block" : "Allow";
    if (!(await window.WW.ask(`${verb} this domain?`, `${verb} ${domain} on all Pi-holes (group Default).`, verb))) return;
    const b = { op: "add", type, mode: "domain", value: domain, groups: ["Default"], node: "all", note: "from map/radar" };
    try {
      let j = await api("/api/rules", b);
      if (j.needs_confirm) {
        if (!(await window.WW.ask(`${verb} this domain?`, `${domain} needs a second confirmation.`, verb))) return;
        j = await api("/api/rules", { ...b, confirmed: true });
      }
      msgEl.textContent = j.ok ? `${verb} rule saved for ${domain}.` : "Not saved.";
    } catch (e) { msgEl.textContent = e.message; }
  }

  // ------------------------------------------------------------ radar
  const R = { seq: 0, events: [], timer: null, paused: false, live: false, queue: [], world: null, cent: {}, proj: null, seen: new Set(), ca: 0, cb: 0, top: {}, open: null, busy: false, errors: 0 };
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "local time";
  $("rd-tz").textContent = tz;
  const logOpen = () => fetchStore("ww-log-open", "1") === "1";
  function applyLogOpen() { const o = logOpen(); $("rd-logbody").hidden = !o; $("rd-tog").setAttribute("aria-expanded", String(o)); document.querySelector(".rd-chev").textContent = o ? "▾" : "▸"; }
  $("rd-tog").addEventListener("click", () => { store("ww-log-open", logOpen() ? "0" : "1"); applyLogOpen(); });
  applyLogOpen();

  // home = region of the browser language (blocked requests flash there); no setting
  const homeCc = () => ((navigator.language || "en-US").split("-")[1] || "CH").toUpperCase();
  function homeSetup() {}
  // "Show": all origins (empty selection) or any number of countries
  let SHOW = [];
  try { SHOW = JSON.parse(fetchStore("ww-radar-countries", "[]")); if (!Array.isArray(SHOW)) SHOW = []; } catch { SHOW = []; }
  R.show = new Set(SHOW);
  const MD = [];
  const mdOpts = { all: "All origins", search: true, selected: SHOW, noItems: "Loading",
    items: () => { const n = (window.WW.names() || { names: {} }).names || {}; return Object.keys(n).filter((c) => c.length === 2).map((c) => ({ v: c, l: n[c] })).sort((a, b) => a.l.localeCompare(b.l)); },
    onChange: (a) => { R.show = new Set(a); store("ww-radar-countries", JSON.stringify(a)); R.queue.length = 0; for (const m of MD) if (m.get().join() !== a.join()) m.set(a); } };
  for (const id of ["rd-scope", "ov-scope"]) MD.push(window.WW.multiDrop($(id), mdOpts));
  window.WW.setRadarShow = (a) => { for (const m of MD) m.set(a); mdOpts.onChange(a); };
  $("rd-live").checked = fetchStore("ww-radar-live", "0") === "1";
  R.live = $("rd-live").checked;
  $("rd-trails").value = fetchStore("ww-radar-trails", "1");
  $("ov-trails").value = $("rd-trails").value; $("ov-live").checked = R.live;
  for (const id of ["rd-trails", "ov-trails"]) $(id).addEventListener("change", (e) => { store("ww-radar-trails", e.target.value); $("rd-trails").value = $("ov-trails").value = e.target.value; });
  $("rd-hide").checked = fetchStore("ww-radar-hide", "0") === "1";
  $("rd-hide").addEventListener("change", (e) => { store("ww-radar-hide", $("rd-hide").checked ? "1" : "0"); renderLog(); });
  $("rd-filter").addEventListener("change", renderLog);
  for (const id of ["rd-live", "ov-live"]) $(id).addEventListener("change", (e) => { $("rd-live").checked = $("ov-live").checked = e.target.checked; R.live = $("rd-live").checked; store("ww-radar-live", R.live ? "1" : "0"); schedule(true); });
  $("rd-pause").addEventListener("click", () => { R.paused = !R.paused; $("rd-pause").textContent = R.paused ? "Resume" : "Pause"; if (!R.paused) renderLog(); });

  async function centroids() {
    if (R.world) return;
    const g = await window.WW.geo();
    R.world = g;
    const feats = topojson.feature(g.topo, g.topo.objects.countries).features.filter((f) => +f.id !== 10);
    const proj = d3.geoEqualEarth().fitExtent([[6, 6], [954, 474]], { type: "Sphere" });
    const alpha = Object.fromEntries(Object.entries(g.names.numeric).map(([a, n]) => [n, a]));
    for (const f of feats) { const a = alpha[+f.id]; if (a) { const [x, y] = proj(d3.geoCentroid(f)); R.cent[a] = [x, y]; } }
  }
  async function drawBase() {
    const g = await window.WW.geo();
    R.world = g;
    const feats = topojson.feature(g.topo, g.topo.objects.countries).features.filter((f) => +f.id !== 10);
    const proj = d3.geoEqualEarth().fitExtent([[6, 6], [954, 474]], { type: "Sphere" });
    const path = d3.geoPath(proj);
    const alpha = Object.fromEntries(Object.entries(g.names.numeric).map(([a, n]) => [n, a]));
    R.proj = proj; R.cent = {};
    for (const f of feats) { const a = alpha[+f.id]; if (a) { const [x, y] = proj(d3.geoCentroid(f)); R.cent[a] = [x, y]; } }
    $("rd-map").innerHTML = `<svg viewBox="0 0 960 480" role="img" aria-label="Radar map: pulses show DNS requests by destination country"><g>${feats.map((f) => `<path d="${path(f)}" fill="var(--nodata)"/>`).join("")}</g><g id="rd-pulses"></g></svg>`;
  }

  function pulse(ev) {
    const rdp = $("rd-pulses"), onRadar = !!(rdp && location.hash === "#radar");
    const svg = onRadar ? rdp : $("ov-pulses"); if (!svg) return;
    const home = R.cent[homeCc()] || R.cent.CH || [480, 240];
    const blocked = ev.s === "b";
    if (onRadar && R.show.size && !blocked && !R.show.has(ev.cc)) return;   // Radar page only: chosen countries; the Overview map always shows everything
    const known = !!R.cent[ev.cc], at = blocked || !known ? home : R.cent[ev.cc];   // country not known (yet): grey flash at home, nothing is dropped
    const first = !blocked && ev.cc && R.cent[ev.cc] && !R.seenCc.has(ev.cc);
    if (first) R.seenCc.add(ev.cc);
    const col = blocked ? "var(--crit)" : !known ? "var(--muted, #888)" : first ? "var(--warn)" : "var(--good)";
    const g = document.createElementNS("http://www.w3.org/2000/svg", "g");
    if (!blocked && known && $("rd-trails").value === "1" && at !== home) {
      const l = document.createElementNS("http://www.w3.org/2000/svg", "line");
      l.setAttribute("x1", home[0]); l.setAttribute("y1", home[1]); l.setAttribute("x2", at[0]); l.setAttribute("y2", at[1]);
      l.setAttribute("stroke", col); l.setAttribute("stroke-opacity", ".8"); l.setAttribute("stroke-width", "1.8"); g.appendChild(l);
    }
    const c = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    c.setAttribute("cx", at[0]); c.setAttribute("cy", at[1]); c.setAttribute("r", "5"); c.setAttribute("stroke", "var(--surface)"); c.setAttribute("stroke-width", "1.5"); c.setAttribute("fill", col);
    g.appendChild(c); svg.appendChild(g);
    if (c.animate) {
      const a = c.animate([{ r: 4, opacity: 0.95 }, { r: 20, opacity: 0 }], { duration: 1800, easing: "ease-out" });
      a.onfinish = () => g.remove();
    } else setTimeout(() => g.remove(), 1800);
    while (svg.childNodes.length > 80) svg.removeChild(svg.firstChild);
  }
  R.seenCc = new Set();

  function pump() {                                    // drain the queue evenly over the time to the next poll
    if (R.paused || !R.queue.length) return;
    const n = Math.max(1, Math.ceil(R.queue.length / 8));
    for (let i = 0; i < n && R.queue.length; i++) pulse(R.queue.shift());
  }

  function counters() {
    $("rd-ca").textContent = fmt(R.ca); $("rd-cb").textContent = fmt(R.cb);
    const top = Object.entries(R.top).sort((a, b) => b[1] - a[1]).slice(0, 6);
    $("rd-top").innerHTML = top.length ? `<p class="small muted">Top destinations</p>` + top.map(([d, n]) => `<div class="cprow"><code>${esc(d)}</code><span class="small muted">${fmt(n)}</span></div>`).join("") : "";
  }

  const hhmmss = (t) => new Date(t * 1000).toLocaleTimeString([], { hour12: false });
  function whyText(ev) {
    if (ev.s === "a") return ev.rule ? `allow rule: ${ev.rule.domain}` : "";
    if (ev.why && ev.why.list) return `list: ${ev.why.list}`;
    if (ev.rule) return `${ev.rule.kind} rule: ${ev.rule.domain}`;
    return ev.how || "";
  }
  function renderLog() {
    const f = $("rd-filter").value, hide = $("rd-hide").checked;
    const rows = R.events.filter((e) => !f || e.s === f).slice(-300).reverse();
    $("rd-num").textContent = fmt(rows.length);
    if (R.open !== null && R.paused !== "row") { /* keep the open row until closed */ }
    $("rd-log").innerHTML = `<table class="rltable rd-table"><thead><tr><th>Time (${esc(tz)})</th><th>Result</th><th>Domain</th><th>Client</th><th>Why</th><th>Pi-hole</th></tr></thead><tbody>` +
      rows.map((e) => `<tr class="rd-row ${e.s === "b" ? "rd-b" : "rd-a"}" data-seq="${e.seq}" tabindex="0" aria-expanded="${R.open === e.seq}">
        <td>${hhmmss(e.t)}</td><td>${e.s === "b" ? '<span class="crit"><b aria-hidden="true">✕</b> Blocked</span>' : '<span class="ok"><b aria-hidden="true">✓</b> Allowed</span>'}</td>
        <td><code>${esc(e.domain)}</code></td><td>${hide ? "•••" : esc(e.client || "")}</td><td class="small">${esc(whyText(e))}</td><td class="small muted">${esc(e.node)}</td></tr>` +
        (R.open === e.seq ? `<tr class="rd-detail"><td colspan="6">${detail(e)}</td></tr>` : "")).join("") + `</tbody></table>`;
  }
  function detail(e) {
    const bits = [`<p class="small">${esc(e.how || "")}${e.cc ? ` · destination country: ${esc(cname(e.cc))}` : ""}${e.type ? ` · type ${esc(e.type)}` : ""}</p>`];
    if (e.why && e.why.list) bits.push(`<p class="small">Blocked by the list <b>${esc(e.why.list)}</b>. A single list entry cannot be edited here; you can allow the domain instead.</p>`);
    if (e.rule) bits.push(`<p class="small">Rule: ${esc(e.rule.type === "allow" ? "Allow" : "Block")} · ${esc(e.rule.kind)} · <code>${esc(e.rule.domain)}</code> ${e.rule.enabled ? "" : "(disabled)"} ${e.rule.ours ? "" : "· made by hand in Pi-hole"}${e.rule.comment ? ` · ${esc(e.rule.comment)}` : ""}</p>`);
    if (isAdmin()) {
      const a = [];
      if (e.rule) a.push(`<button class="btn small" data-rd="edit" data-seq="${e.seq}" type="button">Edit this rule</button>`);
      if (e.s === "b") a.push(`<button class="btn ghost small" data-rd="allow" data-seq="${e.seq}" type="button">Allow this domain (new rule)…</button>`);
      else a.push(`<button class="btn ghost small" data-rd="block" data-seq="${e.seq}" type="button">Block this domain (new rule)…</button>`);
      a.push(`<button class="btn ghost small" data-rd="lookup" data-seq="${e.seq}" type="button">Look up</button>`);
      bits.push(`<div class="inline wrap">${a.join("")}</div><p class="cpmsg" id="rd-msg"></p>`);
    }
    return bits.join("");
  }
  $("rd-log").addEventListener("click", async (ev) => {
    const b = ev.target.closest("[data-rd]");
    if (b) {
      const e = R.events.find((x) => x.seq === +b.dataset.seq); if (!e) return;
      if (b.dataset.rd === "lookup") { location.hash = "#overview"; window.WW.doLookup(e.domain); }
      else if (b.dataset.rd === "edit") { if (!(await window.WW.openRuleEditor({ type: e.rule.type, kind: e.rule.kind, domain: e.rule.domain }))) $("rd-msg").textContent = "Rule not found any more."; }
      else await newRule(b.dataset.rd === "block" ? "deny" : "allow", e.domain, $("rd-msg"));
      return;
    }
    const tr = ev.target.closest("tr.rd-row"); if (!tr) return;
    const s = +tr.dataset.seq; R.open = R.open === s ? null : s; renderLog();
  });
  $("rd-log").addEventListener("keydown", (e) => { if ((e.key === "Enter" || e.key === " ") && e.target.matches("tr.rd-row")) { e.preventDefault(); e.target.click(); } });

  async function poll() {
    if (R.busy) return; R.busy = true;
    try {
      const j = await api("/api/radar?after=" + R.seq);
      if (!j.enabled) { $("rd-status").textContent = "Pi-hole is not connected (Settings → Connections)."; return; }
      const first = R.seq === 0;
      for (const e of j.events || []) {
        if (R.seen.has(e.seq)) continue;
        R.seen.add(e.seq); R.events.push(e);
        if (e.s === "b") R.cb++; else R.ca++;
        R.top[e.domain] = (R.top[e.domain] || 0) + 1;
        if (!first || R.queue.length < 80) R.queue.push(e);
      }
      R.seq = Math.max(R.seq, j.seq || 0);
      if (R.events.length > 1500) R.events.splice(0, R.events.length - 1500);
      const err = (j.errors && Object.keys(j.errors).length) ? " · " + Object.entries(j.errors).map(([n, m]) => `${n}: ${m}`).join(", ") : "";
      $("rd-status").textContent = `${R.live ? "Live: every 10 s" : "Replay: updated once a minute"} · server time ${j.server_time ? new Date(j.server_time * 1000).toLocaleTimeString([], { hour12: false }) : ""} (${tz})${err}`;
      counters();
      if (!R.paused && R.open === null) renderLog();
    } catch (e) { $("rd-status").textContent = e.message; }
    finally { R.busy = false; }
  }
  function schedule(now) {
    clearTimeout(R.timer);
    R.timer = null;
    if (!wanted()) return;
    const go = async () => { if (!wanted()) { R.timer = null; return; } await poll(); R.timer = setTimeout(go, R.live ? 10000 : 60000); };
    if (now) go(); else R.timer = setTimeout(go, R.live ? 10000 : 60000);
  }
  // Overview: map style "Radar" puts the pulses on the main map
  const ovWanted = () => fetchStore("ww-mapstyle", "shaded") === "radar" && isAdmin() && (location.hash === "" || location.hash === "#overview");
  const wanted = () => location.hash === "#radar" || ovWanted();
  window.WW.radarOverlay = async (el) => {
    if (!isAdmin()) return;
    await centroids(); homeSetup();
    const svg = el.querySelector("svg"); if (!svg) return;
    const g = document.createElementNS("http://www.w3.org/2000/svg", "g");
    g.id = "ov-pulses"; g.setAttribute("pointer-events", "none"); svg.appendChild(g);
    if (!R.timer) schedule(true);
  };
  // page load with style Radar: drawWorld ran before this file existed, so attach the overlay once the map is there
  let tries = 0;
  const attach = setInterval(() => {
    if (!ovWanted() || $("ov-pulses") || ++tries > 40) { if (tries > 40 || $("ov-pulses")) clearInterval(attach); return; }
    const el = $("map");
    if (el && el.querySelector("svg")) window.WW.radarOverlay(el);
  }, 500);
  setInterval(() => { if (wanted()) pump(); }, 400);

  // a map that has just been opened shows the latest requests at once instead of staying empty until the next poll
  const warm = () => { if (!R.queue.length) R.queue.push(...R.events.slice(-20)); };
  async function enter() {
    homeSetup();
    if (!$("rd-map").firstChild) { try { await drawBase(); } catch {} }          // the Overview radar may have loaded the geo data already
    schedule(true);
  }
  document.addEventListener("ww:tab", (e) => {
    if (e.detail === "overview" && ovWanted()) {                       // back on the Overview: poll at once and make sure the overlay is on the map
      warm(); schedule(true);
      setTimeout(() => { const el = $("map"); if (el && el.querySelector("svg") && !$("ov-pulses")) window.WW.radarOverlay(el); }, 300);
      return;
    }
    if (e.detail === "radar") { warm(); enter(); } else schedule(false); if (e.detail !== "overview") closePanel(); });
  document.addEventListener("ww:mapstyle", () => { if (ovWanted()) { warm(); schedule(true); } else if (!wanted()) { clearTimeout(R.timer); R.timer = null; } });   // switched to Radar: poll at once, do not wait for the 60 s timer
  if (location.hash === "#radar") enter();
})();

// Overview: the radar settings bar shows while the Overview is being edited and the map style is Radar
(() => {
  const $ = (id) => document.getElementById(id);
  const sync = () => { const b = $("ov-radar-set"); let m = "shaded"; try { m = localStorage.getItem("ww-mapstyle") || m; } catch {} if (b) b.hidden = m !== "radar"; };
  document.addEventListener("ww:mapstyle", sync); document.addEventListener("ww:tab", sync); sync();
})();
