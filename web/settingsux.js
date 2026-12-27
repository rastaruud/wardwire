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
  const clock = () => new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", timeZoneName: "short" });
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
    "/api/shrink/accept": "Smaller list accepted", "/api/own": "Own list" };
  const realFetch = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const r = await realFetch(input, init);
    try {
      const m = String((init && init.method) || (input && input.method) || "GET").toUpperCase();
      if (m !== "GET") {
        const path = new URL(typeof input === "string" ? input : input.url, location.origin).pathname;
        const lab = LABEL[path];
        if (lab) {
          if (r.ok) { toast(`Saved: ${lab}`); markSaved(); }
          else if (r.status !== 401) toast(`Not saved: ${lab} (HTTP ${r.status})`, "crit");
        }
      }
    } catch {}
    return r;
  };

  // ------------------------------------------------------------ unsaved changes (General and Connections)
  const SCOPE = '[data-panel="settings"] [data-subpanel="general"], [data-panel="settings"] [data-subpanel="connections"]';
  const SAVE = '[data-save-conn], #save-allow, #save-block, #al-save';
  const field = (el) => el && el.matches && el.matches("textarea, select, input") && !el.matches('[type="file"], [type="search"], [type="button"], [data-nodirty], [data-ms]') && el.closest(SCOPE);
  const val = (el) => (el.type === "checkbox" || el.type === "radio" ? String(el.checked) : el.value);
  const unit = (el) => el.closest("fieldset") || el.closest("section.card") || el.closest(".card");
  let lastUnit = null;
  const snap = (e) => { const el = field(e.target); if (el && el.dataset.orig === undefined) el.dataset.orig = val(el); };
  document.addEventListener("focusin", snap, true);
  document.addEventListener("pointerdown", snap, true);
  document.addEventListener("keydown", snap, true);
  const dirtyUnits = () => {
    const out = new Map();
    for (const el of document.querySelectorAll("[data-orig]")) {
      if (!el.isConnected || val(el) === el.dataset.orig) continue;
      const u = unit(el); if (u) out.set(u, (out.get(u) || 0) + 1);
    }
    return out;
  };
  function titleOf(u) { const h = u.querySelector("legend, h2, h3"); return h ? h.textContent.trim().slice(0, 40) : "Settings"; }
  function refresh() {
    const d = dirtyUnits();
    for (const c of document.querySelectorAll(".wl-dirty")) if (!d.has(c)) c.classList.remove("wl-dirty");
    for (const u of d.keys()) u.classList.add("wl-dirty");
    const bar = $("dirtybar");
    if (!d.size) { bar.hidden = true; return; }
    const n = [...d.values()].reduce((a, b) => a + b, 0);
    bar.hidden = false;
    bar.querySelector(".db-text").textContent = `${n} unsaved change${n === 1 ? "" : "s"} · ${[...d.keys()].map(titleOf).join(", ")}`;
  }
  const bar = document.createElement("div");
  bar.id = "dirtybar"; bar.hidden = true; bar.setAttribute("role", "region"); bar.setAttribute("aria-label", "Unsaved changes");
  bar.innerHTML = `<span class="db-text"></span><span class="db-btns"><button class="btn ghost small" type="button" data-db="discard">Discard</button><button class="btn small" type="button" data-db="save">Save</button></span>`;
  document.body.appendChild(bar);
  for (const ev of ["input", "change"]) document.addEventListener(ev, (e) => { if (field(e.target)) refresh(); });
  document.addEventListener("click", (e) => { const u = e.target.closest(".card, fieldset"); if (u && e.target.closest(SAVE)) lastUnit = unit(e.target); });
  function markSaved() {                      // the unit whose Save button was pressed is now the new baseline
    const u = lastUnit; lastUnit = null;
    if (u) for (const el of u.querySelectorAll("[data-orig]")) el.dataset.orig = val(el);
    setTimeout(refresh, 300);                 // forms are re-rendered after a save
  }
  bar.addEventListener("click", (e) => {
    const b = e.target.closest("[data-db]"); if (!b) return;
    const d = dirtyUnits();
    if (b.dataset.db === "discard") {
      for (const el of document.querySelectorAll("[data-orig]")) { if (val(el) === el.dataset.orig) continue; if (el.type === "checkbox" || el.type === "radio") el.checked = el.dataset.orig === "true"; else el.value = el.dataset.orig; }
      refresh(); toast("Changes discarded");
    } else {
      for (const u of d.keys()) { const s = u.querySelector(SAVE); if (s) { lastUnit = u; s.click(); } }
    }
  });

  // ------------------------------------------------------------ leaving with unsaved changes
  window.addEventListener("beforeunload", (e) => { if (dirtyUnits().size) { e.preventDefault(); e.returnValue = ""; } });
  document.addEventListener("click", async (e) => {
    const a = e.target.closest("#tabs a, .brand, #bell");
    if (!a || e.defaultPrevented || !dirtyUnits().size) return;
    if (location.hash !== "#settings") return;
    e.preventDefault(); e.stopImmediatePropagation();
    if (await window.WW.ask("Leave without saving?", "There are unsaved changes in Settings.", "Leave")) {
      for (const el of document.querySelectorAll("[data-orig]")) delete el.dataset.orig;
      refresh(); location.hash = a.getAttribute("href");
    }
  }, true);
})();
