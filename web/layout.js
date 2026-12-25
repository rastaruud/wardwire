"use strict";
// 0.21.0: every page can be rearranged: move, resize, hide and add back widgets. The layout belongs to the user
// (stored on the server, /api/prefs), works on tablet and desktop; the phone layout stays as it is.
(() => {
  const PANELS = ["overview", "pihole", "radar", "feeds", "lists", "rules", "logs"];
  const SPANS = [[2, "⅓", "One third wide"], [3, "½", "Half wide"], [4, "⅔", "Two thirds wide"], [6, "1", "Full width"]];
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const W = {};             // panel -> {el, widgets: [{id,label,el,span}], defOrder: [id]}
  let L = {};               // saved layout {panel: {order, hidden, span}}
  let editing = null, saveT = null, drag = null;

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
  const slug = (t) => String(t || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40);

  // ---------------------------------------------------------------- discover the widgets of a page (once)
  function discover(name) {
    const panel = document.querySelector(`.panel[data-panel="${name}"]`);
    if (!panel) return;
    const widgets = [], used = new Set();
    const add = (el, defSpan) => {
      let id = el.dataset.widget || slug((el.querySelector("h2,h3") || {}).textContent) || `${name}-${widgets.length + 1}`;
      while (used.has(id)) id += "-2";
      used.add(id);
      el.dataset.widget = id;
      if (!el.dataset.label) el.dataset.label = ((el.querySelector("h2,h3") || {}).textContent || id).trim().slice(0, 60);
      el.dataset.wl = "1";
      widgets.push({ id, label: el.dataset.label, el, span: defSpan });
    };
    for (const el of [...panel.children]) {
      if (el.hidden || el.classList.contains("row") || el.classList.contains("subpanel") || el.classList.contains("wl-bar")) continue;
      if (el.classList.contains("grid") && el.children.length) {
        el.classList.add("wl-diss");
        const kids = [...el.children].filter((c) => !c.hidden);
        const two = el.classList.contains("two"), even = el.classList.contains("even"), three = el.classList.contains("three");
        kids.forEach((c, i) => {
          if (el.dataset.widget && !c.dataset.widget) c.dataset.widget = `${el.dataset.widget}-${i + 1}`;
          add(c, three ? (i === 0 ? 2 : 4) : two && !even ? (i === 0 ? 4 : 2) : 3);
        });
        continue;
      }
      add(el, 6);
    }
    panel.classList.add("wl");
    W[name] = { el: panel, widgets, defOrder: widgets.map((w) => w.id) };
    const bar = document.createElement("div");
    bar.className = "wl-bar";
    panel.prepend(bar);
    W[name].bar = bar;
  }

  // ---------------------------------------------------------------- apply a saved layout to the page
  function orderOf(name) {
    const p = W[name], saved = (L[name] && L[name].order) || [];
    const known = new Set(p.defOrder);
    const o = saved.filter((id) => known.has(id));
    for (const id of p.defOrder) if (!o.includes(id)) o.push(id);
    return o;
  }
  function apply(name) {
    const p = W[name]; if (!p) return;
    const lay = L[name] || {}, order = orderOf(name), hid = new Set(lay.hidden || []);
    for (const w of p.widgets) {
      w.el.style.setProperty("--wl-o", String(order.indexOf(w.id)));
      w.el.style.setProperty("--wl-s", String((lay.span && lay.span[w.id]) || w.span));
      w.el.classList.toggle("wc-hidden", hid.has(w.id));
    }
    renderBar(name);
  }
  function applyAll() { for (const n of PANELS) if (W[n]) apply(n); }

  function save() {
    clearTimeout(saveT);
    saveT = setTimeout(() => api("/api/prefs", { key: "layout", value: L }).catch(() => {}), 500);
  }
  function touch(name) { L[name] = L[name] || { order: [], hidden: [], span: {} }; L[name].order = orderOf(name); return L[name]; }

  // ---------------------------------------------------------------- edit mode
  function renderBar(name) {
    const p = W[name], bar = p.bar;
    if (editing !== name) {
      bar.innerHTML = `<button class="btn ghost tiny wl-edit-btn" type="button" data-wl-act="edit">Edit layout</button>`;
      return;
    }
    const hid = new Set((L[name] && L[name].hidden) || []);
    const hiddenW = p.widgets.filter((w) => hid.has(w.id));
    bar.innerHTML = `<span class="small"><b>Editing this page.</b> Drag the ⠿ handle, or use ◀ ▶ to move; resize with ⅓ ½ ⅔ 1; ✕ hides a widget.</span>
      <label class="small">Add widget <select data-wl-add aria-label="Add a hidden widget"><option value="">${hiddenW.length ? "Choose …" : "none hidden"}</option>${hiddenW.map((w) => `<option value="${esc(w.id)}">${esc(w.label)}</option>`).join("")}</select></label>
      <button class="btn ghost tiny" type="button" data-wl-act="reset">Reset this page</button>
      <button class="btn tiny" type="button" data-wl-act="done">Done</button>`;
  }
  function tools(w, name) {
    const t = document.createElement("div");
    t.className = "wl-tools";
    t.setAttribute("role", "toolbar");
    t.setAttribute("aria-label", `Layout of ${w.label}`);
    t.innerHTML = `<span class="wl-handle" title="Drag to move" aria-hidden="true">⠿</span>
      <button type="button" data-wl-mv="-1" title="Move earlier" aria-label="Move ${esc(w.label)} earlier">◀</button>
      <button type="button" data-wl-mv="1" title="Move later" aria-label="Move ${esc(w.label)} later">▶</button>` +
      SPANS.map(([n, ch, tip]) => `<button type="button" data-wl-span="${n}" title="${tip}" aria-label="${tip}: ${esc(w.label)}">${ch}</button>`).join("") +
      `<button type="button" data-wl-hide title="Hide this widget" aria-label="Hide ${esc(w.label)}">✕</button>`;
    return t;
  }
  function enter(name) {
    if (editing) leave();
    editing = name;
    const p = W[name];
    p.el.classList.add("wl-editing");
    for (const w of p.widgets) {
      w.el.querySelector(":scope > .wl-tools")?.remove();
      w.el.prepend(tools(w, name));
    }
    apply(name);
  }
  function leave() {
    if (!editing) return;
    const p = W[editing];
    p.el.classList.remove("wl-editing");
    for (const w of p.widgets) { w.el.querySelector(":scope > .wl-tools")?.remove(); w.el.draggable = false; w.el.classList.remove("wl-drag", "wl-before", "wl-after"); }
    const n = editing; editing = null; apply(n);
  }
  function move(name, id, dir) {
    const lay = touch(name), hid = new Set(lay.hidden), vis = lay.order.filter((x) => !hid.has(x));
    const i = vis.indexOf(id), j = i + dir;
    if (i < 0 || j < 0 || j >= vis.length) return;
    const a = lay.order.indexOf(vis[i]), b = lay.order.indexOf(vis[j]);
    [lay.order[a], lay.order[b]] = [lay.order[b], lay.order[a]];
    apply(name); save();
  }

  document.addEventListener("click", async (e) => {
    const bar = e.target.closest(".wl-bar");
    if (bar) {
      const name = bar.parentElement.dataset.panel, act = e.target.closest("[data-wl-act]");
      if (!act) return;
      if (act.dataset.wlAct === "edit") enter(name);
      else if (act.dataset.wlAct === "done") leave();
      else if (act.dataset.wlAct === "reset") {
        if (!(await window.WW.ask("Reset this page?", "Order, sizes and hidden widgets of this page return to the default layout.", "Reset"))) return;
        delete L[name]; apply(name); save();
        if (editing === name) enter(name);
      }
      return;
    }
    const w = e.target.closest("[data-wl]");
    const btn = e.target.closest(".wl-tools button");
    if (!w || !btn || editing === null) return;
    const name = editing, id = w.dataset.widget;
    if (btn.dataset.wlMv) move(name, id, +btn.dataset.wlMv);
    else if (btn.dataset.wlSpan) { const lay = touch(name); lay.span[id] = +btn.dataset.wlSpan; apply(name); save(); }
    else if ("wlHide" in btn.dataset) { const lay = touch(name); if (!lay.hidden.includes(id)) lay.hidden.push(id); apply(name); save(); }
  });
  document.addEventListener("change", (e) => {
    const sel = e.target.closest("[data-wl-add]");
    if (!sel || !sel.value || editing === null) return;
    const lay = touch(editing);
    lay.hidden = lay.hidden.filter((x) => x !== sel.value);
    apply(editing); enter(editing); save();
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && editing && !document.querySelector("dialog[open]")) leave(); });
  document.addEventListener("ww:tab", () => { if (editing) leave(); });

  // ---------------------------------------------------------------- drag and drop (mouse); ◀ ▶ work everywhere
  document.addEventListener("mousedown", (e) => {
    const h = e.target.closest(".wl-handle"); if (!h || !editing) return;
    h.closest("[data-wl]").draggable = true;
  });
  document.addEventListener("dragstart", (e) => {
    const w = e.target.closest && e.target.closest("[data-wl]");
    if (!w || !editing || !w.draggable) return;
    drag = w; w.classList.add("wl-drag");
    e.dataTransfer.effectAllowed = "move";
    try { e.dataTransfer.setData("text/plain", w.dataset.widget); } catch {}
  });
  const clearMarks = () => document.querySelectorAll(".wl-before,.wl-after").forEach((x) => x.classList.remove("wl-before", "wl-after"));
  function target(e) {
    const t = e.target.closest && e.target.closest("[data-wl]");
    if (!t || t === drag || !drag || t.closest(".panel") !== drag.closest(".panel")) return null;
    const r = t.getBoundingClientRect(), pw = t.closest(".panel").getBoundingClientRect().width;
    const horiz = r.width < pw * 0.9;
    const before = horiz ? e.clientX < r.left + r.width / 2 : e.clientY < r.top + r.height / 2;
    return { t, before };
  }
  document.addEventListener("dragover", (e) => {
    if (!drag) return;
    const d = target(e); clearMarks();
    if (!d) return;
    e.preventDefault();
    d.t.classList.add(d.before ? "wl-before" : "wl-after");
  });
  document.addEventListener("drop", (e) => {
    if (!drag) return;
    const d = target(e); clearMarks();
    if (!d) return;
    e.preventDefault();
    const name = editing, lay = touch(name), id = drag.dataset.widget;
    lay.order = lay.order.filter((x) => x !== id);
    const k = lay.order.indexOf(d.t.dataset.widget);
    lay.order.splice(d.before ? k : k + 1, 0, id);
    apply(name); save();
  });
  document.addEventListener("dragend", () => { if (drag) { drag.draggable = false; drag.classList.remove("wl-drag"); } drag = null; clearMarks(); });

  // ---------------------------------------------------------------- start
  for (const n of PANELS) discover(n);
  const legacy = () => { try { return JSON.parse(localStorage.getItem("ww-hidden") || "[]"); } catch { return []; } };
  (async () => {
    try { L = (await api("/api/prefs")).layout || {}; } catch { L = {}; }
    const old = legacy();                                      // one-time move of the old per-browser "Customize" choices
    if (old.length) {
      let changed = false;
      for (const n of PANELS) {
        if (!W[n]) continue;
        for (const w of W[n].widgets) {
          const parent = w.el.parentElement;
          const hide = old.includes(w.id) || (parent && parent.dataset && old.includes(parent.dataset.widget));
          if (hide) { const lay = touch(n); if (!lay.hidden.includes(w.id)) { lay.hidden.push(w.id); changed = true; } }
        }
      }
      try { localStorage.removeItem("ww-hidden"); } catch {}
      if (changed) save();
    }
    applyAll();
  })();
  applyAll();
  const resetAll = $("wl-reset-all");
  if (resetAll) resetAll.addEventListener("click", async () => {
    if (!(await window.WW.ask("Reset all pages?", "Every page returns to the default layout (your account only).", "Reset"))) return;
    L = {}; leave(); applyAll(); save();
  });
})();
