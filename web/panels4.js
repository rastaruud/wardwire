"use strict";
// 0.16.0: Pi-hole rules (allow/block, exact/regex) written through the Pi-hole API, tagged "wardwire".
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

  async function load() {
    try { DATA = await api("/api/rules"); } catch (e) { $("rl-sub").textContent = e.message; return; }
    if (!DATA.enabled) {
      $("rl-sub").textContent = "Pi-hole is not connected (Settings → Connections).";
      $("rl-table").innerHTML = "";
      return;
    }
    const gs = $("rl-groups");
    const keep = new Set([...gs.selectedOptions].map((o) => o.value));
    gs.innerHTML = DATA.groups.map((g) => `<option value="${esc(g)}" ${keep.size ? (keep.has(g) ? "selected" : "") : (g === "Default" ? "selected" : "")}>${esc(g)}</option>`).join("");
    const ns = $("rl-node");
    const cur = ns.value;
    ns.innerHTML = `<option value="all">all</option>` + Object.keys(DATA.nodes).map((n) => `<option ${n === cur ? "selected" : ""}>${esc(n)}</option>`).join("");
    render();
  }

  function render() {
    const rows = [];
    let foreign = 0;
    for (const [node, v] of Object.entries(DATA.nodes)) {
      if (!v.online) { rows.push(`<tr><td>${esc(node)}</td><td colspan="5" class="warn">offline: ${esc(v.error || "")}</td></tr>`); continue; }
      foreign += v.foreign || 0;
      for (const r of v.rules) rows.push(`<tr><td>${esc(node)}</td><td>${esc(TYPE[r.type] || r.type)}</td><td>${esc(r.kind)}</td><td><code>${esc(r.domain)}</code></td><td>${r.enabled ? "" : "<span class=\"muted\">disabled</span>"}${esc((r.comment || "").replace(/^wardwire:?\s*/, ""))}</td>
        <td><button class="btn ghost small" data-rm="${esc(node)}|${esc(r.type)}|${esc(r.kind)}|${esc(r.domain)}" type="button">Remove</button></td></tr>`);
    }
    $("rl-table").innerHTML = rows.length
      ? `<thead><tr><th>Pi-hole</th><th>Action</th><th>Kind</th><th>Rule</th><th>Note</th><th></th></tr></thead><tbody>${rows.join("")}</tbody>`
      : `<tbody><tr><td class="muted">No wardwire rules yet.</td></tr></tbody>`;
    $("rl-sub").textContent = foreign ? `${fmt(foreign)} more rule(s) made by hand in Pi-hole are not shown and never changed.` : "Only rules tagged wardwire are shown.";
    for (const b of $("rl-table").querySelectorAll("[data-rm]")) b.addEventListener("click", () => remove(b.dataset.rm));
  }

  async function remove(key) {
    const [node, type, kind, domain] = key.split("|");
    if (!confirm(`Remove the ${TYPE[type] || type} rule ${domain} from ${node}?`)) return;
    const mode = kind === "exact" ? "exact" : "regex";
    try {
      const j = await api("/api/rules", { op: "remove", type, mode, value: domain, node });
      $("rl-result").textContent = resultText(j.result);
    } catch (e) { $("rl-result").textContent = e.message; }
    load();
  }

  function body() {
    return { op: "add", type: $("rl-type").value, mode: $("rl-mode").value, value: $("rl-value").value, node: $("rl-node").value,
             groups: [...$("rl-groups").selectedOptions].map((o) => o.value), note: $("rl-note").value };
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
    load();
  }

  $("rl-form").addEventListener("submit", (ev) => { ev.preventDefault(); $("rl-confirm").hidden = true; submit(body()); });
  document.addEventListener("ww:tab", (e) => { if (e.detail === "rules") load(); });
})();
