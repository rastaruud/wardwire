// 0.21.2: dropdown with checkboxes (several choices), optional "All" entry and optional "new entry" box with ✓ / ✕.
(() => {
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  // opts: {items: [{v,l}] | () => [...], selected: [v], all: "All origins" (empty selection = all), allowNew: "New tag", empty: "none", onChange(array)}
  function multiDrop(host, opts) {
    let sel = new Set(opts.selected || []);
    let extra = [], q = "";
    host.classList.add("md");
    host.innerHTML = `<button type="button" class="md-btn" aria-haspopup="true" aria-expanded="false"><span class="md-sum"></span><span class="md-ar" aria-hidden="true"></span></button><div class="md-panel" hidden></div>`;
    const btn = host.querySelector(".md-btn"), panel = host.querySelector(".md-panel"), sum = host.querySelector(".md-sum");
    const items = () => { const b = typeof opts.items === "function" ? opts.items() : opts.items; const have = new Set(b.map((x) => x.v)); return b.concat(extra.filter((v) => !have.has(v)).map((v) => ({ v, l: v }))); };
    const label = () => {
      if (!sel.size) return opts.all || opts.empty || "none";
      const all = items(), names = [...sel].map((v) => (all.find((x) => x.v === v) || { l: v }).l);
      return names.length === 1 ? names[0] : names.length + " selected";
    };
    const changed = () => { sum.textContent = label(); if (opts.onChange) opts.onChange([...sel]); };
    function draw() {
      const rows = items().map((x) => `<label class="md-row"><input type="checkbox" value="${esc(x.v)}" ${sel.has(x.v) ? "checked" : ""}> ${esc(x.l)}</label>`).join("");
      const lc = q.toLowerCase();
      const rows2 = lc ? items().filter((x) => x.l.toLowerCase().includes(lc)).map((x) => `<label class="md-row"><input type="checkbox" value="${esc(x.v)}" ${sel.has(x.v) ? "checked" : ""}> ${esc(x.l)}</label>`).join("") : rows;
      panel.innerHTML = (opts.search ? `<div class="md-search"><input type="search" placeholder="Search" aria-label="Search" value="${esc(q)}"></div>` : "") + (opts.all ? `<label class="md-row md-all"><input type="checkbox" data-all ${sel.size ? "" : "checked"}> ${esc(opts.all)}</label>` : "")
        + `<div class="md-list">${rows2 || `<div class="muted small md-row">${esc(opts.noItems || "Nothing yet")}</div>`}</div>`
        + (opts.allowNew ? `<div class="md-new"><input type="text" maxlength="40" placeholder="${esc(opts.allowNew)}" aria-label="${esc(opts.allowNew)}"><button type="button" class="btn small" data-ok title="Add" aria-label="Add">✓</button><button type="button" class="btn ghost small" data-no title="Discard" aria-label="Discard">✕</button></div>` : "");
    }
    function open(o) { panel.hidden = !o; btn.setAttribute("aria-expanded", String(o)); if (o) { q = ""; draw(); const n = panel.querySelector(".md-search input"); if (n) n.focus(); } }
    btn.addEventListener("click", () => open(panel.hidden));
    panel.addEventListener("change", (e) => {
      const i = e.target;
      if (i.hasAttribute("data-all")) { sel.clear(); draw(); changed(); return; }
      if (i.checked) sel.add(i.value); else sel.delete(i.value);
      const a = panel.querySelector("[data-all]"); if (a) a.checked = !sel.size;
      changed();
    });
    function addNew() {
      const t = panel.querySelector(".md-new input"), v = t.value.trim().replace(/[,]/g, " ").slice(0, 40);
      if (!v) return;
      if (!extra.includes(v)) extra.push(v);
      sel.add(v); draw(); changed();
    }
    panel.addEventListener("click", (e) => {
      if (e.target.closest("[data-ok]")) addNew();
      else if (e.target.closest("[data-no]")) { const t = panel.querySelector(".md-new input"); t.value = ""; }
    });
    panel.addEventListener("input", (e) => {
      if (!e.target.matches(".md-search input")) return;
      q = e.target.value; const pos = e.target.selectionStart; draw();
      const n = panel.querySelector(".md-search input"); n.focus(); n.setSelectionRange(pos, pos);
    });
    panel.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.matches(".md-new input")) { e.preventDefault(); addNew(); } });
    document.addEventListener("click", (e) => { if (!e.composedPath().includes(host)) open(false); });   // composedPath: the list is re-drawn by its own buttons
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") open(false); });
    sum.textContent = label();
    return { get: () => [...sel], set: (a) => { sel = new Set(a); sum.textContent = label(); }, refresh: () => { sum.textContent = label(); } };
  }
  window.WW.multiDrop = multiDrop;
})();
