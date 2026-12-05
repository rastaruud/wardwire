"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = (n) => (n == null ? "–" : Number(n).toLocaleString("de-DE"));
  const CAT_LABEL = { security: "Sicherheit", ads: "Werbung/Tracking", bypass: "DoH/VPN-Umgehung", adult: "Erwachseneninhalte", smarttv: "Smart-TV", ips: "IPs" };
  const catLabel = (c) => CAT_LABEL[c] || c;

  let D = null;              // letzte data.json
  let overlapKind = "domain";
  let geoNames = null, geoTopo = null;

  // ---------- Theme & Farbrampe (blau, Magnitude)
  const DARK_RAMP = ["#0e3d7e", "#1757ac", "#257de0", "#519ced", "#84b9f3", "#b6d5f8"];   // niedrig -> hoch
  const LIGHT_RAMP = ["#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"];
  const isDark = () => {
    const t = document.documentElement.dataset.theme;
    return t ? t === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  };
  const ramp = (t) => d3.interpolateRgbBasis(isDark() ? DARK_RAMP : LIGHT_RAMP)(Math.max(0, Math.min(1, t)));
  const textOn = (t) => (isDark() ? (t > 0.62 ? "#0b0b0b" : "#efefef") : (t > 0.5 ? "#ffffff" : "#191919"));

  // ---------- Zeit
  const zone = (iso) => new Date(iso).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "long" });
  const ago = (iso) => {
    if (!iso) return "noch nie";
    const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
    if (s < 90) return "gerade eben";
    if (s < 5400) return `vor ${Math.round(s / 60)} Min.`;
    if (s < 129600) return `vor ${Math.round(s / 3600)} Std.`;
    return `vor ${Math.round(s / 86400)} Tagen`;
  };
  const countdown = (iso) => {
    const s = Math.max(0, Math.round((new Date(iso).getTime() - Date.now()) / 1000));
    const p = (n) => String(n).padStart(2, "0");
    return `${p(Math.floor(s / 3600))}:${p(Math.floor((s % 3600) / 60))}:${p(s % 60)}`;
  };

  // ---------- Tooltip (Delegation, Elemente mit data-tip)
  const tip = $("tip");
  document.addEventListener("mouseover", (e) => {
    const el = e.target.closest("[data-tip]");
    if (!el) return;
    tip.textContent = el.dataset.tip;
    tip.hidden = false;
  });
  document.addEventListener("mousemove", (e) => {
    if (tip.hidden) return;
    const w = tip.offsetWidth, h = tip.offsetHeight;
    tip.style.left = Math.min(e.clientX + 14, innerWidth - w - 8) + "px";
    tip.style.top = Math.min(e.clientY + 14, innerHeight - h - 8) + "px";
  });
  document.addEventListener("mouseout", (e) => { if (e.target.closest("[data-tip]")) tip.hidden = true; });

  // ---------- Bausteine
  function bars(el, rows, opts = {}) {
    const max = Math.max(1, ...rows.map((r) => r.n));
    el.innerHTML = rows.length
      ? rows.map((r) => `<div class="bar" data-tip="${esc(r.tip || `${r.name}: ${fmt(r.n)}`)}">
          <div class="name" title="${esc(r.name)}">${r.cc ? `<span class="cc">${esc(r.cc)}</span>` : ""}${esc(r.name)}</div>
          <div class="track"><div class="fill" style="width:${(100 * r.n / max).toFixed(1)}%"></div></div>
          <div class="n">${fmt(r.n)}</div></div>`).join("")
      : `<p class="muted small">${esc(opts.empty || "Keine Daten.")}</p>`;
  }

  function spark(vals) {
    if (!vals || vals.length < 2) return `<span class="muted small">sammelt …</span>`;
    const w = 90, h = 22, max = Math.max(...vals), min = Math.min(...vals), span = max - min || 1;
    const pts = vals.map((v, i) => `${(i * (w - 4) / (vals.length - 1) + 2).toFixed(1)},${(h - 3 - (v - min) / span * (h - 6)).toFixed(1)}`).join(" ");
    return `<svg class="spark" viewBox="0 0 ${w} ${h}" role="img" aria-label="Verlauf: ${esc(vals.join(", "))}" data-tip="Letzte ${vals.length} Builds: ${esc(vals.map(fmt).join(" → "))}"><polyline points="${pts}"/></svg>`;
  }

  const STATE = {
    ok: ["✓", "ok", "ok"], cached: ["!", "Cache", "warn"], rejected: ["!", "verworfen", "warn"],
    error: ["✕", "Fehler", "crit"], disabled: ["–", "aus", "muted"],
  };
  const stateBadge = (s) => { const [i, t, c] = STATE[s] || ["?", s, "muted"]; return `<span class="${c}"><b aria-hidden="true">${i}</b> ${esc(t)}</span>`; };

  // ---------- Renderer
  function renderHeader() {
    const p = D.problems || [];
    const st = $("status");
    if (p.length) {
      st.className = "chip warn";
      st.innerHTML = `<b aria-hidden="true">!</b> ${p.length} ${p.length === 1 ? "Problem" : "Probleme"}`;
      st.title = p.join("\n");
    } else {
      st.className = "chip ok";
      st.innerHTML = `<b aria-hidden="true">✓</b> Alle Feeds aktuell`;
      st.title = "";
    }
    tickBuildInfo();
  }
  function tickBuildInfo() {
    if (!D || !D.generated) return;
    $("buildinfo").textContent = `Letzter Build ${zone(D.generated)} · nächster in ${countdown(D.next_build)}`;
  }

  function renderKpis() {
    const g = D.geo.available, t = D.totals;
    const k = [
      [fmt(t.ip_indicators), "IP-Einträge gesperrt"],
      [fmt(t.domains), "Domains gesperrt"],
      [g ? fmt(t.countries) : "–", g ? "Länder" : "Länder (keine Geo-Datenbank)"],
      [g ? fmt(t.networks) : "–", g ? "Hosting-Netze" : "Hosting-Netze (keine Geo-Datenbank)"],
    ];
    $("kpis").innerHTML = k.map(([v, l]) => `<div class="kpi"><div class="v">${v}</div><div class="l">${esc(l)}</div></div>`).join("");
  }

  async function ensureGeoAssets() {
    if (geoNames) return;
    const [c, t] = await Promise.all([
      fetch("/static/vendor/countries.json").then((r) => r.json()),
      fetch("/static/vendor/countries-110m.json").then((r) => r.json()),
    ]);
    geoNames = c; geoTopo = t;
  }

  async function renderMap() {
    const cs = D.ips.countries, total = D.ips.blocked;
    const top = cs[0];
    $("maptitle").textContent = D.geo.available && top
      ? `${fmt(total)} gesperrte IPs in ${cs.length} Ländern` : "Wo gesperrte IPs gehostet sind";
    $("mapsub").textContent = D.geo.available && top
      ? `Am meisten: ${(geoNames && geoNames.names[top.cc]) || top.cc} mit ${fmt(top.count)}.`
      : "Geo-Datenbank fehlt. Der Builder lädt DB-IP Lite beim nächsten Lauf mit Internetzugang nach.";
    if (!D.geo.available) { $("map").innerHTML = ""; $("maplegend").innerHTML = ""; renderCountries([]); return; }
    await ensureGeoAssets();
    const byNum = {};
    for (const c of cs) { const n = geoNames.numeric[c.cc]; if (n != null) byNum[n] = c; }
    const alpha = Object.fromEntries(Object.entries(geoNames.numeric).map(([a, n]) => [n, a]));
    const feats = topojson.feature(geoTopo, geoTopo.objects.countries).features.filter((f) => +f.id !== 10);
    const proj = d3.geoNaturalEarth1().fitExtent([[2, 2], [958, 478]], { type: "Sphere" });
    const path = d3.geoPath(proj);
    const max = Math.max(1, ...cs.map((c) => c.count));
    $("map").innerHTML = `<svg viewBox="0 0 960 480" role="img" aria-label="Weltkarte der gesperrten IPs nach Land">${
      feats.map((f) => {
        const c = byNum[+f.id];
        const name = (geoNames.names[alpha[+f.id]]) || (f.properties && f.properties.name) || "";
        if (!c) return `<path d="${path(f)}" fill="var(--nodata)"/>`;
        return `<path class="has" d="${path(f)}" fill="${ramp(Math.sqrt(c.count / max))}" data-tip="${esc(name)}: ${fmt(c.count)} gesperrte IPs"/>`;
      }).join("")}</svg>`;
    const stops = Array.from({ length: 6 }, (_, i) => ramp(i / 5)).join(",");
    $("maplegend").innerHTML = `<span>weniger</span><span class="grad" style="background:linear-gradient(90deg,${stops})"></span><span>mehr (bis ${fmt(max)})</span>`;
    renderCountries(cs);
  }

  function renderCountries(cs) {
    bars($("countries"), cs.slice(0, 10).map((c) => ({
      name: (geoNames && geoNames.names[c.cc]) || c.cc, cc: c.cc, n: c.count,
    })), { empty: "Ohne Geo-Datenbank nicht verfügbar." });
  }

  function renderCorro() {
    const mk = (title, o) => {
      const keys = [["1", "1 Feed"], ["2", "2 Feeds"], ["3", "3 Feeds"], ["4", "4 oder mehr"]];
      const tot = keys.reduce((a, [k]) => a + (o[k] || 0), 0) || 1;
      const seg = keys.map(([k, l], i) => ({ k, l, n: o[k] || 0, c: ramp(0.2 + i * 0.27) }));
      return `<div style="margin-bottom:14px"><div><b>${title}</b></div>
        <div class="stack" role="img" aria-label="${esc(title)}: ${seg.map((s) => s.l + " " + s.n).join(", ")}">${
          seg.filter((s) => s.n).map((s) => `<div style="flex:${s.n};background:${s.c}" data-tip="${esc(s.l)}: ${fmt(s.n)} (${(100 * s.n / tot).toFixed(1)} %)"></div>`).join("")}</div>
        <div class="keys">${seg.map((s) => `<div class="k"><span><span class="sw" style="background:${s.c}"></span>${esc(s.l)}</span><span>${fmt(s.n)}</span></div>`).join("")}</div></div>`;
    };
    const multi = (o) => { const t = ["1", "2", "3", "4"].reduce((a, k) => a + (o[k] || 0), 0); return t ? Math.round(100 * (t - (o["1"] || 0)) / t) : 0; };
    $("corro").innerHTML = mk("IP-Einträge", D.ips.corroboration) + mk("Domains", D.domains.corroboration) +
      `<p class="muted small">${multi(D.ips.corroboration)} % der IPs und ${multi(D.domains.corroboration)} % der Domains stehen in mehr als einem Feed. Mit <code>min_score</code> in der feeds.yaml lässt sich die Sperre darauf einschränken.</p>`;
  }

  function renderOverlap() {
    $("ov-domain").setAttribute("aria-pressed", overlapKind === "domain");
    $("ov-ip").setAttribute("aria-pressed", overlapKind === "ip");
    const o = D.overlap[overlapKind];
    if (!o.feeds.length) { $("overlap").innerHTML = `<p class="muted small">Keine Daten.</p>`; return; }
    const head = o.feeds.map((f) => `<th class="col">${esc(f)}</th>`).join("");
    const rows = o.feeds.map((a, i) => `<tr><th class="row">${esc(a)}</th>${o.matrix[i].map((v, j) => {
      if (v == null) return `<td class="cell muted">·</td>`;
      const t = Math.sqrt(v / 100);
      const txt = v >= 1 ? Math.round(v) : v >= 0.05 ? "<1" : "";
      return `<td class="cell" style="background:${ramp(t)};color:${textOn(t)}" data-tip="${esc(`${v} % der Einträge von ${a} stehen auch in ${o.feeds[j]}`)}">${txt}</td>`;
    }).join("")}</tr>`).join("");
    $("overlap").innerHTML = `<table class="ov"><thead><tr><th></th>${head}</tr></thead><tbody>${rows}</tbody></table>`;
  }

  function renderAsnTld() {
    bars($("asns"), D.ips.asns.map((a) => ({ name: `AS${a.asn} ${a.org || ""}`, cc: a.cc, n: a.count })),
      { empty: "Ohne Geo-/ASN-Datenbank nicht verfügbar." });
    bars($("tlds"), D.domains.tlds.map((t) => ({ name: "." + t.tld, n: t.count })));
  }

  function renderFeeds() {
    const rows = D.feeds.map((f) => `<tr>
      <td><b>${esc(f.name)}</b>${f.detail ? `<div class="det">${esc(f.detail)}</div>` : ""}</td>
      <td>${esc(f.kind.replace("allow_", "allow "))}${f.kind === "domain" ? ` · ${esc(catLabel(f.category))}` : ""}</td>
      <td>${stateBadge(f.state)}</td>
      <td class="num">${f.enabled ? fmt(f.entries) : "–"}</td>
      <td class="num">${f.kind.startsWith("allow_") ? "–" : f.weight}</td>
      <td>${f.enabled ? spark(f.trend) : ""}</td></tr>`).join("");
    $("feeds").innerHTML = `<thead><tr><th>Feed</th><th>Art</th><th>Status</th><th class="num">Einträge</th><th class="num">Gewicht</th><th>Verlauf</th></tr></thead><tbody>${rows}</tbody>`;
  }

  function renderDelivery() {
    const clients = D.clients || {}, fetches = D.fetches || {};
    $("delivery").innerHTML = D.files.map((f) => {
      const url = `${location.origin}/lists/${f.file}`;
      const fe = Object.entries(fetches[f.file] || {}).map(([ip, v]) =>
        `<div>${esc(clients[ip] || ip)}: ${esc(ago(v.last))} <span class="muted">(${v.status === 304 ? "unverändert" : "geladen"})</span></div>`).join("");
      const flag = f.held ? `<span class="warn"><b aria-hidden="true">!</b> gehalten</span>` : f.changed ? `<span class="ok"><b aria-hidden="true">✓</b> aktualisiert</span>` : `<span class="muted">unverändert</span>`;
      return `<div class="file"><div class="head"><span><b>${esc(f.file)}</b> <span class="muted">· ${fmt(f.entries)} Einträge · ${(f.bytes / 1024).toFixed(0)} KB</span></span>${flag}</div>
        <div class="small muted">${esc(f.desc)}</div>
        <div class="small"><code>${esc(url)}</code> <button class="btn ghost small" data-copy="${esc(url)}">Kopieren</button></div>
        <div class="fetches">${fe || "Noch von niemandem abgeholt."}</div></div>`;
    }).join("");
  }

  function renderChanges() {
    const rows = D.files.filter((f) => f.changed || f.held).map((f) => {
      const li = (a) => a.map((x) => `<li><code>${esc(x)}</code></li>`).join("");
      return `<div class="file"><div class="head"><b>${esc(f.file)}</b>
        <span><span class="up">+${fmt(f.added)}</span> · <span class="down">−${fmt(f.removed)}</span></span></div>
        ${f.held ? `<div class="warn small"><b aria-hidden="true">!</b> Neue Liste hätte nur ${fmt(f.computed)} Einträge, alte Version bleibt aktiv.</div>` : ""}
        ${f.added ? `<details><summary>Neu (${Math.min(50, f.added)} von ${fmt(f.added)})</summary><ul>${li(f.added_sample)}</ul></details>` : ""}
        ${f.removed ? `<details><summary>Entfernt (${Math.min(50, f.removed)} von ${fmt(f.removed)})</summary><ul>${li(f.removed_sample)}</ul></details>` : ""}</div>`;
    });
    $("changes").innerHTML = rows.length ? rows.join("") : `<p class="muted small">Seit dem letzten Build hat sich nichts geändert.</p>`;
  }

  function renderExamples() {
    const pick = (re) => { for (const f of D.files) { const s = (f.added_sample || []).find((x) => re.test(x)); if (s) return s; } return null; };
    const ex = [pick(/[a-z]/i), pick(/^\d+\.\d+\.\d+\.\d+/)].filter(Boolean);
    $("examples").innerHTML = ex.length ? "Beispiele aus den letzten Änderungen: " + ex.map((e) => `<a data-ex="${esc(e)}">${esc(e)}</a>`).join("") : "";
  }

  function renderFooter() {
    $("geoattr").innerHTML = D.geo.available ? `<a href="https://db-ip.com" rel="noopener">IP Geolocation by DB-IP</a> (CC BY 4.0)` : "";
  }

  // ---------- Lookup
  const VERDICT = {
    blocked: ["✕", "gesperrt", "crit"], allowlisted: ["✓", "nicht gesperrt (Allowlist)", "ok"],
    below_min: ["!", "gelistet, aber unter dem Mindest-Score – nicht gesperrt", "warn"],
    parent_listed: ["!", "nur eine Elterndomain ist gelistet", "warn"],
    not_listed: ["–", "nicht gelistet", "muted"], not_public: ["–", "private/nicht öffentliche Adresse – wird nie gesperrt", "muted"],
  };
  async function doLookup(q) {
    const out = $("lookupresult");
    out.innerHTML = `<span class="muted">Suche …</span>`;
    let r;
    try { r = await (await fetch("/api/lookup?q=" + encodeURIComponent(q))).json(); }
    catch { out.innerHTML = `<span class="crit"><b>✕</b> Abfrage fehlgeschlagen</span>`; return; }
    if (r.error) { out.innerHTML = `<span class="warn"><b>!</b> ${esc(r.error)}</span>`; return; }
    const [i, t, c] = VERDICT[r.verdict] || ["?", r.verdict, "muted"];
    let h = `<div class="verdict ${c}"><span aria-hidden="true">${i}</span><span><code>${esc(r.query)}</code> ${esc(t)}</span></div>`;
    if (r.type === "ip" && r.geo && (r.geo.cc || r.geo.asn)) {
      h += `<p class="small muted">Standort: ${esc((geoNames && geoNames.names[r.geo.cc]) || r.geo.cc || "?")} · Netz: ${r.geo.asn ? "AS" + esc(r.geo.asn) : "?"} ${esc(r.geo.org || "")}</p>`;
    }
    const m = r.matches || [];
    if (m.length) {
      h += `<div class="scroll"><table><thead><tr><th>Eintrag</th><th>Kategorie</th><th class="num">Score</th><th>Genannt von</th><th>Status</th></tr></thead><tbody>${m.map((x) => {
        const val = x.value || x.network;
        const st = { blocked: "gesperrt", allowlisted: "Allowlist: " + (x.note || ""), below_min: "unter Mindest-Score" }[x.status] || x.status;
        return `<tr><td><code>${esc(val)}</code>${x.exact === false ? ` <span class="muted small">(Elterndomain)</span>` : ""}</td>
          <td>${esc(x.category ? catLabel(x.category) : "IPs")}</td><td class="num">${x.score}</td>
          <td>${x.feeds.map((f) => `<span class="tag">${esc(f)}</span>`).join("")}</td><td>${esc(st)}</td></tr>`;
      }).join("")}</tbody></table></div>`;
    }
    if ((r.allow || []).length) h += `<p class="small muted">Allowlist: ${r.allow.map((a) => esc(a.value || a.network) + " (" + esc(a.source) + ")").join(", ")}</p>`;
    if (r.truncated) h += `<p class="small muted">Es gibt mehr Treffer, die ersten 50 werden angezeigt.</p>`;
    out.innerHTML = h;
  }
  $("lookupform").addEventListener("submit", (e) => { e.preventDefault(); const q = $("q").value.trim(); if (q) doLookup(q); });
  $("examples").addEventListener("click", (e) => { const a = e.target.closest("[data-ex]"); if (a) { $("q").value = a.dataset.ex; doLookup(a.dataset.ex); } });
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-copy]");
    if (!b) return;
    const done = () => { const o = b.textContent; b.textContent = "Kopiert"; setTimeout(() => (b.textContent = o), 1200); };
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(b.dataset.copy).then(done, () => {});
    else { const ta = document.createElement("textarea"); ta.value = b.dataset.copy; document.body.appendChild(ta); ta.select(); try { document.execCommand("copy"); done(); } catch {} ta.remove(); }
  });

  // ---------- Steuerung
  for (const k of ["domain", "ip"]) $("ov-" + k).addEventListener("click", () => { overlapKind = k; if (D) renderOverlap(); });
  $("theme").addEventListener("click", () => {
    const next = isDark() ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("ww-theme", next); } catch {}
    if (D) renderAll();
  });
  try { const t = localStorage.getItem("ww-theme"); if (t) document.documentElement.dataset.theme = t; } catch {}
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => D && renderAll());

  async function renderAll() {
    renderHeader(); renderKpis(); renderCorro(); renderOverlap(); renderAsnTld();
    renderFeeds(); renderDelivery(); renderChanges(); renderExamples(); renderFooter();
    try { await renderMap(); } catch (e) { $("map").innerHTML = `<p class="muted small">Karte nicht ladbar: ${esc(e.message)}</p>`; }
  }

  async function load() {
    try {
      const d = await (await fetch("/data.json", { cache: "no-store" })).json();
      if (d.error) { $("status").className = "chip warn"; $("status").textContent = d.error; return; }
      const first = !D;
      D = d;
      if (first) await ensureGeoAssets().catch(() => {});
      await renderAll();
    } catch (e) {
      console.error("Dashboard-Fehler:", e);
      $("status").className = "chip crit"; $("status").innerHTML = `<b>✕</b> Fehler beim Laden/Anzeigen`;
    }
  }
  load();
  setInterval(load, 60000);
  setInterval(tickBuildInfo, 1000);
})();
