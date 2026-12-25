"use strict";
// 0.20.0: editor for own block lists (overlay; the shipped file stays as it is)
(() => {
  const { $, esc, fmt } = window.WW;
  const card = $("ol-card");
  if (!card) return;
  const isAdmin = () => !document.body.classList.contains("ro");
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
  let V = null, cur = fetchSel();
  function fetchSel() { try { return localStorage.getItem("ww-own-list") || ""; } catch { return ""; } }
  const res = (h) => { $("ol-res").innerHTML = h; };
  const list = () => (V && V.lists.find((l) => l.category === cur)) || null;

  async function load() {
    if (!isAdmin()) return;
    try { V = await api("/api/own"); } catch (e) { res(`<span class="crit">${esc(e.message)}</span>`); return; }
    if (!list()) cur = V.lists.length ? V.lists[0].category : "";
    $("ol-sel").innerHTML = V.lists.map((l) => `<option value="${esc(l.category)}" ${l.category === cur ? "selected" : ""}>${esc(l.category)} (${fmt(l.active)})</option>`).join("");
    render();
  }
  function render() {
    const l = list();
    $("ol-reset").hidden = !(l && l.shipped && l.edited);
    $("ol-dellist").hidden = !(l && !l.shipped);
    if (!l) { $("ol-head").textContent = "No own list yet. Create one with New list."; $("ol-table").innerHTML = ""; return; }
    const own = l.entries.filter((e) => e.src === "own").length, off = l.entries.filter((e) => !e.on).length;
    $("ol-head").innerHTML = `Publishes <code>${esc(l.file)}</code> · ${fmt(l.active)} active of ${fmt(l.entries.length)} entries · ${fmt(own)} yours · ${fmt(off)} switched off` +
      (l.bad.length ? ` · <span class="warn"><b aria-hidden="true">!</b> ${l.bad.length} unusable line(s) in the file are ignored, e.g. <code>${esc(l.bad[0])}</code></span>` : "") +
      (l.shipped ? "" : " · created here, no file");
    const q = $("ol-q").value.trim().toLowerCase(), f = $("ol-show").value;
    const rows = l.entries.filter((e) => (!q || e.entry.includes(q)) && (!f || (f === "off" ? !e.on : e.src === f)));
    $("ol-table").innerHTML = `<table class="rltable"><thead><tr><th>Entry</th><th>Source</th><th>Active</th><th></th></tr></thead><tbody>` +
      rows.slice(0, 500).map((e) => `<tr class="${e.on ? "" : "off"}"><td><code>${esc(e.entry)}</code>${e.dup ? ' <span class="tag">also in file</span>' : ""}</td>
        <td><span class="tag">${e.src === "own" ? "yours" : "shipped"}</span></td>
        <td><label class="alrow"><input type="checkbox" data-ol-on="${esc(e.entry)}" ${e.on ? "checked" : ""} aria-label="Active: ${esc(e.entry)}"></label></td>
        <td class="ol-act">${e.src === "own" ? `<button class="btn ghost tiny danger" data-ol-del="${esc(e.entry)}" type="button">Delete</button>` : ""}</td></tr>`).join("") +
      `</tbody></table>` + (rows.length > 500 ? `<p class="muted small">Showing 500 of ${fmt(rows.length)}; use the filter.</p>` : rows.length ? "" : `<p class="muted small">Nothing matches.</p>`);
  }
  async function op(o, extra = {}) {
    try {
      const j = await api("/api/own", { op: o, category: cur, rebuild: !extra.check_only, ...extra });
      return j;
    } catch (e) { res(`<span class="crit"><b aria-hidden="true">✕</b> ${esc(e.message)}</span>`); return null; }
  }
  const summary = (j) => `${j.new.length} new` + (j.duplicate.length ? `, ${j.duplicate.length} already there` : "") +
    (j.bad.length ? `, <span class="crit">${j.bad.length} unusable: <code>${esc(j.bad.slice(0, 3).join(" | "))}</code></span>` : "");
  $("ol-sel").addEventListener("change", (e) => { cur = e.target.value; try { localStorage.setItem("ww-own-list", cur); } catch {} res(""); render(); });
  $("ol-q").addEventListener("input", render);
  $("ol-show").addEventListener("change", render);
  $("ol-check").addEventListener("click", async () => {
    const j = await op("add", { text: $("ol-text").value, check_only: true });
    if (j) res(summary(j));
  });
  $("ol-add").addEventListener("click", async () => {
    if (!cur) { res("Create a list first."); return; }
    const chk = await op("add", { text: $("ol-text").value, check_only: true });
    if (!chk) return;
    if (!chk.new.length) { res(`Nothing to add: ${summary(chk)}`); return; }
    const j = await op("add", { text: $("ol-text").value });
    if (j) { $("ol-text").value = ""; res(`<span class="ok"><b aria-hidden="true">✓</b> Saved: ${summary(j)}. Rebuild started.</span>`); await load(); }
  });
  $("ol-new").addEventListener("click", () => { $("ol-nname").value = ""; $("ol-nerr").textContent = ""; $("ol-newdlg").showModal(); $("ol-nname").focus(); });
  $("ol-ncancel").addEventListener("click", () => $("ol-newdlg").close());
  $("ol-nform").addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = $("ol-nname").value.trim().toLowerCase();
    if (!/^[a-z0-9][a-z0-9-]{0,30}$/.test(name)) { $("ol-nerr").textContent = "Use letters, digits and dashes (1-31 characters)."; return; }
    const keep = cur; cur = name;
    const j = await op("create", { rebuild: false });
    if (!j) { cur = keep; $("ol-nerr").textContent = $("ol-res").textContent; return; }
    $("ol-newdlg").close();
    try { localStorage.setItem("ww-own-list", cur); } catch {}
    res(`<span class="ok"><b aria-hidden="true">✓</b> List ${esc(name)} created.</span>`); await load();
  });
  $("ol-reset").addEventListener("click", async () => {
    if (!(await window.WW.ask("Reset to shipped?", `All your additions and switched-off entries of "${cur}" are removed.`, "Reset"))) return;
    if (await op("reset")) { res(`<span class="ok"><b aria-hidden="true">✓</b> Reset. Rebuild started.</span>`); await load(); }
  });
  $("ol-dellist").addEventListener("click", async () => {
    if (!(await window.WW.ask("Delete this list?", `"${cur}" and all its entries are removed.`, "Delete"))) return;
    if (await op("delete_list")) { cur = ""; res(`<span class="ok"><b aria-hidden="true">✓</b> List deleted. Rebuild started.</span>`); await load(); }
  });
  $("ol-table").addEventListener("change", async (e) => {
    const c = e.target.closest("[data-ol-on]"); if (!c) return;
    if (await op("toggle", { entry: c.dataset.olOn, on: c.checked })) res(`<span class="ok"><b aria-hidden="true">✓</b> Saved. Rebuild started.</span>`);
    await load();
  });
  $("ol-table").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-ol-del]"); if (!b) return;
    if (!(await window.WW.ask("Delete this entry?", b.dataset.olDel, "Delete"))) return;
    if (await op("delete", { entry: b.dataset.olDel })) { res(`<span class="ok"><b aria-hidden="true">✓</b> Deleted. Rebuild started.</span>`); await load(); }
  });
  document.addEventListener("ww:tab", (e) => { if (e.detail === "feeds") load(); });
  if (location.hash === "#feeds") load();
})();
