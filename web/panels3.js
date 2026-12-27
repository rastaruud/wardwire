"use strict";
// Step 8: roles, users, groups, preview, quarantine, history, export, destinations, replica sync.
(() => {
  const { $, esc, fmt, ago } = window.WW;
  async function api(path, body) {
    const opt = { credentials: "same-origin" };
    if (body !== undefined) Object.assign(opt, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const r = await fetch(path, opt);
    if (r.status === 401) { location.href = "/login"; throw new Error("auth"); }
    let j = {};
    try { j = await r.json(); } catch {}
    if (!r.ok && r.status !== 409) throw new Error(j.error || `HTTP ${r.status}`);
    return j;
  }
  let D = null, ROLE = "admin", SYNC = {};
  const isAdmin = () => ROLE === "admin";

  // ------------------------------------------------------------ role / replica
  function applyMode() {
    document.body.classList.toggle("ro", !isAdmin());
    document.body.classList.toggle("replica", !!SYNC.replica);
  }
  async function loadMode() {
    try { const c = await api("/api/config"); ROLE = c.role || "admin"; } catch {}
    try { SYNC = await api("/api/sync/status"); } catch { SYNC = {}; }
    applyMode();
    renderSync();
    if (isAdmin()) { loadUsers().catch(() => {}); loadAlerts(); }
  }

  // ------------------------------------------------------------ history
  async function renderHistory() {
    let h;
    try { h = await api("/api/history"); } catch { return; }
    const days = h.days || [];
    const max = Math.max(1, ...days.map((d) => Math.max(d.added, d.removed)));
    $("hist-sub").textContent = h.builds ? `${h.builds} builds in the last 7 days` : "No builds recorded yet. History starts with the next build.";
    const bars = days.map((d) => `<div class="bar" data-tip="${esc(`${d.day}: +${fmt(d.added)} / −${fmt(d.removed)}`)}">
      <div class="name">${esc(d.day.slice(5))}</div>
      <div class="track dual"><div class="fill" style="width:${(100 * d.added / max).toFixed(1)}%"></div><div class="fill rem" style="width:${(100 * d.removed / max).toFixed(1)}%"></div></div>
      <div class="n"><span class="up">+${fmt(d.added)}</span> <span class="down">−${fmt(d.removed)}</span></div></div>`).join("");
    const files = [...new Set((h.newest || []).map((x) => x.file))];
    const sel = $("hist-file") ? $("hist-file").value : "";
    const list = (h.newest || []).filter((x) => !sel || x.file === sel).slice(0, 40);
    $("hist").innerHTML = (bars || `<p class="muted small">Nothing yet.</p>`) +
      (files.length ? `<div class="row between" style="margin-top:12px"><b>Newly blocked</b><select id="hist-file" aria-label="List"><option value="">all lists</option>${files.map((f) => `<option ${f === sel ? "selected" : ""}>${esc(f)}</option>`).join("")}</select></div>
        <div class="scroll histlist">${list.map((x) => `<div class="small"><code>${esc(x.entry)}</code> <span class="muted">${esc(x.file)} · ${esc(ago(x.t))}</span></div>`).join("") || `<span class="muted small">No new entries for this list.</span>`}</div>` : "");
    const s = $("hist-file"); if (s) s.addEventListener("change", renderHistory);
  }

  // ------------------------------------------------------------ destinations
  async function renderDest() {
    let d;
    try { d = await api("/api/pihole/destinations"); } catch { return; }
    const cs = d.countries || [];
    if (!d.geo || !cs.length) {
      $("destmap").innerHTML = ""; $("destbars").innerHTML = "";
      $("dest-sub").textContent = d.geo ? "No data yet: Pi-hole is not connected or has not seen permitted queries." : "Needs Pi-hole connected and the geo database (downloaded by the builder).";
      return;
    }
    $("dest-sub").textContent = `${fmt(d.resolved)} of ${fmt(d.domains)} popular allowed domains resolved. Weighted by query count.`;
    await window.WW.drawWorld($("destmap"), cs, "DNS requests", "dns");
    const names = (window.WW.names() || { names: {} }).names;
    window.WW.bars($("destbars"), cs.slice(0, 8).map((c) => ({ name: names[c.cc] || c.cc, cc: c.cc, n: c.count, tip: `${names[c.cc] || c.cc}: ${fmt(c.count)} requests (${(c.domains || []).join(", ")})` })));
  }

  // ------------------------------------------------------------ quarantine
  function renderQuarantine() {
    const q = (D && D.feeds || []).filter((f) => f.state === "quarantined");
    const el = $("quar-banner");
    el.hidden = !q.length;
    if (!q.length) return;
    el.innerHTML = `<h2><span class="warn"><b aria-hidden="true">!</b></span> ${q.length} ${q.length === 1 ? "feed is" : "feeds are"} held back</h2>
      <p class="muted small">These feeds changed suspiciously (very large growth or many popular domains). The last good version stays in use until you decide.</p>` +
      q.map((f) => `<div class="row between wrap qrow"><div><b>${esc(f.name)}</b><div class="small muted">${esc(f.detail || "")}</div></div>
        ${isAdmin() ? `<button class="btn" data-qapprove="${esc(f.name)}" type="button">Approve and rebuild</button>` : ""}</div>`).join("");
  }
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-qapprove]");
    if (!b) return;
    b.disabled = true;
    try { await api("/api/quarantine/approve", { name: b.dataset.qapprove }); b.textContent = "Approved, rebuilding …"; document.dispatchEvent(new Event("ww:refresh")); }
    catch (er) { b.disabled = false; alert(er.message); }
  });

  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-shrink]");
    if (!b) return;
    if (!(await window.WW.ask("Accept the smaller list?", `${b.dataset.shrink} becomes much smaller than the version now in use. The next build publishes it. Only do this if the shrink is intended (for example after you moved or disabled a feed).`, "Accept"))) return;
    b.disabled = true;
    try { await api("/api/shrink/accept", { file: b.dataset.shrink }); b.textContent = "Accepted, rebuilding …"; document.dispatchEvent(new Event("ww:refresh")); }
    catch (er) { b.disabled = false; alert(er.message); }
  });

  // ------------------------------------------------------------ export
  function setupExport() {
    const cats = [...new Set((D.feeds || []).filter((f) => f.kind === "domain" && f.category).map((f) => f.category))].sort();
    const sel = $("ex-cat"), keep = sel.value;
    sel.innerHTML = `<option value="">All</option>` + cats.map((c) => `<option>${esc(c)}</option>`).join("");
    sel.value = keep;
    updExport();
  }
  function updExport() {
    const k = $("ex-kind").value;
    $("ex-cat").disabled = k === "ips";
    const p = new URLSearchParams({ kind: k, format: $("ex-fmt").value });
    if (k === "domains" && $("ex-cat").value) p.set("category", $("ex-cat").value);
    $("ex-go").href = "/api/export?" + p;
    $("ex-go").setAttribute("download", `wardwire-${k}.${$("ex-fmt").value}`);
  }
  for (const id of ["ex-kind", "ex-cat", "ex-fmt"]) $(id).addEventListener("change", updExport);
  function download(name, mime, text) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: mime }));
    a.download = name; document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-lkexp]");
    if (!b || !window.__lk) return;
    const r = window.__lk, base = "wardwire-lookup-" + String(r.query).replace(/[^A-Za-z0-9._-]/g, "_");
    if (b.dataset.lkexp === "json") return download(base + ".json", "application/json", JSON.stringify(r, null, 2));
    const q = (v) => `"${String(v ?? "").replace(/"/g, '""').replace(/^([=+\-@])/, "'$1")}"`;
    const rows = [["query", "verdict", "entry", "category", "score", "listed_by", "status", "first_seen", "last_seen"]];
    const m = r.matches || [];
    if (!m.length) rows.push([r.query, r.verdict]);
    for (const x of m) rows.push([r.query, r.verdict, x.value || x.network, x.category || "", x.score, (x.feeds || []).join(" "), x.status, x.first_seen || "", x.last_seen || ""]);
    download(base + ".csv", "text/csv", rows.map((r2) => r2.map(q).join(",")).join("\r\n") + "\r\n");
  });

  // ------------------------------------------------------------ preview
  let prevTimer = null;
  function renderPreview(p) {
    const out = $("prev-out");
    if (p.running) { out.innerHTML = `<p class="muted">Calculating …</p>`; return; }
    if (p.error) { out.innerHTML = `<p class="crit"><b>✕</b> ${esc(p.error)}</p>`; return; }
    const r = p.result;
    if (!r) { out.innerHTML = ""; return; }
    const files = r.files || [];
    const rows = files.map((f) => `<tr><td><b>${esc(f.file)}</b></td><td class="num">${fmt(f.entries)}</td><td class="num up">+${fmt(f.added)}</td><td class="num down">−${fmt(f.removed)}</td>
      <td class="small">${(f.added_sample || []).slice(0, 5).map((x) => `<code>${esc(x)}</code>`).join(" ")}${(f.removed_sample || []).slice(0, 3).map((x) => ` <s><code>${esc(x)}</code></s>`).join("")}</td></tr>`).join("");
    const quar = Object.keys(r.quarantined || {});
    out.innerHTML = `<p class="small muted">Preview from ${esc(ago(p.started))}. Nothing was published.</p>
      <div class="scroll"><table><thead><tr><th>List</th><th class="num">Entries</th><th class="num">Added</th><th class="num">Removed</th><th>Examples</th></tr></thead><tbody>${rows}</tbody></table></div>` +
      (quar.length ? `<p class="warn"><b aria-hidden="true">!</b> Would be held back: ${quar.map(esc).join(", ")}</p>` : "") +
      ((r.problems || []).length ? `<p class="warn"><b aria-hidden="true">!</b> ${r.problems.length} feed problem(s): ${r.problems.slice(0, 5).map((x) => esc(x.name || x)).join(", ")}</p>` : "");
  }
  async function pollPreview() {
    clearTimeout(prevTimer);
    const p = await api("/api/preview");
    renderPreview(p);
    $("prev-go").disabled = !!p.running;
    if (p.running) prevTimer = setTimeout(() => pollPreview().catch(() => {}), 1500);
  }
  $("prev-go").addEventListener("click", async () => {
    $("prev-go").disabled = true;
    try { await api("/api/preview", {}); await pollPreview(); } catch (er) { $("prev-out").innerHTML = `<p class="crit">${esc(er.message)}</p>`; $("prev-go").disabled = false; }
  });

  // ------------------------------------------------------------ users
  async function loadUsers() {
    const r = await api("/api/users");
    $("users-list").innerHTML = `<table><thead><tr><th>User</th><th>Role</th><th>2FA</th><th></th></tr></thead><tbody>${r.users.map((u) => {
      const me = u.id === r.me;
      return `<tr><td><b>${esc(u.username)}</b>${me ? ` <span class="muted small">(you)</span>` : ""}</td>
        <td>${me ? esc(u.role) : `<select data-urole="${u.id}" aria-label="Role of ${esc(u.username)}"><option ${u.role === "admin" ? "selected" : ""}>admin</option><option ${u.role === "viewer" ? "selected" : ""}>viewer</option></select>`}</td>
        <td class="small">${u.totp ? "app" : "–"}${u.passkeys ? ` · ${u.passkeys} passkey${u.passkeys > 1 ? "s" : ""}` : ""}</td>
        <td class="actions">${me ? "" : `<button class="btn ghost tiny" data-ureset="${u.id}" type="button">Reset password</button> <button class="btn ghost tiny danger" data-udel="${u.id}" data-un="${esc(u.username)}" type="button">Delete</button>`}</td></tr>`;
    }).join("")}</tbody></table>`;
  }
  async function userOp(body, msg) {
    try { await api("/api/users", body); $("user-msg").textContent = msg || "Saved."; await loadUsers(); }
    catch (er) { $("user-msg").textContent = er.message; await loadUsers().catch(() => {}); }
  }
  $("user-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await userOp({ op: "create", username: $("nu-name").value.trim(), password: $("nu-pass").value, role: $("nu-role").value }, "User created.");
    if (!/^[A-Z]|cannot|must|exists|invalid/i.test($("user-msg").textContent)) { $("nu-name").value = ""; $("nu-pass").value = ""; }
  });
  $("users-list").addEventListener("change", (e) => { const s = e.target.closest("[data-urole]"); if (s) userOp({ op: "role", id: +s.dataset.urole, role: s.value }, "Role changed."); });
  $("users-list").addEventListener("click", (e) => {
    const r = e.target.closest("[data-ureset]"), d = e.target.closest("[data-udel]");
    if (r) {
      const pw = prompt("New password (at least 12 characters). The user is signed out and must set up 2FA again.");
      if (pw) userOp({ op: "reset", id: +r.dataset.ureset, password: pw, reset_mfa: true }, "Password reset.");
    }
    if (d && confirm(`Delete user ${d.dataset.un}?`)) userOp({ op: "delete", id: +d.dataset.udel }, "User deleted.");
  });

  // ------------------------------------------------------------ groups
  async function loadGroups() {
    $("grp").innerHTML = `<p class="muted small">Loading …</p>`;
    let g;
    try { g = await api("/api/pihole/groups"); } catch (er) { $("grp").innerHTML = `<p class="crit">${esc(er.message)}</p>`; return; }
    const nodes = Object.entries(g);
    const ok = nodes.filter(([, v]) => v.online);
    if (!ok.length) { $("grp").innerHTML = `<p class="muted small">No Pi-hole node reachable.</p>`; return; }
    const [, ref] = ok[0];
    const names = ref.groups.map((x) => x.name);
    const targets = `<option value="all">both nodes</option>` + ok.map(([n]) => `<option value="${esc(n)}">${esc(n)}</option>`).join("");
    const cell = (kind, key, cur) => `<td><div class="chk">${names.map((n) => `<label><input type="checkbox" data-gk="${kind}" data-gkey="${esc(key)}" value="${esc(n)}" ${cur.includes(n) ? "checked" : ""}> ${esc(n)}</label>`).join("")}</div></td>
      <td><button class="btn ghost tiny" data-gsave="${kind}" data-gkey="${esc(key)}" type="button">Save</button></td>`;
    const idName = Object.fromEntries(ref.groups.map((x) => [x.id, x.name]));
    $("grp").innerHTML = `<div class="inline"><label class="field">Apply to<select id="grp-node">${targets}</select></label>${nodes.filter(([, v]) => !v.online).map(([n, v]) => `<span class="warn small"><b>!</b> ${esc(n)} offline</span>`).join("")}<span id="grp-msg" class="small muted"></span></div>
      <h3>Clients</h3><table><thead><tr><th>Client</th><th>Groups</th><th></th></tr></thead><tbody>${ref.clients.map((c) => `<tr><td><code>${esc(c.client)}</code>${c.name ? `<div class="small muted">${esc(c.name)}</div>` : ""}</td>${cell("client", c.client, c.groups.map((i) => idName[i]).filter(Boolean))}</tr>`).join("") || `<tr><td colspan="3" class="muted">No clients defined.</td></tr>`}</tbody></table>
      <h3>Adlists</h3><table><thead><tr><th>Adlist</th><th>Groups</th><th></th></tr></thead><tbody>${ref.lists.filter((l) => l.type === "block").map((l) => `<tr><td class="small" style="word-break:break-all">${esc(l.comment || l.address)}<div class="muted">${esc(l.address)}</div></td>${cell("list", l.address, l.groups.map((i) => idName[i]).filter(Boolean))}</tr>`).join("")}</tbody></table>`;
  }
  $("grp-refresh").addEventListener("click", loadGroups);
  $("grp").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-gsave]");
    if (!b) return;
    const kind = b.dataset.gsave, key = b.dataset.gkey;
    const groups = [...$("grp").querySelectorAll("input[data-gk]")].filter((i) => i.dataset.gk === kind && i.dataset.gkey === key && i.checked).map((i) => i.value);
    if (!groups.length && !confirm("No group selected: the entry then applies nowhere. Continue?")) return;
    b.disabled = true;
    try {
      const r = await api("/api/pihole/groups", { kind, node: $("grp-node").value, key, groups });
      const bad = Object.entries(r.result || {}).filter(([, v]) => v !== "ok");
      $("grp-msg").textContent = bad.length ? bad.map(([n, v]) => `${n}: ${v}`).join("; ") : "Saved.";
    } catch (er) { $("grp-msg").textContent = er.message; }
    b.disabled = false;
  });

  // ------------------------------------------------------------ replica sync
  function renderSync() {
    const b = $("replica-banner");
    b.hidden = !SYNC.replica;
    if (SYNC.replica) b.innerHTML = `<h2>This is a replica</h2><p class="muted small">Settings, feeds and lists are copied from <code>${esc(SYNC.primary || "?")}</code> before every build. Change them there. Connections stay local.</p>`;
    $("sync-now").hidden = !SYNC.replica;
    const bits = [];
    if (SYNC.serving) bits.push(`<span class="ok"><b aria-hidden="true">✓</b> Serving settings to replicas</span>`);
    if (SYNC.replica) bits.push(SYNC.error ? `<span class="warn"><b aria-hidden="true">!</b> Last sync failed: ${esc(SYNC.error)}</span>` : SYNC.checked ? `<span class="ok"><b aria-hidden="true">✓</b> Synced ${esc(ago(SYNC.checked))}${SYNC.changed ? " (changes applied)" : ""}</span>` : `<span class="muted">Not synced yet</span>`);
    if (!bits.length) bits.push(`<span class="muted">Not configured.</span>`);
    $("sync-out").innerHTML = bits.join("<br>");
  }
  $("sync-now").addEventListener("click", async () => {
    $("sync-now").disabled = true;
    try { await api("/api/sync/pull", {}); SYNC = await api("/api/sync/status"); renderSync(); document.dispatchEvent(new Event("ww:refresh")); } catch (er) { $("sync-out").textContent = er.message; }
    $("sync-now").disabled = false;
  });

  // ------------------------------------------------------------ alerts
  let AL = null;
  const NUMS = [["checks_needed", "Checks in a row before alerting", "Each check is 5 minutes apart. 3 means a problem must last about 15 minutes."],
    ["cooldown_min", "Minutes between mails", "At most one problem mail in this time. 0 = no limit."],
    ["drift_tolerance", "Gravity difference tolerated", "Domains by which the two Pi-holes may differ before it counts as out of sync."],
    ["security_hits", "Security hits per client (24 h)", "Queries to security-listed domains from one client before it counts."]];
  async function loadAlerts() {
    try { AL = await api("/api/alerts"); } catch { return; }
    const s = AL.settings;
    $("al-unmute").hidden = !AL.muted;
    $("al-sub").textContent = AL.muted ? `Muted until ${new Date(s.mute_until * 1000).toLocaleString()} (local time). Nothing is sent meanwhile.` : "Choose which problems are reported and how often. Pi-hole checks run every 5 minutes.";
    const cb = (k, label) => `<label class="alrow"><input type="checkbox" data-al="${k}" ${s[k] ? "checked" : ""}> ${esc(label)}</label>`;
    const restore = window.WW.drafts ? window.WW.drafts($("al-form")) : () => {};
    $("al-form").innerHTML = `<h3>Report these problems</h3><div class="alcols">${Object.entries(AL.categories).map(([k, l]) => cb(k, l)).join("")}</div>
      <h3>How</h3><div class="alcols">${Object.entries(AL.channels).map(([k, l]) => cb(k, l)).join("")}</div>
      ${AL.mail_configured ? "" : `<p class="warn small"><b aria-hidden="true">!</b> No mail server set up (Connections, Mail alerts), so no mails are sent.</p>`}
      <h3>Limits</h3><div class="connrow">${NUMS.map(([k, l, h]) => `<label class="field">${esc(l)}<input type="number" min="0" data-al="${k}" value="${s[k]}"><span class="src">${esc(h)}</span></label>`).join("")}</div>
      <p class="small muted">${AL.active.length ? `Open problems being reported: ${AL.active.map(esc).join("; ")}` : "No open Pi-hole problems."}${AL.last_mail ? ` Last problem mail: ${esc(ago(new Date(AL.last_mail * 1000).toISOString()))}.` : ""}</p>
      <div class="inline"><button class="btn" id="al-save" type="button">Save alerts</button><span class="small muted" id="al-msg" aria-live="polite"></span></div>`;
    restore();
  }
  $("alerts-card").addEventListener("click", async (e) => {
    const m = e.target.closest("[data-mute]"), sv = e.target.closest("#al-save");
    if (!m && !sv) return;
    let values;
    if (m) values = { mute_hours: +m.dataset.mute };
    else {
      values = {};
      for (const i of $("al-form").querySelectorAll("[data-al]")) values[i.dataset.al] = i.type === "checkbox" ? i.checked : i.value;
    }
    try { await api("/api/alerts", { values }); await loadAlerts(); $("al-msg").textContent = m ? "" : "Saved."; }
    catch (er) { const msg = $("al-msg"); if (msg) msg.textContent = er.message; else alert(er.message); }
  });

  // ------------------------------------------------------------ logs
  let lgLast = 0, lgTimer = null, lgItems = [];
  const lgText = (e) => `${e.t} ${e.l.padEnd(7)} ${e.n}: ${e.m}`;
  function lgRender() {
    const box = $("lg-out"), atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
    box.innerHTML = lgItems.map((e) => `<div class="lg lg-${esc(e.l)}"><span class="lt">${esc(e.t.slice(5, 19).replace("T", " "))}</span> <b>${esc(e.l.slice(0, 4))}</b> <span class="ln">${esc(e.n.replace("wardwire.", ""))}</span> ${esc(e.m)}</div>`).join("") || `<span class="muted small">No lines match.</span>`;
    if (atEnd) box.scrollTop = box.scrollHeight;
    $("lg-info").textContent = `${lgItems.length} lines shown`;
    $("lg-dl").href = "data:text/plain;charset=utf-8," + encodeURIComponent(lgItems.map(lgText).join("\n") + "\n");
  }
  async function lgLoad(reset) {
    if (reset) { lgLast = 0; lgItems = []; }
    const p = new URLSearchParams({ since: String(lgLast), level: $("lg-level").value, area: $("lg-area").value, q: $("lg-q").value });
    let r;
    try { r = await api("/api/logs?" + p); } catch { return; }
    lgLast = r.last_id;
    lgItems = lgItems.concat(r.entries).slice(-1500);
    const sel = $("lg-area"), cur = sel.value;
    if (sel.options.length - 1 !== r.areas.length) { sel.innerHTML = `<option value="">All</option>` + r.areas.map((a) => `<option ${a === cur ? "selected" : ""}>${esc(a)}</option>`).join(""); }
    if (reset || r.entries.length) lgRender();
  }
  function lgSchedule() {
    clearTimeout(lgTimer);
    if (location.hash !== "#logs") return;
    lgTimer = setTimeout(async () => { if ($("lg-live").checked) await lgLoad(false); lgSchedule(); }, 3000);
  }
  for (const id of ["lg-level", "lg-area"]) $(id).addEventListener("change", () => lgLoad(true));
  let lgQt; $("lg-q").addEventListener("input", () => { clearTimeout(lgQt); lgQt = setTimeout(() => lgLoad(true), 300); });
  document.addEventListener("ww:tab", (e) => { if (e.detail === "logs") { lgLoad(true).then(() => { $("lg-out").scrollTop = $("lg-out").scrollHeight; }); lgSchedule(); } });

  // ------------------------------------------------------------ settings: sub-tabs and collapsible cards
  const subKey = "ww-sub";
  function showSub(name) {
    if (!document.querySelector(`[data-subpanel="${name}"]`)) name = "general";
    for (const p of document.querySelectorAll("[data-subpanel]")) p.hidden = p.dataset.subpanel !== name;
    for (const b of document.querySelectorAll("#subtabs button")) { if (b.dataset.sub === name) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current"); }
    try { localStorage.setItem(subKey, name); } catch {}
  }
  $("subtabs").addEventListener("click", (e) => { const b = e.target.closest("[data-sub]"); if (b) showSub(b.dataset.sub); });
  let sub = "general"; try { sub = localStorage.getItem(subKey) || "general"; } catch {}
  showSub(sub);

  const ACC = new Set(["Sessions", "Audit log", "Changelog", "Backup", "Second instance (replica)", "Minimum score per category", "Dashboard layout"]);   // only secondary cards fold
  const accKey = "ww-acc";
  const openSet = () => { try { return new Set(JSON.parse(localStorage.getItem(accKey) || "null") || []); } catch { return new Set([]); } };
  function setupAccordions() {
    const open = openSet();
    for (const card of document.querySelectorAll('[data-panel="settings"] .subpanel .card')) {
      if (card.dataset.acc || !ACC.has((card.querySelector("h2") || {}).textContent && card.querySelector("h2").textContent.trim())) continue;
      const head = card.firstElementChild, h = card.querySelector("h2");
      if (!head || !h) continue;
      const title = h.textContent.trim();
      card.dataset.acc = title; card.classList.add("acc");
      card.classList.toggle("closed", !open.has(title));
      const chev = document.createElement("span"); chev.className = "chev"; chev.setAttribute("aria-hidden", "true"); chev.textContent = "›";
      head.classList.add("acchead"); head.setAttribute("role", "button"); head.tabIndex = 0;
      head.setAttribute("aria-expanded", String(!card.classList.contains("closed")));
      h.appendChild(chev);
      const toggle = (ev) => {
        if (ev.target.closest("button:not(.acchead), a, input, select")) return;
        const closed = card.classList.toggle("closed");
        head.setAttribute("aria-expanded", String(!closed));
        const s = openSet(); if (closed) s.delete(title); else s.add(title);
        try { localStorage.setItem(accKey, JSON.stringify([...s])); } catch {}
      };
      head.addEventListener("click", toggle);
      head.addEventListener("keydown", (ev) => { if ((ev.key === "Enter" || ev.key === " ") && ev.target === head) { ev.preventDefault(); toggle(ev); } });
    }
  }
  setupAccordions();

  // ------------------------------------------------------------ mobile: status banner, menu sheet, bell
  function renderBanner() {
    const b = $("banner"), ps = (D && D.problems) || [], n = ps.length;
    const feeds = (D && D.feeds) || [];
    b.className = "card banner " + (n ? "warn" : "good");
    b.innerHTML = n
      ? `<span class="bi" aria-hidden="true">!</span><div><b>${n} ${n === 1 ? "thing needs" : "things need"} you</b><div class="small"><a href="#feeds">${esc(String(ps[0].name || ps[0]).split(" (")[0].slice(0, 70))}${n > 1 ? ` and ${n - 1} more` : ""}</a></div></div>`
      : `<span class="bi" aria-hidden="true">✓</span><div><b>All good</b><div class="small">${fmt(feeds.length)} feeds are healthy. Nothing needs you right now.</div></div>`;
  }
  const sheet = $("menusheet"), back = $("menubackdrop");
  function menu(open) {
    sheet.hidden = back.hidden = !open;
    $("menubtn").setAttribute("aria-expanded", String(open));
  }
  $("menubtn").addEventListener("click", () => menu(sheet.hidden));
  back.addEventListener("click", () => menu(false));
  sheet.addEventListener("click", (e) => { if (e.target.closest("a")) menu(false); });
  $("m-customize").addEventListener("click", () => { menu(false); $("customize").click(); });
  $("m-theme").addEventListener("click", () => { menu(false); $("theme").click(); });
  $("m-logout").addEventListener("click", () => { menu(false); $("logout").click(); });
  $("bell").addEventListener("click", () => { try { localStorage.setItem("ww-sub", "connections"); } catch {} });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") menu(false); });
  function markMenu(tab) { const on = tab === "lists" || tab === "settings" || tab === "logs" || tab === "rules" || tab === "radar"; if (on) $("menubtn").setAttribute("aria-current", "page"); else $("menubtn").removeAttribute("aria-current"); }
  window.addEventListener("hashchange", () => markMenu(location.hash.slice(1)));
  markMenu(location.hash.slice(1));

  // ------------------------------------------------------------ wiring
  document.addEventListener("ww:data", (e) => {
    D = e.detail;
    renderBanner(); renderQuarantine(); setupExport();
    renderHistory(); renderDest();
  });
  document.addEventListener("ww:mapstyle", () => { if (D) renderDest(); });
  document.addEventListener("ww:tab", (e) => { markMenu(e.detail); if (e.detail === "settings") { pollPreview().catch(() => {}); if (isAdmin()) loadUsers().catch(() => {}); } });
  document.addEventListener("ww:connections", () => { api("/api/sync/status").then((s) => { SYNC = s; applyMode(); renderSync(); }).catch(() => {}); });
  loadMode();
})();
