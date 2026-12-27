"use strict";
// Pi-hole tab, settings tab, feed management and lookup actions. Uses helpers exported by app.js (window.WW).
(() => {
  const { $, esc, fmt, ago, zone } = window.WW;
  let CFG = null, SET = null, PH = null, phTimer = null;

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
  const say = (id, text, cls) => { const el = $(id); if (el) { el.textContent = text; el.className = "small " + (cls || "muted"); } };

  // ------------------------------------------------------------------ Pi-hole
  const dur = (ts) => (ts ? ago(new Date(ts * 1000).toISOString()) : "unknown");

  const lab = (n) => n.desc ? `${n.name} (${n.desc})` : n.name;
  window.WW.lab = lab;
  function nodeTile(n) {
    if (!n.online) {
      return `<div class="node down"><h3><span>${esc(lab(n))}</span><span class="badge"><b aria-hidden="true">✕</b> offline</span></h3>
        <div class="sub">${esc(n.url)}</div><p>${esc(n.error || "not reachable")}</p></div>`;
    }
    const off = n.blocking && n.blocking !== "enabled";
    const v = n.version || {};
    return `<div class="node ${off ? "warnstate" : "up"}">
      <h3><span>${esc(lab(n))}</span><span class="badge"><b aria-hidden="true">${off ? "!" : "✓"}</b> ${off ? "blocking " + esc(n.blocking) : "blocking on"}</span></h3>
      <div class="sub">${esc(n.url)} · ${esc(n.hostname || "")} · Pi-hole ${esc(v.core || "?")} / FTL ${esc(v.ftl || "?")} · ${n.latency_ms} ms</div>
      <div class="nodegrid">
        <div><b>${fmt(n.queries)}</b><span>queries</span></div>
        <div><b>${fmt(n.blocked)}</b><span>blocked</span></div>
        <div><b>${n.percent_blocked} %</b><span>blocked share</span></div>
        <div><b>${fmt(n.gravity)}</b><span>domains on lists</span></div>
        <div><b>${fmt(n.clients_active)}</b><span>active clients</span></div>
        <div><b>${fmt(n.cached)}</b><span>answered from cache</span></div>
      </div>
      <div class="sub" style="margin-top:8px">Gravity updated ${esc(dur(n.gravity_updated))}</div></div>`;
  }

  function vipBlock(v, nodes) {
    if (!v || !v.configured) return "";
    let state, cls;
    if (!v.online) { state = `The VIP ${esc(v.url)} does not answer (${esc(v.error || "unknown error")})`; cls = "crit"; }
    else if (v.holder) { state = `<b>${esc(v.holder)}</b> currently holds the VIP`; cls = "ok"; }
    else { state = esc(v.note || "VIP answers, holder unknown"); cls = "warn"; }
    const others = nodes.filter((n) => n.name !== v.holder).map((n) => n.name);
    return `<section class="card vip"><div><h2>Virtual IP</h2><div class="${cls}"><b aria-hidden="true">${cls === "ok" ? "✓" : "!"}</b> ${state}</div>
      ${v.holder && others.length ? `<p class="muted small">Standby: ${others.map(esc).join(", ")}</p>` : ""}</div>
      <code>${esc(v.url)}</code></section>`;
  }

  function driftBlock(d) {
    if (!d || !d.comparable) return `<p class="muted small">Needs both nodes online.</p>`;
    const li = (a) => a.length ? `<ul>${a.map((x) => `<li><code>${esc(x)}</code></li>`).join("")}</ul>` : "";
    return `<div class="${d.in_sync ? "ok" : "warn"}"><b aria-hidden="true">${d.in_sync ? "✓" : "!"}</b> ${d.in_sync ? "In sync" : "Out of sync"}
      <span class="muted small">· gravity ${fmt(d.gravity_a)} vs ${fmt(d.gravity_b)} (difference ${fmt(d.gravity_diff)})${d.version_mismatch ? " · versions differ" : ""}</span></div>
      ${d.lists_only_a.length ? `<details open><summary>Only on ${esc(d.nodes[0])} (${d.lists_only_a.length})</summary>${li(d.lists_only_a)}</details>` : ""}
      ${d.lists_only_b.length ? `<details open><summary>Only on ${esc(d.nodes[1])} (${d.lists_only_b.length})</summary>${li(d.lists_only_b)}</details>` : ""}`;
  }

  function renderPihole(s) {
    PH = s;
    $("ph-disabled").hidden = !!s.enabled;
    if (!s.enabled) { for (const id of ["ph-vip", "ph-nodes", "ph-drift", "ph-sec", "ph-topd", "ph-topc"]) $(id).innerHTML = ""; $("ph-checked").textContent = ""; renderStrip(); return; }
    $("ph-checked").textContent = `Checked ${zone(s.checked + "Z")} (UTC data, shown in your local time)`;
    $("ph-vip").innerHTML = vipBlock(s.vip, s.nodes);
    $("ph-nodes").innerHTML = s.nodes.map(nodeTile).join("");
    $("ph-drift").innerHTML = driftBlock(s.drift);
    const sec = s.security || {};
    if (!sec.available) $("ph-sec").innerHTML = `<p class="muted small">Needs a finished build (security list).</p>`;
    else {
      const rows = sec.clients.length
        ? `<div class="bars" id="ph-sec-bars"></div>` : `<p class="ok small"><b aria-hidden="true">✓</b> No client queried a security-listed domain in the last 24 hours.</p>`;
      $("ph-sec").innerHTML = rows + (sec.domains.length ? `<p class="muted small" style="margin-top:10px">Domains: ${sec.domains.map((d) => `<span class="tag">${esc(d.domain)} ×${d.count}</span>`).join("")}</p>` : "");
      if (sec.clients.length) window.WW.bars($("ph-sec-bars"), sec.clients.map((c) => ({ name: c.client, n: c.count })));
    }
    const merge = (key, name) => {
      const m = new Map();
      for (const n of s.nodes) if (n.online) for (const r of n[key]) { const k = r[name]; m.set(k, (m.get(k) || 0) + r.count); }
      return [...m].sort((a, b) => b[1] - a[1]).slice(0, 10).map(([k, v]) => ({ name: k, n: v }));
    };
    window.WW.bars($("ph-topd"), merge("top_domains", "domain"), { empty: "No data." });
    window.WW.bars($("ph-topc"), merge("top_clients", "name"), { empty: "No data." });
    renderStrip();
  }

  // compact status tiles on the overview (Homarr style)
  function renderStrip() {
    const el = $("ph-strip");
    if (!PH || !PH.enabled) { el.hidden = true; return; }
    el.hidden = false;
    const tiles = PH.nodes.map((n) => n.online
      ? `<div class="kpi tile ${n.blocking === "enabled" || !n.blocking ? "teal" : "amber"}"><div class="v">${n.percent_blocked} %</div><div class="l">${esc(lab(n))} · ${fmt(n.queries)} queries</div><div class="s">${n.blocking === "enabled" || !n.blocking ? "✓ blocking on" : "! blocking " + esc(n.blocking)}</div></div>`
      : `<div class="kpi tile red"><div class="v">offline</div><div class="l">${esc(lab(n))}</div><div class="s">✕ ${esc(n.error || "not reachable")}</div></div>`);
    const v = PH.vip || {};
    if (v.configured) {
      tiles.push(v.online && v.holder
        ? `<div class="kpi tile green"><div class="v">${esc(v.holder)}</div><div class="l">holds the VIP</div><div class="s">✓ ${esc(v.url)}</div></div>`
        : `<div class="kpi tile ${v.online ? "amber" : "red"}"><div class="v">VIP</div><div class="l">${v.online ? "holder unknown" : "not answering"}</div><div class="s">! ${esc(v.url)}</div></div>`);
    }
    const d = PH.drift;
    if (d && d.comparable) tiles.push(`<div class="kpi tile ${d.in_sync ? "grey" : "amber"}"><div class="v">${d.in_sync ? "in sync" : "drift"}</div><div class="l">adlists / gravity</div><div class="s">${d.in_sync ? "✓" : "!"} ${fmt(d.gravity_diff)} domains apart</div></div>`);
    el.innerHTML = tiles.join("");
  }

  async function loadPihole(force) {
    if (!CFG || !CFG.pihole) { renderPihole({ enabled: false }); document.dispatchEvent(new CustomEvent("ww:pihole", { detail: { enabled: false } })); return; }
    try { const s = await api("/api/pihole" + (force ? "?refresh=1" : "")); renderPihole(s); document.dispatchEvent(new CustomEvent("ww:pihole", { detail: s })); } catch (e) { if (e.message !== "auth") console.error(e); }
  }

  // ------------------------------------------------------------------ settings
  async function loadSettings() {
    SET = await api("/api/settings");
    (window.WW.setServer || ((el, v) => { el.defaultValue = v; el.value = v; }))($("set-allow"), SET.allow.join("\n"));
    (window.WW.setServer || ((el, v) => { el.defaultValue = v; el.value = v; }))($("set-block"), SET.block.join("\n"));
    $("ff-cats").innerHTML = SET.categories.map((c) => `<option value="${esc(c)}">`).join("");
    $("minscores").innerHTML = SET.categories.concat(["ips"]).map((c) =>
      `<div class="inline"><label for="ms-${esc(c)}" style="width:130px;flex:none">${esc(window.WW.catLabel(c))}</label>
        <input type="number" id="ms-${esc(c)}" data-ms="${esc(c)}" min="1" max="50" value="${SET.min_score[c] ?? 1}" style="width:80px">
        <button class="btn ghost small" data-save-ms="${esc(c)}" type="button">Save</button></div>`).join("");
    fillFeedActions();
  }

  function fillFeedActions() {
    if (!SET) return;
    const by = Object.fromEntries(SET.feeds.map((f) => [f.name, f]));
    for (const td of document.querySelectorAll("[data-actions]")) {
      const f = by[td.dataset.actions];
      if (!f) { td.innerHTML = ""; continue; }
      const n = esc(f.name);
      td.innerHTML = `<button class="btn ghost tiny" data-feed-toggle="${n}" data-on="${f.enabled ? 1 : 0}" type="button">${f.enabled ? "Disable" : "Enable"}</button>
        <button class="btn ghost tiny" data-feed-edit="${n}" type="button">Edit${f.edited ? " •" : ""}</button>
        ${f.kind.startsWith("allow") ? "" : `<span class="small muted" title="Weight">w ${f.weight}</span>`}`;
    }
  }

  async function saveSetting(body, msgId) {
    try {
      const r = await api("/api/settings", body);
      SET = r.settings;
      if (msgId) say(msgId, "Saved. Applies on the next build.", "ok");
      await loadSettings();
      return true;
    } catch (e) { if (msgId) say(msgId, e.message, "crit"); else if ($("fe-edit").open) feOut(`<span class="crit"><b aria-hidden="true">✕</b> ${esc(e.message)}</span>`); else alert(e.message); return false; }
  }

  const lines = (id) => $(id).value.split("\n").map((s) => s.trim()).filter(Boolean);

  async function loadAudit() {
    try {
      const a = await api("/api/audit");
      $("audit").innerHTML = a.events.length ? `<table><thead><tr><th>Time (UTC)</th><th>Event</th><th>User</th><th>Address</th><th>Detail</th></tr></thead><tbody>${a.events.map((e) =>
        `<tr><td class="small">${esc(e.t.replace("T", " ").replace("Z", ""))}</td><td class="${e.ok ? "" : "crit"}">${e.ok ? "" : "<b aria-hidden=\"true\">✕</b> "}${esc(e.event)}</td><td>${esc(e.user)}</td><td><code>${esc(e.ip)}</code></td><td class="small muted">${esc(e.detail)}</td></tr>`).join("")}</tbody></table>`
        : `<p class="muted small">Nothing yet.</p>`;
    } catch {}
  }

  async function loadSessions() {
    try {
      const s = await api("/api/sessions");
      $("sessions").innerHTML = `<ul class="plain">${s.sessions.map((x) => `<li><span>${x.current ? "<b>This browser</b>" : "Other browser"} <span class="muted small">· signed in ${esc(ago(new Date(x.created * 1000).toISOString()))}, expires ${esc(zone(new Date(x.expires * 1000).toISOString()))}</span></span>
        ${x.current ? "" : `<button class="btn ghost small danger" data-revoke="${esc(x.id)}" type="button">Sign out</button>`}</li>`).join("")}</ul>`;
    } catch {}
  }

  async function loadChangelog() {
    try { const c = await api("/api/changelog"); $("changelog").textContent = c.text || "No changelog available."; } catch {}
  }

  async function loadBuildState() {
    try {
      const c = await api("/api/control");
      $("build-state").textContent = c.running ? "A build is running …" : c.queued ? "A rebuild is queued." : "Lists are rebuilt on a schedule. Changes made here apply to the next build.";
      return c;
    } catch {}
  }

  // ------------------------------------------------------------------ events
  document.addEventListener("click", async (e) => {
    const t = e.target.closest("button");
    if (!t) return;
    if (t.id === "save-allow") await saveSetting({ op: "set_allow", items: lines("set-allow"), rebuild: true }, "allow-msg");
    else if (t.id === "save-block") await saveSetting({ op: "set_block", items: lines("set-block"), rebuild: true }, "block-msg");
    else if (t.dataset.saveMs) await saveSetting({ op: "set_min_score", category: t.dataset.saveMs, value: +document.querySelector(`[data-ms="${t.dataset.saveMs}"]`).value, rebuild: true });
    else if (t.dataset.feedToggle) await saveSetting({ op: "edit_feed", name: t.dataset.feedToggle, enabled: t.dataset.on !== "1", rebuild: true });
    else if (t.dataset.feedEdit) openFeedEdit(t.dataset.feedEdit);
    else if (t.dataset.revoke) { try { await api("/api/sessions/revoke", { id: t.dataset.revoke }); } catch (er) { alert(er.message); } loadSessions(); loadAudit(); }
    else if (t.id === "rebuild") { try { await api("/api/rebuild", {}); say("build-state", "Rebuild requested …", "ok"); setTimeout(pollBuild, 1500); } catch (er) { say("build-state", er.message, "crit"); } }
    else if (t.id === "ph-refresh") loadPihole(true);
    else if (t.id === "feed-add-toggle") { const f = $("feed-form"); f.hidden = !f.hidden; if (!f.hidden) $("ff-name").focus(); }
    else if (t.id === "ff-test") testFeed();
    else if (t.dataset.allow) lookupAction("add_allow", t.dataset.allow, "Added to the allowlist. Rebuilding …");
    else if (t.dataset.block) lookupAction("add_block", t.dataset.block, "Added to the blocklist. Rebuilding …");
  });

  async function lookupAction(op, value, okText) {
    try {
      await api("/api/settings", { op, items: [value], rebuild: true });
      say("lk-msg", okText, "ok");
      setTimeout(pollBuild, 1500);
    } catch (e) { say("lk-msg", e.message, "crit"); }
  }

  let polls = 0;
  async function pollBuild() {
    const c = await loadBuildState();
    if (c && (c.running || c.queued) && polls++ < 120) setTimeout(pollBuild, 2000);
    else { polls = 0; if (c) document.dispatchEvent(new CustomEvent("ww:reload")); }
  }

  // ---- 0.19.0: edit dialog for every feed (built-in ones are stored as overrides, "Back to shipped values" undoes them)
  const feOut = (h) => { $("fe-result").innerHTML = h; };
  function feKindUi() { $("fe-cat-wrap").hidden = $("fe-kind").value !== "domain"; }
  $("fe-kind").addEventListener("change", feKindUi);
  let FE = null;
  function openFeedEdit(name) {
    const f = SET && SET.feeds.find((x) => x.name === name); if (!f) return;
    FE = f;
    $("fe-title").textContent = `Edit feed ${f.name}`;
    $("fe-note").textContent = f.source === "custom" ? "A feed you added." : "A built-in feed. Your changes are kept as overrides and survive updates.";
    $("fe-name").value = f.name; $("fe-url").value = f.url; $("fe-kind").value = f.kind; $("fe-cat").value = f.category === "ips" || f.category === "allow" ? "" : f.category;
    $("fe-weight").value = f.weight; $("fe-on").checked = f.enabled; feKindUi(); feOut("");
    $("fe-reset").hidden = !(f.source === "yaml" && f.edited);
    $("fe-del").hidden = f.source !== "custom";
    $("fe-edit").showModal();
  }
  const feBody = () => ({ name: FE.name, url: $("fe-url").value.trim(), kind: $("fe-kind").value, category: $("fe-cat").value.trim(), weight: +$("fe-weight").value || 1, enabled: $("fe-on").checked });
  async function runTest(b, out) {
    out(`<span class="muted">Downloading …</span>`);
    try {
      const r = await api("/api/feedtest", { url: b.url, kind: b.kind });
      if (!r.ok) { out(`<span class="crit"><b aria-hidden="true">✕</b> ${esc(r.error)}</span>`); return false; }
      out(`<span class="ok"><b aria-hidden="true">✓</b> ${fmt(r.entries)} valid entries (${(r.bytes / 1024).toFixed(0)} KB, ${r.seconds} s)</span>
        ${r.already_blocked_pct != null ? `<div class="small">${r.already_blocked_pct} % are already blocked by your other feeds, about <b>${fmt(r.new_estimate)}</b> would be new.</div>` : ""}
        <div class="small muted">Sample: ${r.sample.map((x) => `<span class="tag">${esc(x)}</span>`).join("")}</div>`);
      return true;
    } catch (e) { out(`<span class="crit"><b aria-hidden="true">✕</b> ${esc(e.message)}</span>`); return false; }
  }
  $("fe-test").addEventListener("click", () => runTest(feBody(), feOut));
  $("fe-cancel").addEventListener("click", () => $("fe-edit").close());
  $("fe-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const b = feBody();
    if (b.url !== FE.url || b.kind !== FE.kind) { if (!(await runTest(b, feOut))) return; }      // a changed source must download and parse first
    const ok = await saveSetting({ op: "edit_feed", ...b, rebuild: true }, null);
    if (ok) { $("fe-edit").close(); setTimeout(pollBuild, 1500); }
  });
  $("fe-reset").addEventListener("click", async () => {
    if (!(await window.WW.ask("Back to shipped values?", `${FE.name}: URL, type, category, weight and enabled return to the values shipped with wardwire.`, "Reset"))) return;
    if (await saveSetting({ op: "reset_feed", name: FE.name, rebuild: true }, null)) { $("fe-edit").close(); setTimeout(pollBuild, 1500); }
  });
  $("fe-del").addEventListener("click", async () => {
    if (!(await window.WW.ask("Remove this feed?", `${FE.name}\n${FE.url}`, "Remove"))) return;
    if (await saveSetting({ op: "delete_feed", name: FE.name, rebuild: true }, null)) { $("fe-edit").close(); setTimeout(pollBuild, 1500); }
  });

  $("ff-kind").addEventListener("change", () => { $("ff-cat-wrap").hidden = $("ff-kind").value !== "domain"; });
  function feedBody() {
    return { name: $("ff-name").value.trim(), url: $("ff-url").value.trim(), kind: $("ff-kind").value, category: $("ff-cat").value.trim(), weight: +$("ff-weight").value || 1 };
  }
  async function testFeed() {
    const b = feedBody(), out = $("ff-result");
    out.innerHTML = `<span class="muted">Downloading …</span>`;
    try {
      const r = await api("/api/feedtest", { url: b.url, kind: b.kind });
      if (!r.ok) { out.innerHTML = `<span class="crit"><b aria-hidden="true">✕</b> ${esc(r.error)}</span>`; return; }
      out.innerHTML = `<span class="ok"><b aria-hidden="true">✓</b> ${fmt(r.entries)} valid entries (${(r.bytes / 1024).toFixed(0)} KB, ${r.seconds} s)</span>
        ${r.already_blocked_pct != null ? `<div class="small">${r.already_blocked_pct} % are already blocked by your other feeds, about <b>${fmt(r.new_estimate)}</b> would be new.</div>` : ""}
        <div class="small muted">Sample: ${r.sample.map((s) => `<span class="tag">${esc(s)}</span>`).join("")}</div>`;
    } catch (e) { out.innerHTML = `<span class="crit"><b aria-hidden="true">✕</b> ${esc(e.message)}</span>`; }
  }
  $("feed-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const out = $("ff-result");
    if (!(await runTest(feedBody(), (h) => { out.innerHTML = h; }))) return;      // a new feed must download and parse first
    try {
      await api("/api/settings", { op: "add_feed", ...feedBody(), rebuild: true });
      out.innerHTML = `<span class="ok"><b aria-hidden="true">✓</b> Feed saved, a rebuild was started.</span>`;
      $("feed-form").reset();
      await loadSettings();
      setTimeout(pollBuild, 1500);
    } catch (er) { out.innerHTML = `<span class="crit"><b aria-hidden="true">✕</b> ${esc(er.message)}</span>`; }
  });

  $("import-file").addEventListener("change", async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    try {
      const data = JSON.parse(await f.text());
      if (!confirm("Replace all dashboard settings with this file?")) return;
      await api("/api/settings/import", { data });
      say("backup-msg", "Imported. Applies on the next build.", "ok");
      await loadSettings();
    } catch (er) { say("backup-msg", er.message, "crit"); }
    e.target.value = "";
  });

  document.addEventListener("ww:connections", async () => { CFG = await api("/api/config"); listNote(); loadPihole(true); });
  document.addEventListener("ww:data", () => { fillFeedActions(); if (CFG) listNote(); });
  document.addEventListener("ww:reload", () => { /* app.js polls data.json every minute; trigger an immediate refresh */ window.dispatchEvent(new Event("ww:refresh")); });
  document.addEventListener("ww:tab", (e) => {
    clearInterval(phTimer);
    if (e.detail === "pihole") { loadPihole(false); phTimer = setInterval(() => loadPihole(false), 30000); }
    if (e.detail === "settings") { loadSettings(); loadAudit(); loadSessions(); loadChangelog(); loadBuildState(); }
    if (e.detail === "feeds") loadSettings();
  });

  function listNote() {
    $("list-token-note").textContent = CFG.lists_token
      ? "A list token is configured: append ?token=YOUR_TOKEN to every list URL in Pi-hole and UniFi."
      : "";
  }

  (async () => {
    try {
      CFG = await api("/api/config");
      listNote();
      await loadPihole(false);
      await loadSettings();
      setInterval(() => { if (!document.hidden && location.hash !== "#pihole") loadPihole(false); }, 120000);
    } catch (e) { if (e.message !== "auth") console.error(e); }
  })();
})();
