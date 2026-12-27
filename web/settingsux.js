"use strict";
// 0.22.0: feedback when something is saved (toast), "unsaved" marks per card, a sticky bar with Save / Discard,
// and a warning before leaving the Settings with unsaved changes.
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  // ------------------------------------------------------------ toasts
  const host = document.createElement("div");
  host.id = "toasts"; host.setAttribute("aria-live", "polite"); host.setAttribute("role", "status");
  document.body.appendChild(host);
  const clock = () => new Date().toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZoneName: "short" });
  function toast(text, kind) {
    const t = document.createElement("div");
    t.className = "toast " + (kind || "ok");
    t.innerHTML = `<b aria-hidden="true">${kind === "crit" ? "✕" : "✓"}</b> <span>${esc(text)}</span><span class="muted"> · ${esc(clock())}</span>`;
    host.appendChild(t);
    setTimeout(() => { t.classList.add("out"); setTimeout(() => t.remove(), 400); }, kind === "crit" ? 9000 : 4500);
  }
  window.WW.toast = toast;

  const LABEL = { "/api/settings": "Settings", "/api/settings/import": "Settings import", "/api/connections": "Connection settings", "/api/alerts": "Alert settings",
    "/api/users": "Users", "/api/sessions/revoke": "Session ended", "/api/unifi": "UniFi settings", "/api/unifi/sync": "UniFi groups updated",
    "/api/backup": "Backup settings", "/api/backup/run": "Backup", "/api/sync/settings": "Replica settings", "/api/rebuild": "Rebuild started",
    "/api/shrink/accept": "Smaller list accepted", "/api/own": "Own list" };   // /api/prefs has its own small message
  const realFetch = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const m = String((init && init.method) || (input && input.method) || "GET").toUpperCase();
    let path = "", mine = null;
    if (m !== "GET") {
      try { path = new URL(typeof input === "string" ? input : input.url, location.origin).pathname; mine = takePending(path); } catch {}
    }
    const r = await realFetch(input, init);
    if (m !== "GET") {
      try {
        markSaved(mine, r.ok);
        const lab = LABEL[path];
        if (lab) {
          if (r.ok) toast(`Saved: ${lab}`);
          else if (r.status !== 401) {
            let why = `HTTP ${r.status}`;
            try { why = (await r.clone().json()).error || why; } catch {}
            toast(`Not saved: ${why}`, "crit");
          }
        }
      } catch {}
    }
    return r;
  };

  // ------------------------------------------------------------ unsaved changes (General and Connections)
  // A field is "changed" when it differs from what the server sent (defaultValue / defaultChecked / defaultSelected).
  const SCOPE = '[data-panel="settings"] [data-subpanel="general"], [data-panel="settings"] [data-subpanel="connections"]';
  const SAVE = '[data-save-conn], #save-allow, #save-block, #al-save';
  const PATH = (btn) => (btn.matches("[data-save-conn]") ? "/api/connections" : btn.id === "al-save" ? "/api/alerts" : "/api/settings");
  const FIELDS = 'textarea, select:not([data-nodirty]), input:not([type="file"]):not([type="search"]):not([type="button"]):not([data-nodirty]):not([data-ms])';
  const isBox = (el) => el.type === "checkbox" || el.type === "radio";
  const defIndex = (el) => Math.max(0, [...el.options].findIndex((o) => o.defaultSelected));
  const val = (el) => (isBox(el) ? el.checked : el.value);
  const changed = (el) => (isBox(el) ? el.checked !== el.defaultChecked : el.tagName === "SELECT" ? el.selectedIndex !== defIndex(el) : el.value !== el.defaultValue);
  const revert = (el) => { if (isBox(el)) el.checked = el.defaultChecked; else if (el.tagName === "SELECT") el.selectedIndex = defIndex(el); else el.value = el.defaultValue; };
  const setBase = (el, v) => { if (isBox(el)) el.defaultChecked = v; else if (el.tagName === "SELECT") { for (const o of el.options) o.defaultSelected = o.value === v; } else el.defaultValue = v; };
  const key = (el) => el.dataset.conn || el.dataset.al || el.id;
  const unit = (el) => el.closest("fieldset") || el.closest("section.card") || el.closest(".card");
  const fields = (root) => [...(root || document).querySelectorAll(FIELDS)].filter((el) => el.closest(SCOPE) && key(el));
  const dirtyFields = () => fields().filter(changed);
  const dirtyUnits = () => {
    const out = new Map();
    for (const el of dirtyFields()) { const u = unit(el); if (u) out.set(u, (out.get(u) || 0) + 1); }
    return out;
  };
  // used by the pages when they load values from the server again, so that typed input is never overwritten
  window.WW.setServer = (el, v) => { const keep = el.value !== el.defaultValue && el.value !== v; el.defaultValue = v; if (!keep) el.value = v; refresh(); };
  window.WW.drafts = (root) => {
    const kept = fields(root).filter(changed).map((el) => [key(el), val(el)]);
    return () => {
      for (const [k, v] of kept) { const el = fields(root).find((x) => key(x) === k); if (el) { if (isBox(el)) el.checked = v; else el.value = v; } }
      refresh();
    };
  };
  function titleOf(u) { const h = u.querySelector("legend, h2, h3"); return h ? h.textContent.trim().slice(0, 40) : "Settings"; }
  function refresh() {
    const d = dirtyUnits();
    for (const c of document.querySelectorAll(".wl-dirty")) if (!d.has(c)) c.classList.remove("wl-dirty");
    for (const u of d.keys()) u.classList.add("wl-dirty");
    const n = [...d.values()].reduce((a, b) => a + b, 0);
    bar.hidden = !n || location.hash !== "#settings";
    if (n) bar.querySelector(".db-text").textContent = `${n} unsaved change${n === 1 ? "" : "s"} · ${[...d.keys()].map(titleOf).join(", ")}`;
  }
  const bar = document.createElement("div");
  bar.id = "dirtybar"; bar.hidden = true; bar.setAttribute("role", "region"); bar.setAttribute("aria-label", "Unsaved changes");
  bar.innerHTML = `<span class="db-text"></span><span class="db-btns"><button class="btn ghost small" type="button" data-db="discard">Discard</button><button class="btn small" type="button" data-db="save">Save</button></span>`;
  document.body.appendChild(bar);
  for (const ev of ["input", "change"]) document.addEventListener(ev, (e) => { if (e.target.matches && e.target.matches(FIELDS) && e.target.closest(SCOPE)) refresh(); });
  window.addEventListener("hashchange", () => refresh());
  // remember what was sent with each Save, so that exactly that becomes the new baseline when the server accepts it
  const pending = [];
  document.addEventListener("click", (e) => {
    const b = e.target.closest && e.target.closest(SAVE); if (!b || !b.closest(SCOPE)) return;
    const u = unit(b);
    const entry = { path: PATH(b), sent: fields(u).map((el) => [el, val(el)]) };
    pending.push(entry);
    setTimeout(() => { const i = pending.indexOf(entry); if (i >= 0) pending.splice(i, 1); }, 0);   // the Save handler sends its request right away
  }, true);
  const takePending = (path) => { const i = pending.findIndex((p) => p.path === path); return i < 0 ? null : pending.splice(i, 1)[0]; };
  function markSaved(p, ok) {
    if (p && ok) for (const [el, v] of p.sent) setBase(el, v);
    refresh();
  }
  bar.addEventListener("click", (e) => {
    const b = e.target.closest("[data-db]"); if (!b) return;
    if (b.dataset.db === "discard") { dirtyFields().forEach(revert); refresh(); toast("Changes discarded"); return; }
    for (const u of dirtyUnits().keys()) { const s = u.querySelector(SAVE); if (s) s.click(); }
  });

  // ------------------------------------------------------------ leaving with unsaved changes
  window.addEventListener("beforeunload", (e) => { if (dirtyUnits().size) { e.preventDefault(); e.returnValue = ""; } });
  document.addEventListener("click", async (e) => {
    const a = e.target.closest("#tabs a, .brand, #bell");
    if (!a || e.defaultPrevented || !dirtyUnits().size) return;
    if (location.hash !== "#settings") return;
    e.preventDefault(); e.stopImmediatePropagation();
    if (await window.WW.ask("Leave without saving?", "There are unsaved changes in Settings.", "Leave")) {
      dirtyFields().forEach(revert); refresh(); location.hash = a.getAttribute("href");
    }
  }, true);
})();
