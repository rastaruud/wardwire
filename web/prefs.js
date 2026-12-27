"use strict";
// 0.23.0: per-user preferences kept on the server, the Ctrl+K / Cmd+K palette and saved views.
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const get = (k, d) => { try { const v = localStorage.getItem(k); return v === null ? d : v; } catch { return d; } };
  const put = (k, v) => { try { if (v === null) localStorage.removeItem(k); else localStorage.setItem(k, v); } catch {} };
  const api = async (body) => {
    const r = await fetch("/api/prefs", body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return r.json();
  };
  const fire = (el, type) => el && el.dispatchEvent(new Event(type, { bubbles: true }));
  let VIEWS = [], ready = false, applying = false, timer = null, changedHere = false;

  // ------------------------------------------------------------ the values in this browser
  const countries = () => { try { const a = JSON.parse(get("ww-radar-countries", "[]")); return Array.isArray(a) ? a : []; } catch { return []; } };
  const snapshot = () => ({ theme: get("ww-theme", "auto"), density: get("ww-density", "comfortable"), mapstyle: get("ww-mapstyle", "shaded"),
    palette: get("ww-palette", "red"), start: get("ww-start", "overview"), radar_live: get("ww-radar-live", "0") === "1" ? "1" : "0",
    radar_trails: get("ww-radar-trails", "1"), radar_countries: countries() });
  function density(v) { document.documentElement.dataset.density = v; put("ww-density", v); }
  function theme(v) {
    if (v === "light" || v === "dark") { document.documentElement.dataset.theme = v; put("ww-theme", v); }
    else { delete document.documentElement.dataset.theme; put("ww-theme", null); }
    dispatchEvent(new Event("ww:redraw"));
  }
  const choose = (el, v) => { if (el && v !== undefined && el.value !== v) { el.value = v; fire(el, "change"); } };
  function applyUi(ui) {
    applying = true;
    const now = snapshot();
    if (ui.theme && ui.theme !== now.theme) theme(ui.theme);
    if (ui.density) density(ui.density);
    if (ui.mapstyle && ui.mapstyle !== now.mapstyle) choose(document.querySelector(".mapstyle"), ui.mapstyle);
    if (ui.palette && ui.palette !== now.palette) choose($("palette"), ui.palette);
    if (ui.radar_trails !== undefined) choose($("rd-trails"), ui.radar_trails);
    if (ui.radar_live !== undefined && $("rd-live") && $("rd-live").checked !== (ui.radar_live === "1")) { $("rd-live").checked = ui.radar_live === "1"; fire($("rd-live"), "change"); }
    if (ui.radar_countries && window.WW.setRadarShow && ui.radar_countries.join() !== now.radar_countries.join()) window.WW.setRadarShow(ui.radar_countries);
    if (ui.start) put("ww-start", ui.start);
    applying = false;
    fill();
  }
  function fill() {
    const s = snapshot();
    for (const k of ["theme", "density", "mapstyle", "palette", "start"]) if ($("pf-" + k)) $("pf-" + k).value = s[k];
  }
  function save() {
    if (applying) return;
    changedHere = true;
    clearTimeout(timer);
    timer = setTimeout(async () => {
      if (!ready) return;
      try { await api({ key: "ui", value: snapshot() }); $("pf-msg").textContent = "Saved for your account."; }
      catch (e) { $("pf-msg").textContent = "Not saved: " + e.message; }
    }, 500);
  }
  // any control that changes one of the values, wherever it is
  const WATCH = ".mapstyle, #palette, #rd-live, #ov-live, #rd-trails, #ov-trails, #rd-scope input, #ov-scope input";
  document.addEventListener("change", (e) => {
    const t = e.target; if (!t.matches) return;
    if (t.id.startsWith("pf-")) {
      const k = t.id.slice(3);
      if (k === "theme") theme(t.value);
      else if (k === "density") density(t.value);
      else if (k === "mapstyle") choose(document.querySelector(".mapstyle"), t.value);
      else if (k === "palette") choose($("palette"), t.value);
      else put("ww-start", t.value);
      save();
    } else if (t.matches(WATCH)) { setTimeout(() => { fill(); save(); }, 0); }
  });
  $("theme").addEventListener("click", () => setTimeout(() => { fill(); save(); }, 0));

  // ------------------------------------------------------------ saved views
  const VIEW_FIELDS = { rules: ["rl-q", "rl-f-type", "rl-f-kind", "rl-f-by", "rl-f-st", "rl-size"], radar: ["rd-live", "rd-trails", "rd-filter", "rd-hide"],
    logs: ["lg-level", "lg-area", "lg-q", "lg-live"] };
  const tab = () => document.body.dataset.tab || "overview";
  const goTab = (name) => { const a = document.querySelector(`#tabs a[data-tab="${name}"]`); if (a) a.click(); else location.hash = "#" + name; };
  async function storeViews(list) {
    const r = await api({ key: "views", value: list });
    VIEWS = r.views || [];
    drawViews();
  }
  function currentView(name) {
    const fields = {};
    for (const id of VIEW_FIELDS[tab()] || []) { const el = $(id); if (el) fields[id] = el.type === "checkbox" ? el.checked : el.value; }
    return { name, tab: tab(), fields };
  }
  async function saveView(name) {
    const v = currentView(name);
    try { await storeViews(VIEWS.filter((x) => x.name.toLowerCase() !== name.toLowerCase()).concat(v)); window.WW.toast && window.WW.toast(`View saved: ${name}`); }
    catch (e) { window.WW.toast && window.WW.toast(`View not saved: ${e.message}`, "crit"); }
  }
  function openView(v) {
    goTab(v.tab);
    let tries = 0;
    const set = () => {                       // some filters get their choices only after the page has loaded
      let waiting = false;
      for (const [id, val] of Object.entries(v.fields || {})) {
        const el = $(id); if (!el) continue;
        if (el.type === "checkbox") { if (el.checked !== val) { el.checked = val; fire(el, "change"); } }
        else if (el.tagName === "SELECT" && ![...el.options].some((o) => o.value === val)) waiting = true;
        else if (el.value !== val) { el.value = val; fire(el, el.tagName === "SELECT" ? "change" : "input"); }
      }
      if (waiting && ++tries < 20) setTimeout(set, 200);
    };
    setTimeout(set, 50);
  }
  function drawViews() {
    const box = $("pf-views"); if (!box) return;
    box.innerHTML = VIEWS.length ? VIEWS.map((v, i) => `<div class="pfview"><span><b>${esc(v.name)}</b> <span class="muted small">${esc(v.tab)}</span></span><span class="inline"><button type="button" class="btn ghost small" data-view-open="${i}">Open</button><button type="button" class="btn ghost small danger" data-view-del="${i}">Delete</button></span></div>`).join("") : `<p class="muted small">No saved views yet.</p>`;
  }
  document.addEventListener("click", (e) => {
    const o = e.target.closest("[data-view-open]"), d = e.target.closest("[data-view-del]");
    if (o) openView(VIEWS[+o.dataset.viewOpen]);
    if (d) storeViews(VIEWS.filter((_, i) => i !== +d.dataset.viewDel)).catch((er) => window.WW.toast && window.WW.toast(`Not deleted: ${er.message}`, "crit"));
  });

  // ------------------------------------------------------------ Ctrl+K / Cmd+K
  const dlg = $("cmdk"), q = $("cmdk-q"), list = $("cmdk-list");
  let items = [], sel = 0;
  function commands(text) {
    const out = [];
    const ro = document.body.classList.contains("ro");
    for (const a of document.querySelectorAll("#tabs a[data-tab]")) if (!(ro && a.hasAttribute("data-admin"))) out.push({ l: a.textContent.trim(), k: "page", run: () => goTab(a.dataset.tab) });
    for (const b of document.querySelectorAll("#subtabs button")) out.push({ l: "Settings: " + b.textContent.trim(), k: "page", run: () => { goTab("settings"); setTimeout(() => b.click(), 50); } });
    for (const v of VIEWS) out.push({ l: v.name, k: "saved view", run: () => openView(v) });
    out.push({ l: "Switch light / dark", k: "command", run: () => $("theme").click() });
    if (!ro && $("rebuild")) out.push({ l: "Rebuild lists now", k: "command", run: () => { goTab("settings"); setTimeout(() => $("rebuild").click(), 100); } });
    const edit = document.querySelector('.panel:not([hidden]) [data-wl-act="edit"]');
    if (edit && edit.offsetParent) out.push({ l: "Edit layout of this page", k: "command", run: () => edit.click() });
    const words = text.toLowerCase().split(/\s+/).filter(Boolean);
    const hit = out.filter((c) => words.every((w) => (c.l + " " + c.k).toLowerCase().includes(w)));
    const t = text.trim();
    if (t) {
      if (/^[a-z0-9.:\/_-]+\.[a-z0-9.:\/_-]+$/i.test(t)) hit.unshift({ l: `Look up ${t}`, k: "lookup", run: () => { goTab("overview"); setTimeout(() => window.WW.doLookup(t), 100); } });
      hit.push({ l: `Save this view as “${t.slice(0, 40)}”`, k: "saved view", run: () => saveView(t.slice(0, 40)) });
    }
    return hit;
  }
  function draw() {
    items = commands(q.value); sel = Math.min(sel, Math.max(0, items.length - 1));
    list.innerHTML = items.map((c, i) => `<li role="option" id="cmdk-${i}" data-i="${i}" aria-selected="${i === sel}"><span>${esc(c.l)}</span><span class="muted small">${esc(c.k)}</span></li>`).join("") || `<li class="muted">Nothing found</li>`;
    const cur = $("cmdk-" + sel); if (cur) { cur.scrollIntoView({ block: "nearest" }); q.setAttribute("aria-activedescendant", cur.id); }
  }
  function open() { if (dlg.open || document.querySelector("dialog[open]")) return; q.value = ""; sel = 0; draw(); dlg.showModal(); q.focus(); }
  function run(i) { const c = items[i]; if (!c) return; dlg.close(); setTimeout(c.run, 0); }
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "k") { e.preventDefault(); if (dlg.open) dlg.close(); else open(); }
  });
  q.addEventListener("input", () => { sel = 0; draw(); });
  q.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { e.preventDefault(); sel = (sel + 1) % Math.max(1, items.length); draw(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); sel = (sel - 1 + items.length) % Math.max(1, items.length); draw(); }
    else if (e.key === "Enter") { e.preventDefault(); run(sel); }
  });
  list.addEventListener("click", (e) => { const li = e.target.closest("[data-i]"); if (li) run(+li.dataset.i); });
  dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
  $("cmdk-open").addEventListener("click", open);
  if (!/Mac|iPhone|iPad/.test(navigator.platform)) $("cmdk-open").querySelector("kbd").textContent = "Ctrl K";

  // ------------------------------------------------------------ start
  const hadHash = !!location.hash;
  density(get("ww-density", "comfortable"));
  if (!hadHash && get("ww-start", "overview") !== "overview") location.hash = "#" + get("ww-start", "overview");
  const startHash = location.hash;
  fill(); drawViews();
  (async () => {
    let p;
    try { p = await api(); } catch { return; }           // leave the server copy alone if it cannot be read
    VIEWS = p.views || [];
    drawViews();
    ready = true;
    if (p.ui && !changedHere) {
      applyUi(p.ui);
      if (!hadHash && location.hash === startHash && p.ui.start && p.ui.start !== tab()) location.hash = "#" + p.ui.start;
    } else save();                                       // first time: keep what this browser already had
  })();
})();
