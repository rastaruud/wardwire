"use strict";
// Customize, Pi-hole controls / heatmap / DNS test, feed hits and the Connections form.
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

  // ------------------------------------------------------------------ Customize
  const KEY = "ww-hidden";
  const hiddenSet = () => { try { return new Set(JSON.parse(localStorage.getItem(KEY) || "[]")); } catch { return new Set(); } };
  function applyWidgets() {
    const h = hiddenSet();
    for (const el of document.querySelectorAll("[data-widget]")) el.classList.toggle("wc-hidden", h.has(el.dataset.widget));
  }
  function buildPanel() {
    const h = hiddenSet(), groups = {};
    for (const el of document.querySelectorAll("[data-widget]")) {
      const tab = el.closest(".panel").dataset.panel;
      (groups[tab] = groups[tab] || []).push([el.dataset.widget, el.dataset.label]);
    }
    const titles = { overview: "Overview", pihole: "Pi-hole" };
    $("custpanel").innerHTML = `<div class="row between"><b>Show on the dashboard</b><button class="btn ghost small" id="cust-all" type="button">Show all</button></div>` +
      Object.entries(groups).map(([tab, ws]) => `<h3>${esc(titles[tab] || tab)}</h3>` +
        ws.map(([id, label]) => `<label><input type="checkbox" data-cw="${esc(id)}" ${h.has(id) ? "" : "checked"}> ${esc(label)}</label>`).join("")).join("") +
      `<p class="muted small" style="margin-top:10px">Saved in this browser only.</p>`;
  }
  function buildInline() {
    const h = hiddenSet(), groups = {};
    for (const el of document.querySelectorAll("[data-widget]")) {
      const tab = el.closest(".panel").dataset.panel;
      (groups[tab] = groups[tab] || []).push([el.dataset.widget, el.dataset.label]);
    }
    const titles = { overview: "Overview", pihole: "Pi-hole" };
    $("cust-inline").innerHTML = Object.entries(groups).map(([tab, ws]) => `<div><h3>${esc(titles[tab] || tab)}</h3>` +
      ws.map(([id, label]) => `<label class="alrow"><input type="checkbox" data-cw="${esc(id)}" ${h.has(id) ? "" : "checked"}> ${esc(label)}</label>`).join("") + `</div>`).join("") +
      ``;
  }
  document.addEventListener("click", (e) => { if (e.target.id === "cust-all2") { try { localStorage.removeItem(KEY); } catch {} applyWidgets(); buildInline(); } });
  document.addEventListener("ww:tab", (e) => { if (e.detail === "settings") buildInline(); });
  setTimeout(buildInline, 0);
  $("customize").addEventListener("click", () => {
    const p = $("custpanel");
    const open = p.hidden;
    if (open) buildPanel();
    p.hidden = !open;
    $("customize").setAttribute("aria-expanded", String(open));
  });
  document.addEventListener("click", (e) => {
    const p = $("custpanel");
    if (!p.hidden && !e.target.closest("#custpanel, #customize")) { p.hidden = true; $("customize").setAttribute("aria-expanded", "false"); }
    if (e.target.id === "cust-all") { try { localStorage.removeItem(KEY); } catch {} applyWidgets(); buildPanel(); }
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { $("custpanel").hidden = true; $("customize").setAttribute("aria-expanded", "false"); } });
  document.addEventListener("change", (e) => {
    const c = e.target.closest("[data-cw]");
    if (!c) return;
    const h = hiddenSet();
    if (c.checked) h.delete(c.dataset.cw); else h.add(c.dataset.cw);
    try { localStorage.setItem(KEY, JSON.stringify([...h])); } catch {}
    applyWidgets();
  });
  applyWidgets();
  document.addEventListener("ww:data", applyWidgets);

  // ------------------------------------------------------------------ Pi-hole controls
  let PH = null, GRAV = {};
  const tabHash = () => location.hash === "#pihole";

  function controls() {
    const el = $("ph-controls");
    if (!PH || !PH.enabled) { el.innerHTML = `<p class="muted small">Pi-hole connection is not configured.</p>`; return; }
    const isOn = (n) => n.blocking === "enabled" || n.blocking == null;
    const row = (name, label, online) => {
      const g = GRAV[name] || {};
      const sel = name === "all" ? PH.nodes.filter((n) => n.online) : PH.nodes.filter((n) => n.name === name);
      const canPause = sel.some(isOn), canEnable = sel.some((n) => !isOn(n));
      return `<div class="ctlrow"><b>${esc(label)}</b>
        ${canPause ? `<button class="btn ghost small" data-pause="${esc(name)}" data-min="5" ${online ? "" : "disabled"} type="button">Pause 5 min</button>
        <button class="btn ghost small" data-pause="${esc(name)}" data-min="30" ${online ? "" : "disabled"} type="button">Pause 30 min</button>
        <button class="btn ghost small danger" data-pause="${esc(name)}" data-min="0" ${online ? "" : "disabled"} type="button">Disable</button>` : ""}
        ${canEnable ? `<button class="btn small" data-resume="${esc(name)}" ${online ? "" : "disabled"} type="button">Enable</button>` : ""}
        ${name === "all" ? "" : `<button class="btn ghost small" data-gravity="${esc(name)}" ${online && !g.running ? "" : "disabled"} type="button">${g.running ? "Updating gravity …" : "Update gravity"}</button>`}
        ${g.error ? `<span class="crit small">✕ ${esc(g.error)}</span>` : ""}
        ${g.output && !g.running ? `<details><summary class="small">Last gravity output</summary><pre class="gravout">${esc(g.output)}</pre></details>` : ""}</div>`;
    };
    el.innerHTML = row("all", "All nodes", PH.nodes.some((n) => n.online)) + PH.nodes.map((n) => row(n.name, window.WW.lab(n), n.online)).join("") + `<div id="ph-ctl-msg" class="small ${lastMsg[1]}" aria-live="polite">${esc(lastMsg[0])}</div>`;
  }
  let lastMsg = ["", "muted"];
  const msg = (t, c) => { lastMsg = [t, c || "muted"]; const m = $("ph-ctl-msg"); if (m) { m.textContent = t; m.className = "small " + lastMsg[1]; } };

  async function refreshGravity() {
    try { GRAV = await api("/api/pihole/gravity"); controls(); if (Object.values(GRAV).some((g) => g.running)) setTimeout(refreshGravity, 3000); } catch {}
  }

  document.addEventListener("click", async (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    try {
      if (b.dataset.pause != null && b.dataset.pause !== "") {
        const mins = +b.dataset.min;
        if (!confirm(mins ? `Pause blocking on ${b.dataset.pause} for ${mins} minutes?` : `Disable blocking on ${b.dataset.pause} until you enable it again?`)) return;
        const r = await api("/api/pihole/blocking", { node: b.dataset.pause, enabled: false, minutes: mins });
        msg("Blocking paused: " + Object.entries(r.result).map(([k, v]) => `${k} ${v}`).join(", "), "ok");
        document.dispatchEvent(new Event("ww:pihole-refresh"));
      } else if (b.dataset.resume) {
        const r = await api("/api/pihole/blocking", { node: b.dataset.resume, enabled: true });
        msg("Blocking enabled: " + Object.entries(r.result).map(([k, v]) => `${k} ${v}`).join(", "), "ok");
        document.dispatchEvent(new Event("ww:pihole-refresh"));
      } else if (b.dataset.gravity) {
        if (!confirm(`Run gravity (pihole -g) on ${b.dataset.gravity}? This downloads all adlists and can take a minute.`)) return;
        const r = await api("/api/pihole/gravity", { node: b.dataset.gravity });
        msg(r.ok ? "Gravity started." : "Gravity is already running.", r.ok ? "ok" : "warn");
        setTimeout(refreshGravity, 800);
      }
    } catch (er) { if (er.message !== "auth") msg(er.message, "crit"); }
  });
  document.addEventListener("ww:pihole-refresh", async () => { window.dispatchEvent(new Event("ww:phrefresh")); });

  // ------------------------------------------------------------------ heatmap + feed hits
  async function loadExtra() {
    let x;
    try { x = await api("/api/pihole/extra"); } catch { return; }
    drawBlocked(x);
    hits(x);
  }
  // ------------------------------------------------------------------ blocked queries line chart
  function drawBlocked(x) {
    const el = $("ph-heat"), names = Object.keys(x.history || {});
    if (!names.length) { el.innerHTML = `<p class="muted small">No data (Pi-hole not configured or not reachable).</p>`; return; }
    const nowH = Math.floor(Date.now() / 3600000) * 3600;
    const hours = Array.from({ length: 24 }, (_, i) => nowH - (23 - i) * 3600);
    const cur = {}, prev = {};
    let hasPrev = false;
    for (const n of names) {
      const a = Object.fromEntries((x.history[n] || []).map((h) => [h.hour, h.blocked]));
      const b = Object.fromEntries(((x.previous || {})[n] || []).map((h) => [h.hour, h.blocked]));
      cur[n] = hours.map((h) => (h in a ? a[h] : null));
      prev[n] = hours.map((h) => (h - 86400 in b ? b[h - 86400] : null));
      if (prev[n].some((v) => v != null)) hasPrev = true;
    }
    const all = [...names.flatMap((n) => cur[n]), ...names.flatMap((n) => prev[n])].filter((v) => v != null);
    const top = Math.max(1, ...all);
    const nice = (m) => { const p = Math.pow(10, Math.floor(Math.log10(m))); for (const s of [1, 2, 2.5, 5, 10]) if (s * p >= m) return s * p; return 10 * p; };
    const ymax = nice(top);
    const W = 760, H = 250, L = 50, R = 12, T = 12, B = 30;
    const X = (i) => L + (i * (W - L - R)) / 23, Y = (v) => T + (1 - v / ymax) * (H - T - B);
    const path = (vals) => { let d = "", pen = false; vals.forEach((v, i) => { if (v == null) { pen = false; return; } d += `${pen ? "L" : "M"}${X(i).toFixed(1)},${Y(v).toFixed(1)}`; pen = true; }); return d; };
    const hh = (h) => new Date(h * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
    const grid = [0, 0.5, 1].map((f) => `<line x1="${L}" x2="${W - R}" y1="${Y(f * ymax)}" y2="${Y(f * ymax)}" class="cgrid"/><text x="${L - 6}" y="${Y(f * ymax) + 4}" text-anchor="end" class="cax">${fmt(f * ymax)}</text>`).join("");
    const xl = hours.map((h, i) => (i % 4 === 3 || i === 0 ? `<text x="${X(i)}" y="${H - 8}" text-anchor="middle" class="cax">${hh(h)}</text>` : "")).join("");
    const lines = names.map((n, k) => `<path d="${path(prev[n])}" class="cl cprev c${k % 2 + 1}"/><path d="${path(cur[n])}" class="cl c${k % 2 + 1}"/>`
      + cur[n].map((v, i) => (v == null ? "" : `<circle cx="${X(i)}" cy="${Y(v)}" r="2.5" class="cdot c${k % 2 + 1}"/>`)).join("")).join("");
    const legend = names.map((n, k) => `<span class="lgi"><i class="sw c${k % 2 + 1}"></i>${esc(n)}</span>`).join("") +
      (hasPrev ? `<span class="lgi"><i class="sw dash"></i>same hours, day before</span>` : `<span class="muted small">Dashed line (day before) appears once wardwire has recorded 24 h.</span>`);
    const totals = names.map((n) => `${esc(n)}: ${fmt(cur[n].reduce((s, v) => s + (v || 0), 0))}`).join(" · ");
    const rows = hours.map((h, i) => `<tr><td>${hh(h)}</td>${names.map((n) => `<td class="num">${cur[n][i] == null ? "–" : fmt(cur[n][i])}</td><td class="num muted">${prev[n][i] == null ? "–" : fmt(prev[n][i])}</td>`).join("")}</tr>`).join("");
    el.innerHTML = `<div class="lgrow">${legend}</div>
      <div class="chartwrap"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Blocked queries per hour, last 24 hours. ${esc(totals)}">${grid}${xl}${lines}<line id="ph-cross" y1="${T}" y2="${H - B}" class="ccross" hidden/><rect id="ph-hit" x="${L}" y="${T}" width="${W - L - R}" height="${H - T - B}" fill="transparent"/></svg><div id="ph-ctip" class="ctip" hidden></div></div>
      <p class="small muted">Last 24 h blocked, ${totals}</p>
      <details><summary class="small">Show numbers</summary><div class="scroll"><table><thead><tr><th>Hour</th>${names.map((n) => `<th class="num">${esc(n)}</th><th class="num muted">day before</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table></div></details>`;
    const svg = el.querySelector("svg"), hit = $("ph-hit"), cross = $("ph-cross"), ctip = $("ph-ctip");
    const move = (ev) => {
      const r = svg.getBoundingClientRect(), px = ((ev.clientX - r.left) / r.width) * W;
      const i = Math.max(0, Math.min(23, Math.round(((px - L) / (W - L - R)) * 23)));
      cross.setAttribute("x1", X(i)); cross.setAttribute("x2", X(i)); cross.removeAttribute("hidden");
      ctip.innerHTML = `<b>${hh(hours[i])}</b>` + names.map((n, k) => `<div><i class="sw c${k % 2 + 1}"></i>${esc(n)}: <b>${cur[n][i] == null ? "–" : fmt(cur[n][i])}</b>${prev[n][i] != null ? ` <span class="muted">(day before ${fmt(prev[n][i])})</span>` : ""}</div>`).join("");
      ctip.hidden = false;
      const left = (X(i) / W) * r.width;
      ctip.style.left = (left > r.width * 0.6 ? left - ctip.offsetWidth - 10 : left + 10) + "px";
    };
    hit.addEventListener("mousemove", move); hit.addEventListener("touchmove", (e) => move(e.touches[0]), { passive: true });
    hit.addEventListener("mouseleave", () => { cross.setAttribute("hidden", ""); ctip.hidden = true; });
  }
  let LASTX = null;
  function hits(x) {
    if (x) LASTX = x;
    x = LASTX;
    const D = window.WW.getData();
    if (!x || !D) return;
    const enough = x.sample_domains >= 50;
    for (const td of document.querySelectorAll("[data-hits]")) {
      const f = D.feeds.find((z) => z.name === td.dataset.hits);
      if (!f || !f.enabled || f.kind !== "domain" || !x.sample_domains) { td.textContent = ""; continue; }
      const n = x.feed_hits[f.name] || 0;
      td.innerHTML = n ? `${fmt(n)}` : (enough ? `<span class="nohit" data-tip="None of ${fmt(x.sample_domains)} blocked domains of the last 24 h came from this feed (sample, not proof)"><b aria-hidden="true">!</b> none</span>` : "<span class=\"muted\">–</span>");
    }
  }
  document.addEventListener("ww:data", () => hits());

  // ------------------------------------------------------------------ DNS test
  document.addEventListener("ww:lookup", async (ev) => {
    const r = ev.detail;
    if (!r || r.type !== "domain") return;
    const host = $("lookupresult");
    let box = document.getElementById("dnstest-out");
    if (!box) { box = document.createElement("div"); box.id = "dnstest-out"; box.setAttribute("aria-live", "polite"); host.appendChild(box); }
    box.innerHTML = `<h3 class="small">Live DNS answer</h3><span class="muted small">Asking the Pi-holes …</span>`;
    try {
      const d = await api("/api/dnstest", { name: r.query });
      if (window.__lk !== r) return;                      // a newer lookup replaced this one
      const label = { blocked: ["✕", "blocked (0.0.0.0)", "crit"], answer: ["✓", "resolves", "ok"], nxdomain: ["!", "NXDOMAIN (blocked or does not exist)", "warn"], empty: ["–", "empty answer", "muted"], error: ["!", "no answer", "warn"] };
      box.innerHTML = `<h3 class="small">Live DNS answer</h3><div class="dnsres">${d.results.map((x) => { const [i, t, c] = label[x.status] || ["?", x.status, "muted"];
        return `<div><b>${esc(x.name)}</b> <span class="muted small">${esc(x.server)}</span><div class="${c}"><b aria-hidden="true">${i}</b> ${esc(t)}</div>${x.answers && x.answers.length ? `<div class="small mono">${x.answers.map(esc).join(", ")}</div>` : ""}${x.error ? `<div class="small muted">${esc(x.error)}</div>` : ""}</div>`; }).join("") || "<p class=\"muted small\">Pi-hole connection is not configured.</p>"}</div>`;
    } catch (er) { box.innerHTML = `<span class="muted small">Live DNS check unavailable: ${esc(er.message)}</span>`; }
  });

  // ------------------------------------------------------------------ Connections
  const GROUPS = [
    ["Pi-hole 1", "pihole1", [["PIHOLE_1_NAME", "Name"], ["PIHOLE_1_DESC", "Description (e.g. RaspberryPI)"], ["PIHOLE_1_URL", "URL (http://10.0.0.28)"], ["PIHOLE_1_PASSWORD", "App password", true]]],
    ["Pi-hole 2", "pihole2", [["PIHOLE_2_NAME", "Name"], ["PIHOLE_2_DESC", "Description (e.g. Portainer)"], ["PIHOLE_2_URL", "URL (http://10.0.0.29)"], ["PIHOLE_2_PASSWORD", "App password", true]]],
    ["Virtual IP", "vip", [["PIHOLE_VIP_URL", "URL (http://10.0.0.8)"]]],
    ["Mail alerts", "mail", [["SMTP_HOST", "SMTP host"], ["SMTP_PORT", "Port"], ["MAIL_FROM", "Sender"], ["MAIL_TO", "Recipient(s)"]]],
    ["UniFi", "unifi", [["UNIFI_URL", "URL (e.g. https://10.0.0.1)"], ["UNIFI_URL_FALLBACK", "Fallback URL (optional, used when the first is unreachable)"], ["UNIFI_USER", "User"], ["UNIFI_PASS", "Password", true], ["UNIFI_API_KEY", "API key (instead of user and password)", true], ["UNIFI_SITE", "Site (default)"], ["UNIFI_VERIFY_TLS", "Check certificate (false for the UDM's self-signed one)"], ["UNIFI_VERIFY_TLS_FALLBACK", "Check certificate for the fallback (empty = same)"], ["UNIFI_GROUP_DOH", "DoH server group (e.g. wardwire-doh-ips)"], ["UNIFI_GROUP", "Security IP group (- = off)"], ["UNIFI_GROUP6", "IPv6 group (optional)"], ["UNIFI_AUTO", "Update automatically after every build (true/false)"], ["UNIFI_DRY_RUN", "Dry run for automatic updates (true/false)"]]],
    ["Backup (R2)", "backup", [["R2_ENDPOINT", "Endpoint (https://<account id>.r2.cloudflarestorage.com)"], ["R2_BUCKET", "Bucket"], ["R2_ACCESS_KEY_ID", "Access key ID", true], ["R2_SECRET_ACCESS_KEY", "Secret access key", true], ["BACKUP_PASSWORD", "Backup password (at least 12 characters; without it a backup cannot be opened)", true], ["BACKUP_AUTO", "Back up daily (true/false)"], ["BACKUP_KEEP", "Backups to keep (default 14)"], ["BACKUP_MAX_GB", "Size limit in GB (default and maximum 5)"]]],
    ["Lists for Pi-hole", null, [["LIST_BASE_URL", "Address Pi-hole and UniFi use to fetch the lists, e.g. http://<docker host IP>:<port> (no Traefik name; this is only shown on the Overview)"]]],
    ["Tokens", null, [["LIST_TOKEN", "List token (lists need ?token=...)", true], ["METRICS_TOKEN", "Metrics token (enables /metrics)", true]]],
    ["Replica sync", null, [["SYNC_TOKEN", "Token others need to copy my settings (primary)", true], ["SYNC_FROM", "Primary URL (set this on the replica)"], ["SYNC_FROM_TOKEN", "Primary's token (replica)", true]]],
    ["Notifications", "webhook", [["NTFY_URL", "ntfy topic URL (e.g. https://ntfy.sh/my-topic)", true], ["NTFY_TOKEN", "ntfy access token (optional)", true], ["TELEGRAM_BOT_TOKEN", "Telegram bot token (from @BotFather)", true], ["TELEGRAM_CHAT_ID", "Telegram chat ID"], ["WEBHOOK_URL", "Webhook URL (JSON POST)", true], ["UPTIME_KUMA_URL", "Uptime Kuma push URL", true]]],
  ];
  const ph = (k, secret, c) => secret ? (c[k].set ? "set (leave empty to keep)" : "not set") : "";
  async function loadConnections() {
    let c;
    try { c = await api("/api/connections"); } catch { return; }
    const restore = window.WW.drafts ? window.WW.drafts($("conn-form")) : () => {};
    $("conn-form").innerHTML = GROUPS.map(([title, test, fields]) => `<fieldset><legend>${esc(title)}</legend><div class="connrow">${fields.map(([k, label, secret]) =>
      `<label class="field"><span class="lbl">${esc(label)}</span><input type="${secret ? "password" : "text"}" data-conn="${k}" autocomplete="off" spellcheck="false" value="${secret ? "" : esc(c[k].value || "")}" placeholder="${esc(ph(k, secret, c))}">
        <span class="src">${esc(c[k].source === "dashboard" ? "set here" : c[k].source === "environment" ? "from Portainer" : "not set")}${secret && c[k].set ? ` · <a href="#" data-clear="${k}">clear</a>` : ""}</span></label>`).join("")}</div>
      ${test === "unifi" ? `<div class="small muted" data-unifistat aria-live="polite">Loading status …</div>` : ""}${test === "backup" ? `<div class="small muted" data-backupstat aria-live="polite">Loading status …</div>` : ""}
      <div class="inline"><button class="btn small" data-save-conn="${esc(title)}" type="button">Save</button>${test ? `<button class="btn ghost small" data-test="${test}" type="button">Test</button>` : ""}${test === "unifi" ? `<button class="btn ghost small" data-unifi="preview" type="button">Preview</button><button class="btn small" data-unifi="sync" type="button">Update groups now</button>` : ""}${test === "backup" ? `<button class="btn small" data-backup="run" type="button">Back up now</button><button class="btn ghost small" data-backup="verify" type="button">Check newest backup</button>` : ""}<button class="btn ghost small connclose" type="button">Close</button><span class="small muted" data-connmsg="${esc(title)}" aria-live="polite"></span></div></fieldset>`).join("");
    restore();
    let nodes = [];
    try { nodes = (await api("/api/pihole")).nodes || []; } catch {}
    const norm = (u) => String(u || "").replace(/\/+$/, "");
    $("conn-tiles").innerHTML = GROUPS.map(([title, test, fields], i) => {
      const set = fields.filter(([k, , s]) => (s ? c[k].set : c[k].value));
      const urlKey = fields.find(([k]) => /_URL$/.test(k) && !/WEBHOOK|KUMA|SYNC/.test(k));
      const node = urlKey && nodes.find((n) => norm(n.url) === norm(c[urlKey[0]].value));
      let st = set.length ? `<span class="ok"><b aria-hidden="true">✓</b> ${set.length} of ${fields.length} set</span>` : `<span class="muted">not set</span>`;
      if (node) st = node.online ? `<span class="ok"><b aria-hidden="true">✓</b> online</span>` : `<span class="crit"><b aria-hidden="true">✕</b> offline</span>`;
      const name = fields[0][0].endsWith("_NAME") ? [c[fields[0][0]].value, c[fields[1][0]].value].filter(Boolean) : [];
      const head = name.length === 2 ? `${name[0]} (${name[1]})` : name[0] || title;
      return `<button type="button" class="ctile" data-conn-open="${i}"><b>${esc(head)}</b><span class="small muted">${esc(head === title ? "" : title)}</span>${st}</button>`;
    }).join("");
    if (openConn != null) setConnOpen(openConn);
    loadUnifiStatus(); loadBackupStatus();
  }
  let openConn = null;
  function setConnOpen(i) {
    openConn = i;
    document.querySelectorAll("#conn-form fieldset").forEach((f, k) => f.classList.toggle("open", k === i));
    $("conn-backdrop").hidden = i == null;
  }
  document.addEventListener("click", (e) => {
    const o = e.target.closest("[data-conn-open]");
    if (o) return setConnOpen(+o.dataset.connOpen);
    if (e.target.closest(".connclose") || e.target.id === "conn-backdrop") setConnOpen(null);
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && openConn != null) setConnOpen(null); });
  const unifiText = (l) => {
    if (!l) return "No run yet.";
    const when = new Date(l.time * 1000).toLocaleString();
    const mode = { preview: "preview", sync: "update", auto: "automatic run" }[l.mode] || l.mode;
    if (!l.ok) return `✕ ${when} (${mode}): ${l.error}`;
    const rows = (l.groups || []).map((g) => g.error ? `${g.group}: ${g.error}` : `${g.group}: ${g.entries} entries, +${g.add} / −${g.remove}${g.created ? ", new group" : ""}${g.applied ? ", written" : ""}`);
    return `✓ ${when} (${mode}${l.via_fallback ? ", via fallback address" : ""}${l.dry_run && l.mode !== "preview" ? ", dry run: nothing written" : ""}): ${rows.join(" · ") || "nothing to do"}`;
  };
  async function loadUnifiStatus() {
    const el = document.querySelector("[data-unifistat]");
    if (!el) return;
    try {
      const u = await api("/api/unifi");
      el.textContent = `Automatic: ${u.auto ? "on" + (u.dry_run ? " (dry run)" : "") : "off (buttons only)"} · Groups: ${u.groups.join(", ") || "none set"} · Last: ${unifiText(u.last)}`;
    } catch { el.textContent = ""; }
  }
  const mb = (n) => n < 1048576 ? Math.max(1, Math.round(n / 1024)) + " KB" : (n / 1048576).toFixed(1) + " MB";
  const backupLast = (l) => !l ? "No backup yet." : l.ok ? `✓ ${new Date(l.time * 1000).toLocaleString()} (${l.mode}): ${mb(l.size)}, ${l.count} kept` : `✕ ${new Date(l.time * 1000).toLocaleString()} (${l.mode}): ${l.error}`;
  async function loadBackupStatus(extra) {
    const el = document.querySelector("[data-backupstat]");
    if (!el) return;
    try {
      const u = await api("/api/backup");
      const head = `Daily: ${u.auto ? "on" : "off"} · Keep ${u.keep} · Limit ${u.max_gb} GB${u.total_bytes != null ? " · Used " + mb(u.total_bytes) : ""} · Password: ${u.password_set ? "set" : "NOT SET"}`;
      const items = (u.items || []).slice(0, 14).map((i) => `<li><a href="/api/backup/download?key=${encodeURIComponent(i.key)}">${esc(i.key.split("/").pop())}</a> ${mb(i.size)}</li>`).join("");
      el.innerHTML = `${esc(head)}<br>Last: ${esc(backupLast(u.last))}${u.error ? `<br><span class="crit">${esc(u.error)}</span>` : ""}${extra ? `<br>${esc(extra)}` : ""}${items ? `<ul class="small">${items}</ul>` : ""}`;
    } catch { el.textContent = ""; }
  }
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-backup]");
    if (!b) return;
    const fs = b.closest("fieldset"), m = fs.querySelector("[data-connmsg]");
    const say = (x, c) => { m.textContent = x; m.className = "small " + (c || "muted"); };
    say(b.dataset.backup === "run" ? "Backing up …" : "Downloading and checking …");
    try {
      const r = await api("/api/backup/" + b.dataset.backup, {});
      if (!r.ok) { say("✕ " + r.error, "crit"); loadBackupStatus(); return; }
      if (b.dataset.backup === "run") say("✓ Backup uploaded (" + mb(r.result.size) + ")", "ok");
      else say(`✓ Opens correctly: ${r.result.files.length} files, ${r.result.users ?? "?"} users, wardwire ${r.result.wardwire}, created ${r.result.created}`, "ok");
      loadBackupStatus();
    } catch (er) { if (er.message !== "auth") say(er.message, "crit"); }
  });
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-unifi]");
    if (!b) return;
    const fs = b.closest("fieldset"), m = fs.querySelector("[data-connmsg]");
    const say = (x, c) => { m.textContent = x; m.className = "small " + (c || "muted"); };
    if (b.dataset.unifi === "sync" && !confirm("Write the DoH IP list into the UniFi group now?")) return;
    say(b.dataset.unifi === "sync" ? "Updating …" : "Calculating …");
    try {
      const r = await api("/api/unifi/sync", { preview: b.dataset.unifi === "preview" });
      say(r.ok ? unifiText(r.result) : "✕ " + r.error, r.ok ? "ok" : "crit");
      loadUnifiStatus();
    } catch (er) { if (er.message !== "auth") say(er.message, "crit"); }
  });
  document.addEventListener("click", async (e) => {
    const clr = e.target.closest("[data-clear]");
    if (clr) { e.preventDefault(); try { await api("/api/connections", { values: { [clr.dataset.clear]: "__clear__" } }); await loadConnections(); document.dispatchEvent(new Event("ww:connections")); } catch (er) { alert(er.message); } return; }
    const s = e.target.closest("[data-save-conn]");
    const t = e.target.closest("[data-test]");
    if (!s && !t) return;
    const fs = e.target.closest("fieldset");
    const m = fs.querySelector("[data-connmsg]");
    const say = (x, c) => { m.textContent = x; m.className = "small " + (c || "muted"); };
    try {
      if (s) {
        const values = {};
        for (const i of fs.querySelectorAll("[data-conn]")) values[i.dataset.conn] = i.value;
        await api("/api/connections", { values });
        await loadConnections();
        const m2 = document.querySelector(`[data-connmsg="${CSS.escape(s.dataset.saveConn)}"]`);
        if (m2) { m2.textContent = "Saved and applied."; m2.className = "small ok"; }
        document.dispatchEvent(new Event("ww:connections"));
      } else {
        say("Testing …");
        const r = await api("/api/connections/test", { what: t.dataset.test });
        say(r.ok ? "✓ " + r.message : "✕ " + r.error, r.ok ? "ok" : "crit");
      }
    } catch (er) { if (er.message !== "auth") say(er.message, "crit"); }
  });

  window.addEventListener("ww:phrefresh", () => { /* panels.js refreshes on its own timer; force an immediate refresh */ const b = $("ph-refresh"); if (b) b.click(); });
  document.addEventListener("ww:pihole", (e) => { PH = e.detail; controls(); });
  document.addEventListener("ww:tab", (e) => {
    if (e.detail === "pihole") { loadExtra(); refreshGravity(); }
    if (e.detail === "feeds") loadExtra();
    if (e.detail === "settings") loadConnections();
  });
})();
