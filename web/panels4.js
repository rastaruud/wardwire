"use strict";
// 0.16.0/0.17.0: Pi-hole rules (allow/block, exact/regex) written through the Pi-hole API, tagged "wardwire".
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
  const TYPE = { allow: "Allow", deny: "Block" };
  let DATA = null, PENDING = null;

  function resultText(res) {
    return Object.entries(res || {}).map(([n, v]) => `${n}: ${v}`).join(" · ");
  }

  // ---- 0.17.0: one merged list of all rules of both Pi-holes, edited from here
  const SIZES = [10, 25, 100];
  let SORT = { key: "domain", dir: 1 }, PAGE = 1, SIZE = 25, VIEW = [], CUR = null, BLOCKOK = false, WANTQ = null;
  try { const v = +localStorage.getItem("ww-rules-size"); if (SIZES.includes(v)) SIZE = v; } catch {}
  $("rl-size").value = String(SIZE);

  let GD = null, TD = null;
  async function load(refresh) {
    try { DATA = await api("/api/rules" + (refresh ? "?refresh=1" : "")); } catch (e) { $("rl-sub").textContent = e.message; return; }
    if (!DATA.enabled) {
      $("rl-sub").textContent = "Pi-hole is not connected (Settings → Connections).";
      $("rl-table").innerHTML = "";
      return;
    }
    // group dropdown only when there is a choice; tags = the words already used in rule notes + new ones
    const gl = DATA.groups || [];
    $("rl-groupf").hidden = gl.length < 2;
    if (!GD) GD = WW.multiDrop($("rl-groups"), { items: () => (DATA.groups || []).map((g) => ({ v: g, l: g })), selected: ["Default"], empty: "Default" });
    else if (!GD.get().every((g) => gl.includes(g))) GD.set(gl.includes("Default") ? ["Default"] : []);
    if (!TD) TD = WW.multiDrop($("rl-tags"), { items: () => existingTags(), selected: [], empty: "none", allowNew: "New tag", noItems: "No tags yet" });
    const ns = $("rl-node");
    const cur = ns.value;
    ns.innerHTML = `<option value="all">all</option>` + Object.keys(DATA.nodes).map((n) => `<option ${n === cur ? "selected" : ""}>${esc(n)}</option>`).join("");
    if (WANTQ !== null) { $("rl-q").value = WANTQ; WANTQ = null; for (const id of ["rl-f-type", "rl-f-kind", "rl-f-by", "rl-f-st"]) $(id).value = ""; PAGE = 1; }
    render();
  }

  function filtered() {
    const m = DATA.merged || { rules: [] };
    const q = $("rl-q").value.trim().toLowerCase();
    const ft = $("rl-f-type").value, fk = $("rl-f-kind").value, fb = $("rl-f-by").value, fs = $("rl-f-st").value;
    let rows = m.rules.filter((r) => (!ft || r.type === ft) && (!fk || r.kind === fk) && (!fb || (fb === "ours") === r.ours)
      && (!fs || (fs === "on" ? r.enabled : fs === "off" ? !r.enabled : r.drift))
      && (!q || r.domain.toLowerCase().includes(q) || (r.comment || "").toLowerCase().includes(q) || r.groups.join(" ").toLowerCase().includes(q)));
    const k = SORT.key;
    rows = rows.slice().sort((a, b) => {
      const x = k === "enabled" ? +a.enabled : String(a[k] ?? "").toLowerCase(), y = k === "enabled" ? +b.enabled : String(b[k] ?? "").toLowerCase();
      return (x < y ? -1 : x > y ? 1 : 0) * SORT.dir;
    });
    return rows;
  }

  function onCell(r, nodes) {
    if (!nodes.length) return "";
    const only = r.on.length === nodes.length ? "all" : r.on.join(", ") + " only";
    return `${esc(only)}${r.drift ? ` <span class="warn" title="${esc(r.drift_why)}"><b aria-hidden="true">!</b> differs</span>` : ""}`;
  }

  function render() {
    const m = DATA.merged || { rules: [], nodes: [], offline: [] };
    const rows = filtered();
    const pages = Math.max(1, Math.ceil(rows.length / SIZE));
    PAGE = Math.min(Math.max(1, PAGE), pages);
    VIEW = rows.slice((PAGE - 1) * SIZE, PAGE * SIZE);
    const th = (key, label) => `<th><button class="sortbtn" data-sort="${key}" type="button" aria-label="Sort by ${label}">${label}${SORT.key === key ? (SORT.dir > 0 ? " ▲" : " ▼") : ""}</button></th>`;
    $("rl-table").innerHTML = `<thead><tr>${th("domain", "Rule")}${th("type", "Action")}${th("kind", "Match")}<th>Groups</th><th>Comment</th><th>On</th>${th("enabled", "Status")}<th></th></tr></thead><tbody>${
      VIEW.map((r, i) => `<tr${r.enabled ? "" : ' class="off"'}>
        <td><code class="rlcode" title="${esc(r.domain)}">${esc(r.domain)}</code></td>
        <td>${r.type === "allow" ? '<span class="ok"><b aria-hidden="true">✓</b> Allow</span>' : '<span class="crit"><b aria-hidden="true">✕</b> Block</span>'}</td>
        <td>${esc(r.kind)}</td><td class="small">${esc(r.groups.join(", "))}</td>
        <td class="small">${esc((r.comment || "").replace(/^wardwire:?\s*/, ""))} ${r.ours ? '<span class="chip">wardwire</span>' : '<span class="chip hand">by hand</span>'}</td>
        <td class="small">${onCell(r, m.nodes)}</td>
        <td><button class="btn ghost tiny" data-tg="${i}" type="button">${r.enabled ? "Enabled" : "Disabled"}</button></td>
        <td><button class="btn ghost small" data-ed="${i}" type="button">Edit</button></td></tr>`).join("") ||
      `<tr><td colspan="8" class="muted">${m.rules.length ? "No rules match the filter." : "No rules."}</td></tr>`}</tbody>`;
    const from = rows.length ? (PAGE - 1) * SIZE + 1 : 0, to = Math.min(PAGE * SIZE, rows.length);
    $("rl-count").textContent = `Showing ${fmt(from)} to ${fmt(to)} of ${fmt(rows.length)} rules` + (rows.length !== m.rules.length ? ` (filtered from ${fmt(m.rules.length)})` : "");
    $("rl-page").textContent = `Page ${PAGE} of ${pages}`;
    $("rl-first").disabled = $("rl-prev").disabled = PAGE <= 1;
    $("rl-next").disabled = $("rl-last").disabled = PAGE >= pages;
    const off = (m.offline || []).map((o) => `${o.node} offline (${o.error})`);
    const hand = m.rules.filter((r) => !r.ours).length, drift = m.rules.filter((r) => r.drift).length;
    $("rl-sub").innerHTML = `${fmt(m.rules.length)} rules on ${esc((m.nodes || []).join(" and ") || "no Pi-hole")}; ${fmt(hand)} made by hand.${drift ? ` <span class="warn"><b aria-hidden="true">!</b> ${fmt(drift)} differ between the Pi-holes (filter: Show → Differs).</span>` : ""}${off.length ? ` <span class="warn"><b aria-hidden="true">!</b> ${esc(off.join("; "))}</span>` : ""}`;
    for (const b of $("rl-table").querySelectorAll("[data-sort]")) b.addEventListener("click", () => { SORT = { key: b.dataset.sort, dir: SORT.key === b.dataset.sort ? -SORT.dir : 1 }; render(); });
    for (const b of $("rl-table").querySelectorAll("[data-ed]")) b.addEventListener("click", () => openEdit(VIEW[+b.dataset.ed]));
    for (const b of $("rl-table").querySelectorAll("[data-tg]")) b.addEventListener("click", () => quickToggle(VIEW[+b.dataset.tg]));
  }

  // own OK/Cancel dialog (browser pop-ups can be switched off per site)
  function ask(title, text, ok) {
    return new Promise((res) => {
      const d = $("rl-ask");
      $("ask-title").textContent = title; $("ask-text").textContent = text; $("ask-yes").textContent = ok || "OK";
      const done = (v) => { d.onclose = null; d.close(); res(v); };
      $("ask-yes").onclick = () => done(true); $("ask-no").onclick = () => done(false);
      d.onclose = () => res(false);                                  // Esc
      d.showModal(); $("ask-no").focus();
    });
  }
  const sayRule = (r) => `${r.type === "allow" ? "Allow" : "Block"} · ${r.kind}\n${r.domain}\non ${r.on.join(" and ")}`;

  async function quickToggle(r) {
    const verb = r.enabled ? "Disable" : "Enable";
    if (!(await ask(`${verb} this rule?`, sayRule(r) + (r.ours ? "" : "\n\nThis rule was made by hand in Pi-hole."), verb))) return;
    const b = { op: "update", type: r.type, kind: r.kind, domain: r.domain, node: "all", enabled: !r.enabled, confirmed: !r.ours };
    try {
      const j = await api("/api/rules", b);
      if (j.needs_confirm) {
        if (!(await ask("Enable this block rule?", sayRule(r), "Enable"))) return;
        await api("/api/rules", { ...b, confirmed: true });
      }
    } catch (e) { await ask("Could not change the rule", e.message, "OK"); }
    load(true);
  }

  // ---- edit dialog
  function openEdit(r) {
    CUR = r; BLOCKOK = false;
    $("rle-where").textContent = `On ${r.on.join(" and ")}. Changes go to the Pi-hole selected below.`;
    $("rle-domain").value = r.domain;
    $("rle-type").value = r.type; $("rle-kind").value = r.kind;
    $("rle-comment").value = r.ours ? (r.comment || "").replace(/^wardwire:?\s*/, "") : (r.comment || "");
    $("rle-enabled").checked = r.enabled;
    $("rle-groups").innerHTML = DATA.groups.map((g) => `<label class="alrow"><input type="checkbox" value="${esc(g)}" ${r.groups.includes(g) ? "checked" : ""}> ${esc(g)}</label>`).join(" ");
    $("rle-node").innerHTML = `<option value="all">all (${esc(r.on.join(" + "))})</option>` + r.on.map((n) => `<option>${esc(n)}</option>`).join("");
    $("rle-hand").hidden = r.ours; $("rle-ok").checked = false;
    $("rle-note").hidden = true; $("rle-result").textContent = "";
    $("rle-title").textContent = r.ours ? "Edit rule (created by wardwire)" : "Edit rule (made by hand)";
    $("rl-edit").showModal();
  }
  function kindNote() {
    const r = CUR; if (!r) return;
    const nt = $("rle-type").value, nk = $("rle-kind").value, n = $("rle-note");
    const msgs = [];
    if (nk !== r.kind) msgs.push(`The text stays as it is and is now used as ${nk === "regex" ? "a regular expression" : "an exact domain"}. Check that it still means what you want.`);
    if (nt !== r.type) msgs.push(nt === "deny" ? "This rule will now block instead of allow." : "This rule will now allow instead of block.");
    n.hidden = !msgs.length; n.textContent = msgs.join(" ");
  }
  async function saveEdit() {
    const r = CUR; if (!r) return;
    if (!r.ours && !$("rle-ok").checked) { $("rle-result").textContent = "Tick the box to confirm that this rule was made by hand."; return; }
    const groups = [...$("rle-groups").querySelectorAll("input:checked")].map((i) => i.value);
    if (!groups.length) { $("rle-result").textContent = "Choose at least one group."; return; }
    const b = { op: "update", type: r.type, kind: r.kind, domain: r.domain, node: $("rle-node").value, enabled: $("rle-enabled").checked, comment: $("rle-comment").value, groups,
                new_type: $("rle-type").value, new_kind: $("rle-kind").value, confirmed: !r.ours || BLOCKOK };
    $("rle-result").textContent = "Working…";
    try {
      let j = await api("/api/rules", b);
      if (j.needs_confirm) {
        BLOCKOK = true;
        $("rle-result").textContent = "This makes a regex block rule. Click Save again to confirm.";
        return;
      }
      $("rle-result").textContent = (j.ok ? "Saved. " : "Failed. ") + resultText(j.result);
      if (j.ok) { setTimeout(() => $("rl-edit").close(), 700); load(true); } else load(true);
    } catch (e) { $("rle-result").textContent = e.message; }
  }
  async function deleteEdit() {
    const r = CUR; if (!r) return;
    if (!r.ours && !$("rle-ok").checked) { $("rle-result").textContent = "Tick the box to confirm that this rule was made by hand."; return; }
    const node = $("rle-node").value;
    if (!(await ask("Delete this rule?", `${r.type === "allow" ? "Allow" : "Block"} · ${r.kind}\n${r.domain}\nfrom ${node === "all" ? r.on.join(" and ") : node}\n\nwardwire cannot undo this.`, "Delete"))) return;
    try {
      const j = await api("/api/rules", { op: "delete", type: r.type, kind: r.kind, domain: r.domain, node, confirmed: true });
      $("rle-result").textContent = (j.ok ? "Deleted. " : "Failed. ") + resultText(j.result);
      if (j.ok) { setTimeout(() => $("rl-edit").close(), 700); }
    } catch (e) { $("rle-result").textContent = e.message; }
    load(true);
  }
  $("rle-type").addEventListener("change", kindNote); $("rle-kind").addEventListener("change", kindNote);
  $("rle-save").addEventListener("click", saveEdit); $("rle-del").addEventListener("click", deleteEdit);
  $("rle-cancel").addEventListener("click", () => $("rl-edit").close());
  // list controls
  for (const id of ["rl-q", "rl-f-type", "rl-f-kind", "rl-f-by", "rl-f-st"]) $(id).addEventListener(id === "rl-q" ? "input" : "change", () => { PAGE = 1; if (DATA) render(); });
  $("rl-size").addEventListener("change", () => { SIZE = +$("rl-size").value; PAGE = 1; try { localStorage.setItem("ww-rules-size", String(SIZE)); } catch {} if (DATA) render(); });
  $("rl-first").addEventListener("click", () => { PAGE = 1; render(); }); $("rl-prev").addEventListener("click", () => { PAGE--; render(); });
  $("rl-next").addEventListener("click", () => { PAGE++; render(); }); $("rl-last").addEventListener("click", () => { PAGE = 1e9; render(); });
  // link from the Overview lookup: open this tab with the search filled in
  // used by the map panel and the radar log
  window.WW.ask = ask;
  window.WW.openRuleEditor = async (ref) => {
    await load(true);
    const r = ((DATA && DATA.merged && DATA.merged.rules) || []).find((x) => x.type === ref.type && x.kind === ref.kind && x.domain.toLowerCase() === String(ref.domain).toLowerCase());
    if (!r) return false;
    openEdit(r);
    return true;
  };
  window.WW.openRules = (q) => { WANTQ = String(q || ""); if (location.hash === "#rules") load(); else location.hash = "#rules"; };

  function existingTags() {
    const set = new Set();
    for (const r of (DATA && DATA.merged && DATA.merged.rules) || []) {
      const c = (r.comment || "").replace(/^wardwire:?\s*/, "");
      for (const t of c.split(",")) { const v = t.trim(); if (v && v.length <= 40) set.add(v); }
    }
    return [...set].sort((a, b) => a.localeCompare(b)).map((v) => ({ v, l: v }));
  }

  function body() {
    const gl = (DATA && DATA.groups) || [];
    const groups = gl.length < 2 ? gl.slice(0, 1) : GD.get();
    return { op: "add", type: $("rl-type").value, mode: $("rl-mode").value, value: $("rl-value").value, node: $("rl-node").value,
             groups, note: TD.get().join(", ").slice(0, 100) };
  }

  function confirmBox(j) {
    const c = j.counts || {}, pl = j.plan;
    const exact = c.exact ? "" : " (at least; the number may be too low, see below)";
    const notes = [];
    if (c.retention_days != null && c.retention_days < 30) notes.push(`Pi-hole only keeps ${c.retention_days} days of history, so the 30-day number is smaller than reality.`);
    if (!c.exact && !(c.errors || []).length && pl.mode === "regex") notes.push("The scan of the query log is capped, so these are lower bounds.");
    for (const e of c.errors || []) notes.push("No count: " + e);
    const per = Object.entries(c.nodes || {}).map(([n, v]) => `${esc(n)}: ${fmt(v.h24)} / ${fmt(v.d30)}`).join(" · ");
    $("rl-confirm").hidden = false;
    $("rl-confirm").innerHTML = `<h3 id="rl-ctitle">${pl.tld ? "Block a whole top-level domain?" : "Block with a regex?"}</h3>
      <p class="small">This will write the ${esc(pl.kind)} block rule <code>${esc(pl.sent)}</code>${pl.tld ? " (it matches every name ending in ." + esc(pl.value) + ")" : ""}${pl.broad && !pl.tld ? " <b class=\"warn\">This pattern looks very broad.</b>" : ""}.</p>
      <p><b>${fmt(c.h24 || 0)}</b> queries in the last 24 hours · <b>${fmt(c.d30 || 0)}</b> queries in the last 30 days${exact}</p>
      <p class="muted small">${per ? "Per Pi-hole (24 h / 30 days): " + per : ""}</p>
      ${notes.map((n) => `<p class="small warn">${esc(n)}</p>`).join("")}
      <div class="formbtns"><button class="btn ghost" id="rl-no" type="button">Cancel</button><button class="btn" id="rl-yes" type="button">Yes, block it</button></div>`;
    $("rl-no").addEventListener("click", () => { $("rl-confirm").hidden = true; PENDING = null; });
    $("rl-yes").addEventListener("click", async () => {
      const b = PENDING; PENDING = null; $("rl-confirm").hidden = true;
      if (b) await submit({ ...b, confirmed: true });
    });
    $("rl-confirm").scrollIntoView({ block: "nearest" });
  }

  async function submit(b) {
    $("rl-result").textContent = "Working…";
    try {
      const j = await api("/api/rules", b);
      if (j.needs_confirm) { PENDING = b; $("rl-result").textContent = ""; confirmBox(j); return; }
      $("rl-result").textContent = (j.ok ? "Done. " : "Failed. ") + resultText(j.result);
      if (j.ok) $("rl-value").value = "";
    } catch (e) { $("rl-result").textContent = e.message; }
    load(true);
  }

  $("rl-form").addEventListener("submit", (ev) => { ev.preventDefault(); $("rl-confirm").hidden = true; submit(body()); });
  document.addEventListener("ww:tab", (e) => { if (e.detail === "rules") load(); });
  document.addEventListener("click", (e) => {                       // links in the Overview lookup
    const a = e.target.closest("[data-gorule]");
    if (a) { e.preventDefault(); window.WW.openRules(a.dataset.gorule); }
  });
  // app.js shows the first tab before this file has registered its handler: tell the panels once more (F5 on a tab)
  const t0 = document.body.dataset.tab;
  if (t0 && t0 !== "overview") document.dispatchEvent(new CustomEvent("ww:tab", { detail: t0 }));
})();
