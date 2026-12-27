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
      if (el.classList.contains("grid") && !el.id && el.children.length) {   // grids with an id are filled by script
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
      w.el.classList.toggle("wl-nr", (lay.newrow || []).includes(w.id));
      const h = lay.height && lay.height[w.id];
      if (h) w.el.style.setProperty("--wl-h", h + "px"); else w.el.style.removeProperty("--wl-h");
      w.el.classList.toggle("wl-h", !!h);
    }
    renderBar(name);
  }
  function applyAll() { for (const n of PANELS) if (W[n]) apply(n); }

  function save() {
    clearTimeout(saveT);
    saveT = setTimeout(() => api("/api/prefs", { key: "layout", value: L }).catch(() => {}), 500);
  }
  function touch(name) { L[name] = L[name] || { order: [], hidden: [], span: {} }; L[name].order = orderOf(name); L[name].newrow = L[name].newrow || []; L[name].height = L[name].height || {}; return L[name]; }

  // ---------------------------------------------------------------- edit mode
  function renderBar(name) {
    const p = W[name], bar = p.bar;
    if (editing !== name) {
      bar.innerHTML = `<button class="btn ghost tiny wl-edit-btn" type="button" data-wl-act="edit">Edit layout</button>`;
      return;
    }
    const hid = new Set((L[name] && L[name].hidden) || []);
    const hiddenW = p.widgets.filter((w) => hid.has(w.id));
    bar.innerHTML = `<span class="small"><b>Editing this page.</b> Drag the ⠿ handle, or use ◀ ▶ to move; drop on the top or bottom edge of another widget to place it above or below, on its left or right side to place it beside; resize with the ◢ grip (wider, taller) or ⅓ ½ ⅔ 1; ✕ hides a widget.</span>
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
    const g = document.createElement("div");                  // size grip: drag right/down to make the widget wider/taller
    g.className = "wl-grip"; g.title = "Drag to resize (double-click: automatic height)"; g.setAttribute("aria-hidden", "true"); g.textContent = "◢";
    t.grip = g;
    return t;
  }
  function enter(name) {
    if (editing) leave();
    editing = name;
    const p = W[name];
    p.el.classList.add("wl-editing");
    for (const w of p.widgets) {
      w.el.querySelector(":scope > .wl-tools")?.remove(); w.el.querySelector(":scope > .wl-grip")?.remove();
      const t = tools(w, name); w.el.prepend(t.grip); w.el.prepend(t);
    }
    apply(name);
  }
  function leave() {
    if (!editing) return;
    const p = W[editing];
    p.el.classList.remove("wl-editing");
    for (const w of p.widgets) { w.el.querySelector(":scope > .wl-tools")?.remove(); w.el.querySelector(":scope > .wl-grip")?.remove(); w.el.draggable = false; w.el.classList.remove("wl-drag", "wl-before", "wl-after"); }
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
  const ZONES = ["wl-before", "wl-after", "wl-above", "wl-below"];
  const clearMarks = () => document.querySelectorAll(ZONES.map((z) => "." + z).join(",")).forEach((x) => x.classList.remove(...ZONES));
  function target(e) {
    const t = e.target.closest && e.target.closest("[data-wl]");
    if (!t || t === drag || !drag || t.closest(".panel") !== drag.closest(".panel")) return null;
    const r = t.getBoundingClientRect(), fy = (e.clientY - r.top) / r.height;
    const zone = fy < 0.25 ? "above" : fy > 0.75 ? "below" : (e.clientX < r.left + r.width / 2 ? "before" : "after");
    return { t, zone };
  }
  document.addEventListener("dragover", (e) => {
    if (!drag) return;
    const d = target(e); clearMarks();
    if (!d) return;
    e.preventDefault();
    d.t.classList.add("wl-" + d.zone);
  });
  document.addEventListener("drop", (e) => {
    if (!drag) return;
    const d = target(e); clearMarks();
    if (!d) return;
    e.preventDefault();
    const name = editing, lay = touch(name), id = drag.dataset.widget, tid = d.t.dataset.widget;
    const vis = (x) => W[name].widgets.find((w) => w.id === x && !w.el.classList.contains("wc-hidden") && w.el.offsetParent);
    // widgets that share the row of the target (same top edge)
    const top = d.t.getBoundingClientRect().top;
    const row = lay.order.filter((x) => x !== id && vis(x) && Math.abs(vis(x).el.getBoundingClientRect().top - top) < 8);
    lay.order = lay.order.filter((x) => x !== id);
    lay.newrow = lay.newrow.filter((x) => x !== id);
    let at, nr = false;
    if (d.zone === "before") at = lay.order.indexOf(tid);
    else if (d.zone === "after") at = lay.order.indexOf(tid) + 1;
    else if (d.zone === "above") { at = lay.order.indexOf(row[0] || tid); nr = true; if (!lay.newrow.includes(row[0] || tid)) lay.newrow.push(row[0] || tid); }
    else { at = lay.order.indexOf(row[row.length - 1] || tid) + 1; nr = true; const nxt = lay.order[at]; if (nxt && !lay.newrow.includes(nxt)) lay.newrow.push(nxt); }
    lay.order.splice(at, 0, id);
    if (nr) lay.newrow.push(id);
    apply(name); save();
  });
  document.addEventListener("dragend", () => { if (drag) { drag.draggable = false; drag.classList.remove("wl-drag"); } drag = null; clearMarks(); });

  // ---------------------------------------------------------------- resize grip: width in columns, height in pixels
  let rs = null;
  document.addEventListener("pointerdown", (e) => {
    const g = e.target.closest && e.target.closest(".wl-grip"); if (!g || !editing) return;
    const el = g.closest("[data-wl]"), pr = el.closest(".panel").getBoundingClientRect();
    rs = { el, id: el.dataset.widget, left: el.getBoundingClientRect().left, top: el.getBoundingClientRect().top, col: pr.width / 6 };
    e.preventDefault(); try { g.setPointerCapture(e.pointerId); } catch {}
  });
  document.addEventListener("pointermove", (e) => {
    if (!rs) return;
    const lay = touch(editing);
    lay.span[rs.id] = Math.max(1, Math.min(6, Math.round((e.clientX - rs.left) / rs.col)));
    lay.height[rs.id] = Math.max(80, Math.min(2400, Math.round(e.clientY - rs.top)));
    apply(editing);
    window.dispatchEvent(new Event("resize"));              // charts and maps re-fit
  });
  const endResize = () => { if (rs) { rs = null; save(); } };
  document.addEventListener("pointerup", endResize); document.addEventListener("pointercancel", endResize);
  document.addEventListener("dblclick", (e) => {
    const g = e.target.closest && e.target.closest(".wl-grip"); if (!g || !editing) return;
    const lay = touch(editing); delete lay.height[g.closest("[data-wl]").dataset.widget]; apply(editing); save();
  });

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
