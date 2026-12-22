"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = (n) => (n == null ? "–" : Number(n).toLocaleString("en-GB"));
  const CAT_LABEL = { security: "Security", ads: "Ads/tracking", bypass: "DoH/VPN bypass", adult: "Adult content", smarttv: "Smart TV", ips: "IPs" };
  const catLabel = (c) => CAT_LABEL[c] || c;

  let D = null;              // latest data.json
  let overlapKind = "domain";
  let geoNames = null, geoTopo = null;

  // ---------- Theme and colour ramps (single hue, low -> high; the dark set gets brighter with magnitude)
  const RAMPS = {
    red:   { dark: ["#5e3331", "#8c4743", "#bd5f59", "#e07f78", "#f6a8a2"], light: ["#f6dad8", "#e7a7a2", "#cf6f69", "#a8423f", "#6e2220"] },
    amber: { dark: ["#54421f", "#82642a", "#b58a38", "#dbaa4d", "#f3cf86"], light: ["#f7e6c4", "#ebc87c", "#cf9d3a", "#9a6b12", "#5e3f06"] },
    teal:  { dark: ["#1f4742", "#2d6b63", "#3f9487", "#63b8aa", "#97dacd"], light: ["#cfece6", "#8dcfc3", "#4fa79a", "#2f7f72", "#164b43"] },
    blue:  { dark: ["#243a55", "#365a85", "#4d80b8", "#79a6d6", "#abcbec"], light: ["#d6e5f6", "#9dc0e6", "#6598cd", "#3d6fa5", "#1f4470"] },
  };
  let paletteName = "red";
  try { const p = localStorage.getItem("ww-palette"); if (p && RAMPS[p]) paletteName = p; } catch {}
  const isDark = () => {
    const t = document.documentElement.dataset.theme;
    return t ? t === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  };
  const ramp = (t) => d3.interpolateRgbBasis(RAMPS[paletteName][isDark() ? "dark" : "light"])(Math.max(0, Math.min(1, t)));
  const textOn = (t) => (isDark() ? (t > 0.45 ? "#1a1b1e" : "#e4e5e7") : (t > 0.55 ? "#ffffff" : "#1d1e20"));

  // ---------- Time
  const zone = (iso) => new Date(iso).toLocaleString("en-GB", { dateStyle: "short", timeStyle: "long" });
  const ago = (iso) => {
    if (!iso) return "never";
    const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
    if (s < 90) return "just now";
    if (s < 5400) return `${Math.round(s / 60)} min ago`;
    if (s < 129600) return `${Math.round(s / 3600)} h ago`;
    return `${Math.round(s / 86400)} days ago`;
  };
  const countdown = (iso) => {
    const s = Math.max(0, Math.round((new Date(iso).getTime() - Date.now()) / 1000));
    const p = (n) => String(n).padStart(2, "0");
    return `${p(Math.floor(s / 3600))}:${p(Math.floor((s % 3600) / 60))}:${p(s % 60)}`;
  };

  // ---------- Tooltip (delegated, elements with data-tip)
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

  // ---------- Building blocks
  function bars(el, rows, opts = {}) {
    const max = Math.max(1, ...rows.map((r) => r.n));
    el.innerHTML = rows.length
      ? rows.map((r) => `<div class="bar" data-tip="${esc(r.tip || `${r.name}: ${fmt(r.n)}`)}">
          <div class="name" title="${esc(r.name)}">${r.cc ? `<span class="cc">${esc(r.cc)}</span>` : ""}${esc(r.name)}</div>
          <div class="track"><div class="fill" style="width:${(100 * r.n / max).toFixed(1)}%"></div></div>
          <div class="n">${fmt(r.n)}</div></div>`).join("")
      : `<p class="muted small">${esc(opts.empty || "No data.")}</p>`;
  }

  function spark(vals) {
    if (!vals || vals.length < 2) return `<span class="muted small">collecting …</span>`;
    const w = 90, h = 22, max = Math.max(...vals), min = Math.min(...vals), span = max - min || 1;
    const pts = vals.map((v, i) => `${(i * (w - 4) / (vals.length - 1) + 2).toFixed(1)},${(h - 3 - (v - min) / span * (h - 6)).toFixed(1)}`).join(" ");
    return `<svg class="spark" viewBox="0 0 ${w} ${h}" role="img" aria-label="Trend: ${esc(vals.join(", "))}" data-tip="Last ${vals.length} builds: ${esc(vals.map(fmt).join(" → "))}"><polyline points="${pts}"/></svg>`;
  }

  const STATE = {
    ok: ["✓", "ok", "ok"], cached: ["!", "Cache", "warn"], rejected: ["!", "rejected", "warn"],
    error: ["✕", "error", "crit"], quarantined: ["!", "quarantined", "warn"], disabled: ["–", "off", "muted"],
  };
  const stateBadge = (s) => { const [i, t, c] = STATE[s] || ["?", s, "muted"]; return `<span class="${c}"><b aria-hidden="true">${i}</b> ${esc(t)}</span>`; };

  // ---------- Renderers
  function renderHeader() {
    const p = D.problems || [];
    const st = $("status");
    if (p.length) {
      st.className = "chip warn";
      st.innerHTML = `<b aria-hidden="true">!</b> ${p.length} ${p.length === 1 ? "problem" : "problems"}`;
      st.title = p.join("\n");
    } else {
      st.className = "chip ok";
      st.innerHTML = `<b aria-hidden="true">✓</b> All feeds up to date`;
      st.title = "";
    }
    tickBuildInfo();
  }
  function tickBuildInfo() {
    if (!D || !D.generated) return;
    const left = new Date(D.next_build).getTime() - Date.now();
    let next = `next in ${countdown(D.next_build)}`;
    if (left <= 0) {
      next = ctl && ctl.running ? "building now …" : "next build is overdue (builds may be failing, see <a href=\"#logs\">Logs</a>)";
      if (Date.now() - ctlAt > 20000) {
        ctlAt = Date.now();
        fetch("/api/control", { credentials: "same-origin" }).then((r) => r.json()).then((c) => { ctl = c; }).catch(() => {});
      }
    }
    $("buildinfo").innerHTML = `Last build ${esc(zone(D.generated))} · ${next}`;
  }
  let ctl = null, ctlAt = 0;

  function renderKpis() {
    const g = D.geo.available, t = D.totals;
    const small = matchMedia("(max-width: 700px)").matches;
    const num = small ? (n) => new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(n) : fmt;
    const k = [
      ["red", num(t.ip_indicators), small ? "IPs" : "IP entries blocked"],
      ["amber", num(t.domains), small ? "Domains" : "Domains blocked"],
      ["teal", g ? num(t.countries) : "–", g ? "Countries" : "Countries (no geo)"],
      ["green", g ? num(t.networks) : "–", g ? (small ? "Networks" : "Hosting networks") : "Networks (no geo)"],
    ];
    $("kpis").innerHTML = k.map(([c, v, l]) => `<div class="kpi tile ${c}"><div class="v">${v}</div><div class="l">${esc(l)}</div></div>`).join("");
  }

  async function ensureGeoAssets() {
    if (geoNames) return;
    const [c, t] = await Promise.all([
      fetch("/static/vendor/countries.json").then((r) => r.json()),
      fetch("/static/vendor/countries-110m.json").then((r) => r.json()),
    ]);
    geoNames = c; geoTopo = t;
  }

  // 0.18.0: map style (shaded = Equal Earth choropleth, bubbles, cartogram), the same for every map
  const STYLES = ["shaded", "bubbles", "cartogram"];
  let mapStyle = "shaded";
  try { const m = localStorage.getItem("ww-mapstyle"); if (STYLES.includes(m)) mapStyle = m; } catch {}

  // draws a map into el; cs = [{cc,count}]; kind ("ips" | "dns") tells the click panel what is behind a country
  async function drawWorld(el, cs, unit, kind) {
    await ensureGeoAssets();
    const byNum = {};
    for (const c of cs) { const n = geoNames.numeric[c.cc]; if (n != null) byNum[n] = c; }
    const alpha = Object.fromEntries(Object.entries(geoNames.numeric).map(([a, n]) => [n, a]));
    const feats = topojson.feature(geoTopo, geoTopo.objects.countries).features.filter((f) => +f.id !== 10);
    const proj = d3.geoEqualEarth().fitExtent([[6, 6], [954, 474]], { type: "Sphere" });
    const path = d3.geoPath(proj);
    const max = Math.max(1, ...cs.map((c) => c.count));
    const nameOf = (f) => (geoNames.names[alpha[+f.id]]) || (f.properties && f.properties.name) || "";
    const attrs = (cc, name, c) => `data-cc="${esc(cc)}" tabindex="0" role="button" aria-label="${esc(name)}: ${fmt(c.count)} ${esc(unit)}, open details" data-tip="${esc(name)}: ${fmt(c.count)} ${esc(unit)}"`;
    let body = "";
    if (mapStyle === "shaded") {
      body = feats.map((f) => {
        const c = byNum[+f.id];
        if (!c) return `<path d="${path(f)}" fill="var(--nodata)"/>`;
        return `<path class="has cc" d="${path(f)}" fill="${ramp(Math.sqrt(c.count / max))}" ${attrs(alpha[+f.id], nameOf(f), c)}/>`;
      }).join("");
    } else {
      const base = feats.map((f) => `<path d="${path(f)}" fill="var(--nodata)" fill-opacity="${mapStyle === "bubbles" ? 1 : .55}"/>`).join("");
      const r = d3.scaleSqrt().domain([0, max]).range([3, mapStyle === "bubbles" ? 34 : 46]);
      const nodes = [];
      for (const f of feats) {
        const c = byNum[+f.id]; if (!c) continue;
        const [x, y] = proj(d3.geoCentroid(f));
        if (!isFinite(x) || !isFinite(y)) continue;
        nodes.push({ f, c, x, y, x0: x, y0: y, r: r(c.count) });
      }
      if (mapStyle === "cartogram") {                          // Dorling: circles sized by count, kept near their country
        const sim = d3.forceSimulation(nodes).force("x", d3.forceX((n) => n.x0).strength(.25)).force("y", d3.forceY((n) => n.y0).strength(.25))
          .force("c", d3.forceCollide((n) => n.r + 1.5)).stop();
        for (let i = 0; i < 300; i++) sim.tick();
      }
      nodes.sort((a, b) => b.r - a.r);                            // small circles on top, so they stay clickable
      const circles = nodes.map((n) => `<circle class="cc" cx="${n.x.toFixed(1)}" cy="${n.y.toFixed(1)}" r="${n.r.toFixed(1)}" fill="${ramp(Math.sqrt(n.c.count / max))}" fill-opacity="${mapStyle === "bubbles" ? .72 : .95}" stroke="var(--surface)" stroke-width="1" ${attrs(alpha[+n.f.id], nameOf(n.f), n.c)}/>`);
      const labels = mapStyle === "cartogram" ? nodes.filter((n) => n.r > 15).map((n) => `<text x="${n.x.toFixed(1)}" y="${(n.y + 4).toFixed(1)}" text-anchor="middle" class="cglabel" pointer-events="none">${esc(alpha[+n.f.id])}</text>`).join("") : "";
      body = base + circles.join("") + labels;
    }
    el.innerHTML = `<svg viewBox="0 0 960 480" role="group" aria-label="World map (${mapStyle}): ${esc(unit)} by country" data-kind="${esc(kind || "")}">${body}</svg>`;
  }

  async function renderMap() {
    const cs = D.ips.countries, total = D.ips.blocked;
    const top = cs[0];
    $("maptitle").textContent = D.geo.available && top
      ? `${fmt(total)} blocked IPs in ${cs.length} countries` : "Where blocked IPs are hosted";
    $("mapsub").textContent = D.geo.available && top
      ? `Most: ${(geoNames && geoNames.names[top.cc]) || top.cc} with ${fmt(top.count)}.`
      : "No geo database. The builder downloads DB-IP Lite on its next run with internet access.";
    if (!D.geo.available) { $("map").innerHTML = ""; $("maplegend").innerHTML = ""; renderCountries([]); return; }
    await drawWorld($("map"), cs, "blocked IPs", "ips");
    const max = Math.max(1, ...cs.map((c) => c.count));
    const stops = Array.from({ length: 6 }, (_, i) => ramp(i / 5)).join(",");
    $("maplegend").innerHTML = `<span>less</span><span class="grad" style="background:linear-gradient(90deg,${stops})"></span><span>more (up to ${fmt(max)})</span>`;
    renderCountries(cs);
  }

  function renderCountries(cs) {
    bars($("countries"), cs.slice(0, 10).map((c) => ({
      name: (geoNames && geoNames.names[c.cc]) || c.cc, cc: c.cc, n: c.count,
    })), { empty: "Not available without a geo database." });
  }

  function renderCorro() {
    const mk = (title, o) => {
      const keys = [["1", "1 feed"], ["2", "2 feeds"], ["3", "3 feeds"], ["4", "4 or more"]];
      const tot = keys.reduce((a, [k]) => a + (o[k] || 0), 0) || 1;
      const seg = keys.map(([k, l], i) => ({ k, l, n: o[k] || 0, c: ramp(0.2 + i * 0.27) }));
      return `<div style="margin-bottom:14px"><div><b>${title}</b></div>
        <div class="stack" role="img" aria-label="${esc(title)}: ${seg.map((s) => s.l + " " + s.n).join(", ")}">${
          seg.filter((s) => s.n).map((s) => `<div style="flex:${s.n};background:${s.c}" data-tip="${esc(s.l)}: ${fmt(s.n)} (${(100 * s.n / tot).toFixed(1)} %)"></div>`).join("")}</div>
        <div class="keys">${seg.map((s) => `<div class="k"><span><span class="sw" style="background:${s.c}"></span>${esc(s.l)}</span><span>${fmt(s.n)}</span></div>`).join("")}</div></div>`;
    };
    const multi = (o) => { const t = ["1", "2", "3", "4"].reduce((a, k) => a + (o[k] || 0), 0); return t ? Math.round(100 * (t - (o["1"] || 0)) / t) : 0; };
    $("corro").innerHTML = mk("IP entries", D.ips.corroboration) + mk("Domains", D.domains.corroboration) +
      `<p class="muted small">${multi(D.ips.corroboration)} % of the IPs and ${multi(D.domains.corroboration)} % of the domains are in more than one feed. Use <code>min_score</code> in feeds.yaml to restrict blocking to those.</p>`;
  }

  function renderOverlap() {
    $("ov-domain").setAttribute("aria-pressed", overlapKind === "domain");
    $("ov-ip").setAttribute("aria-pressed", overlapKind === "ip");
    const o = D.overlap[overlapKind];
    if (!o.feeds.length) { $("overlap").innerHTML = `<p class="muted small">No data.</p>`; return; }
    const head = o.feeds.map((f) => `<th class="col">${esc(f)}</th>`).join("");
    const rows = o.feeds.map((a, i) => `<tr><th class="row">${esc(a)}</th>${o.matrix[i].map((v, j) => {
      if (v == null) return `<td class="cell muted">·</td>`;
      const t = Math.sqrt(v / 100);
      const txt = v >= 1 ? Math.round(v) : v >= 0.05 ? "<1" : "";
      return `<td class="cell" style="background:${ramp(t)};color:${textOn(t)}" data-tip="${esc(`${v} % of the entries of ${a} are also in ${o.feeds[j]}`)}">${txt}</td>`;
    }).join("")}</tr>`).join("");
    const red = o.feeds.map((a, i) => {
      const best = o.feeds.map((b, j) => [b, o.matrix[i][j]]).filter(([b, v], j) => j !== i && v != null && v >= 90).map(([b, v]) => `${esc(b)} (${Math.round(v)} %)`);
      return best.length ? `<li><b>${esc(a)}</b> is almost entirely inside ${best.join(", ")}</li>` : "";
    }).join("");
    $("overlap").innerHTML = `<table class="ov"><thead><tr><th></th>${head}</tr></thead><tbody>${rows}</tbody></table>` +
      (red ? `<p class="small muted" style="margin-top:.8rem">Redundant feeds (90 % or more covered by another feed). Removing one barely changes what is blocked, but lowers scores that come from confirmation:</p><ul class="small">${red}</ul>` : "");
  }

  function renderAsnTld() {
    bars($("asns"), D.ips.asns.map((a) => ({ name: `AS${a.asn} ${a.org || ""}`, cc: a.cc, n: a.count })),
      { empty: "Not available without a geo/ASN database." });
    bars($("tlds"), D.domains.tlds.map((t) => ({ name: "." + t.tld, n: t.count })));
  }

  function renderFeeds() {
    const maxU = Math.max(1, ...D.feeds.map((f) => f.unique || 0));
    const rows = D.feeds.map((f) => {
      const allow = f.kind.startsWith("allow_");
      const share = f.entries ? Math.round(100 * (f.unique || 0) / f.entries) : 0;
      const rate = allow || !f.enabled || !f.entries ? "" :
        `<span class="rate" data-tip="${esc(`${fmt(f.unique)} entries (${share} %) are in no other feed`)}"><i style="width:${(100 * (f.unique || 0) / maxU).toFixed(0)}%"></i></span>${fmt(f.unique)} <span class="muted small">(${share} %)</span>`;
      return `<tr>
      <td><b>${esc(f.name)}</b>${f.detail ? `<div class="det">${esc(f.detail)}</div>` : ""}</td>
      <td>${esc(f.kind.replace("allow_", "allow "))}${f.kind === "domain" ? ` · ${esc(catLabel(f.category))}` : ""}</td>
      <td>${stateBadge(f.state)}</td>
      <td class="num">${f.enabled ? fmt(f.entries) : "–"}</td>
      <td>${rate}</td>
      <td class="num">${allow ? "–" : f.weight}</td>
      <td data-hits="${esc(f.name)}"></td>
      <td>${f.enabled ? spark(f.trend) : ""}</td>
      <td class="actions" data-actions="${esc(f.name)}"></td></tr>`;
    }).join("");
    $("feeds").innerHTML = `<thead><tr><th>Feed</th><th>Type</th><th>Status</th><th class="num">Entries</th><th>Unique</th><th class="num">Weight</th><th>Hits 24 h</th><th>Trend</th><th></th></tr></thead><tbody>${rows}</tbody>`;
  }

  function renderDelivery() {
    const clients = D.clients || {}, fetches = D.fetches || {};
    const base = D.list_base || location.origin;
    const hint = D.list_base ? "" : `<div class="small warn"><b aria-hidden="true">!</b> These addresses are derived from the address of this page (${esc(location.origin)}). Pi-hole should use the direct http address of the container: set it under Settings > Connections > Lists for Pi-hole.</div>`;
    const tok = D.lists_token ? `<div class="small muted">A list token is set: append <code>?token=…</code> to each address.</div>` : "";
    $("delivery").innerHTML = hint + tok + D.files.map((f) => {
      const url = `${base}/lists/${f.file}`;
      const fe = Object.entries(fetches[f.file] || {}).map(([ip, v]) =>
        `<div>${esc(clients[ip] || ip)}: ${esc(ago(v.last))} <span class="muted">(${v.status === 304 ? "unchanged" : "downloaded"})</span></div>`).join("");
      const flag = f.held ? `<span class="warn"><b aria-hidden="true">!</b> held</span>` : f.changed ? `<span class="ok"><b aria-hidden="true">✓</b> updated</span>` : `<span class="muted">unchanged</span>`;
      return `<div class="file"><div class="head"><span><b>${esc(f.file)}</b> <span class="muted">· ${fmt(f.entries)} entries · ${(f.bytes / 1024).toFixed(0)} KB</span></span>${flag}</div>
        <div class="small muted">${esc(f.desc)}</div>
        <div class="small"><code>${esc(url)}</code> <button class="btn ghost small" data-copy="${esc(url)}">Copy</button></div>
        <div class="fetches">${fe || "Not fetched by anyone yet."}</div></div>`;
    }).join("");
  }

  function renderChanges() {
    const rows = D.files.filter((f) => f.changed || f.held).map((f) => {
      const li = (a) => a.map((x) => `<li><code>${esc(x)}</code></li>`).join("");
      return `<div class="file"><div class="head"><b>${esc(f.file)}</b>
        <span><span class="up">+${fmt(f.added)}</span> · <span class="down">−${fmt(f.removed)}</span></span></div>
        ${f.held ? `<div class="warn small"><b aria-hidden="true">!</b> The new list would have only ${fmt(f.computed)} entries; the old version stays active.</div>` : ""}
        ${f.added ? `<details><summary>Added (${Math.min(50, f.added)} of ${fmt(f.added)})</summary><ul>${li(f.added_sample)}</ul></details>` : ""}
        ${f.removed ? `<details><summary>Removed (${Math.min(50, f.removed)} of ${fmt(f.removed)})</summary><ul>${li(f.removed_sample)}</ul></details>` : ""}</div>`;
    });
    $("changes").innerHTML = rows.length ? rows.join("") : `<p class="muted small">Nothing changed since the last build.</p>`;
  }

  function renderExamples() {
    const pick = (re) => { for (const f of D.files) { const s = (f.added_sample || []).find((x) => re.test(x)); if (s) return s; } return null; };
    const ex = [pick(/[a-z]/i), pick(/^\d+\.\d+\.\d+\.\d+/)].filter(Boolean);
    $("examples").innerHTML = ex.length ? "Examples from the latest changes: " + ex.map((e) => `<a data-ex="${esc(e)}">${esc(e)}</a>`).join("") : "";
  }

  async function renderVersion() {
    const el = $("version");
    try {
      const resp = await fetch("/api/version", { credentials: "same-origin" });
      if (!resp.ok) return;
      const v = await resp.json();
      let h = `wardwire v${esc(v.version)}${v.commit ? ` <span title="build commit">(${esc(v.commit)})</span>` : ""}`;
      if (v.enabled) {
        if (v.update_available) h += ` · <a class="warn" href="${esc(v.url)}/commits/main" rel="noopener"><b aria-hidden="true">↑</b> update available: v${esc(v.latest)}</a>`;
        else if (v.error) h += ` · <span title="Could not reach GitHub">update check failed</span>`;
        else if (v.latest) h += ` · <span class="ok"><b aria-hidden="true">✓</b> up to date</span>`;
      }
      el.innerHTML = h;
    } catch {}
  }

  function renderFooter() {
    $("geoattr").innerHTML = D.geo.available ? `<a href="https://db-ip.com" rel="noopener">IP Geolocation by DB-IP</a> (CC BY 4.0)` : "";
  }

  // ---------- Lookup
  const VERDICT = {
    blocked: ["✕", "is blocked", "crit"], allowlisted: ["✓", "is not blocked (allowlist)", "ok"],
    below_min: ["!", "is listed but below the minimum score - not blocked", "warn"],
    parent_listed: ["!", "is not listed itself, but a parent domain is (exact entry only: subdomains are not covered)", "warn"],
    not_listed: ["–", "is not listed", "muted"], not_public: ["–", "is a private/non-public address - never blocked", "muted"],
  };
  const SHORT = { blocked: ["✕", "blocked", "crit"], allowlisted: ["✓", "allowlisted", "ok"], below_min: ["!", "below min score", "warn"],
    not_listed: ["–", "not listed", "muted"], not_public: ["–", "private", "muted"], parent_listed: ["!", "parent listed", "warn"] };
  const day = (iso) => (iso ? new Date(iso).toLocaleDateString("en-GB") : "–");
  const kv = (rows) => `<dl class="kv">${rows.filter((r) => r[1]).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>`;

  function rdapBlock(title, r) {
    if (!r) return "";
    if (!r.available) return `<div class="intel"><h3>${esc(title)}</h3><p class="muted small">${esc(r.note || "No data")}</p></div>`;
    const reg = r.registrar ? esc(r.registrar) + (r.registrar_iana_id ? ` <span class="muted">(IANA ${esc(r.registrar_iana_id)})</span>` : "") : `<span class="muted">not published by the registry</span>`;
    return `<div class="intel"><h3>${esc(title)}</h3>${kv([
      ["Domain", `<code>${esc(r.domain)}</code>`], ["Registrar", reg],
      ["Registered", r.created ? esc(day(r.created)) + ageBadge(r.created) : ""], ["Expires", r.expires ? esc(day(r.expires)) : ""],
      ["Status", (r.status || []).map(esc).join(", ")], ["Name servers", (r.nameservers || []).map((n) => `<code>${esc(n)}</code>`).join(" ")],
    ])}</div>`;
  }

  function intelHtml(r) {
    const x = r.intel;
    if (!x) return "";
    if (x.error) return `<p class="small muted">${esc(x.error)}</p>`;
    let h = "";
    if (x.kind === "domain") {
      const d = x.dns;
      let body;
      if (d.sinkhole) body = `<p class="small warn"><b aria-hidden="true">!</b> The resolver answered 0.0.0.0 / :: - the name is most likely blocked by your own DNS filter (Pi-hole).</p>`;
      else if (d.error) body = `<p class="muted small">${esc(d.error)}</p>`;
      else body = `<div class="scroll"><table><thead><tr><th>IP address</th><th>Blocklist</th><th>Country</th><th>Network</th></tr></thead><tbody>${d.ips.map((i) => {
        const [ic, t, c] = SHORT[i.verdict] || ["?", i.verdict || "?", "muted"];
        return `<tr><td><code>${esc(i.ip)}</code></td><td class="${c}"><b aria-hidden="true">${ic}</b> ${esc(t)}</td><td>${esc((geoNames && geoNames.names[i.cc]) || i.cc || "–")}</td><td>${i.asn ? "AS" + esc(i.asn) + " " : ""}${esc(i.org || "")}</td></tr>`;
      }).join("")}</tbody></table></div>`;
      h += `<div class="intel"><h3>DNS</h3>${body}</div>` + rdapBlock("Registration (RDAP)", x.rdap);
    } else {
      const p = x.ptr || {};
      h += `<div class="intel"><h3>Reverse DNS</h3>${p.names && p.names.length
        ? p.names.map((n) => `<div><code>${esc(n)}</code> <a data-ex="${esc(n)}" href="#lookupcard" class="small">look up</a></div>`).join("")
        : `<p class="muted small">${esc(p.error || "No reverse DNS record")}</p>`}</div>`;
      if (x.domain) h += rdapBlock("Registration of the host name's domain (RDAP)", x.domain);
      const n = x.network;
      if (n) h += `<div class="intel"><h3>Network (RDAP)</h3>${n.available ? kv([
        ["Name", esc(n.name || "")], ["Organisation", esc(n.org || "")], ["Country", esc(n.country || "")], ["Range", esc(n.range || "")],
      ]) : `<p class="muted small">${esc(n.note || "No data")}</p>`}</div>`;
    }
    return `<div class="intelgrid">${h}</div>`;
  }

  async function doLookup(q) {
    const out = $("lookupresult");
    out.innerHTML = `<span class="muted">Looking up …</span>`;
    let r;
    try {
      const resp = await fetch("/api/lookup?q=" + encodeURIComponent(q), { credentials: "same-origin" });
      if (resp.status === 401) { location.href = "/login"; return; }
      r = await resp.json();
    } catch { out.innerHTML = `<span class="crit"><b>✕</b> Lookup failed</span>`; return; }
    if (r.error) { out.innerHTML = `<span class="warn"><b>!</b> ${esc(r.error)}</span>`; return; }
    const [i, t, c] = VERDICT[r.verdict] || ["?", r.verdict, "muted"];
    let h = `<div class="verdict ${c}"><span aria-hidden="true">${i}</span><span><code>${esc(r.query)}</code> ${esc(t)}</span></div>`;
    if (r.type === "ip" && r.geo && (r.geo.cc || r.geo.asn)) {
      h += `<p class="small muted">Location: ${esc((geoNames && geoNames.names[r.geo.cc]) || r.geo.cc || "?")} · Network: ${r.geo.asn ? "AS" + esc(r.geo.asn) : "?"} ${esc(r.geo.org || "")}</p>`;
    }
    if (r.pihole_rule && !Array.isArray(r.pihole_rules)) h += `<p class="small ${r.pihole_rule.type === "allow" ? "ok" : "warn"}"><b aria-hidden="true">${r.pihole_rule.type === "allow" ? "✓" : "✕"}</b> A Pi-hole rule managed by wardwire covers this name: <b>${r.pihole_rule.type === "allow" ? "allow" : "block"}</b> <code>${esc(r.pihole_rule.value)}</code> (${esc(r.pihole_rule.mode)}). Pi-hole applies allow rules before blocklists.</p>`;
    if (r.pihole_rules && r.pihole_rules.length) {
      h += `<div class="small"><b>Pi-hole rules that match this name</b> <span class="muted">(regex matching is approximate; Pi-hole applies allow rules before blocklists)</span><ul class="rlhits">${r.pihole_rules.map((x) =>
        `<li class="${x.type === "allow" ? "ok" : "warn"}"><b aria-hidden="true">${x.type === "allow" ? "✓" : "✕"}</b> ${x.type === "allow" ? "Allow" : "Block"} · ${esc(x.kind)} <code>${esc(x.domain)}</code>${x.enabled ? "" : ' <span class="muted">(disabled)</span>'} <span class="muted">· ${x.ours ? "wardwire" : "made by hand"}${x.comment ? " · " + esc(x.comment.replace(/^wardwire:?\s*/, "")) : ""} · on ${esc(x.on.join(" + "))}</span> <a href="#rules" data-gorule="${esc(x.domain)}">Open in Rules</a></li>`).join("")}</ul></div>`;
    }
    else if (Array.isArray(r.pihole_rules)) h += `<p class="small muted">No Pi-hole rule (allow or block) matches this name.</p>`;
    if (r.via) h += `<p class="small muted">Covered by the wildcard entry <code>||${esc(r.via)}^</code>: Pi-hole blocks this name and all of its subdomains.</p>`;
    h += explainHtml(r);
    window.__lk = r;
    h += `<div class="inline"><button class="btn ghost tiny" data-lkexp="json" type="button">Export JSON</button><button class="btn ghost tiny" data-lkexp="csv" type="button">Export CSV</button></div>`;
    const m = r.matches || [];
    if (m.length) {
      h += `<div class="scroll"><table><thead><tr><th>Entry</th><th>Category</th><th class="num">Score</th><th>Listed by</th>${r.type === "ip" ? "<th>First / last seen</th>" : ""}<th>Status</th></tr></thead><tbody>${m.map((x) => {
        const val = x.value || x.network;
        const st = { blocked: "blocked", allowlisted: "allowlist: " + (x.note || ""), below_min: "below min score" }[x.status] || x.status;
        return `<tr><td><code>${esc(val)}</code>${x.exact === false ? ` <span class="muted small">(parent domain${x.wild ? ", wildcard" : ""})</span>` : ""}</td>
          <td>${esc(x.category ? catLabel(x.category) : "IPs")}</td><td class="num">${x.score}</td>
          <td>${x.feeds.map((f) => `<span class="tag">${esc(f)}</span>`).join("")}</td>${r.type === "ip" ? `<td class="small">${esc(x.first_seen || "–")} / ${esc(x.last_seen || "–")}</td>` : ""}<td>${esc(st)}</td></tr>`;
      }).join("")}</tbody></table></div>`;
    }
    if ((r.allow || []).length) h += `<p class="small muted">Allowlist: ${r.allow.map((a) => esc(a.value || a.network) + " (" + esc(a.source) + ")").join(", ")}</p>`;
    if (r.truncated) h += `<p class="small muted">There are more matches; the first 50 are shown.</p>`;
    out.innerHTML = h + actionsHtml(r) + intelHtml(r);
    document.dispatchEvent(new CustomEvent("ww:lookup", { detail: r }));
  }

  // why is it (not) blocked: score arithmetic in words
  function explainHtml(r) {
    const exact = (r.matches || []).find((x) => x.exact !== false);
    if (!exact) return "";
    const w = Object.fromEntries((D.feeds || []).map((f) => [f.name, f.weight]));
    const parts = exact.feeds.map((f) => `${esc(f)} (${w[f] ?? "?"})`).join(" + ");
    const cat = exact.category || "ips";
    const min = (D.min_score || {})[cat] ?? 1;
    let txt;
    if (exact.status === "blocked") txt = `Score ${exact.score} = ${parts}; category <b>${esc(catLabel(cat))}</b> blocks from ${min}.`;
    else if (exact.status === "below_min") txt = `Score ${exact.score} = ${parts}, but category <b>${esc(catLabel(cat))}</b> needs at least ${min}.`;
    else txt = `Listed by ${parts}, but allowlisted (${esc(exact.note)}).`;
    return `<div class="explain"><b>Why:</b> ${txt}</div>`;
  }

  function ageBadge(created) {
    if (!created) return "";
    const days = Math.floor((Date.now() - new Date(created).getTime()) / 86400000);
    if (!(days >= 0)) return "";
    const [cls, ic, txt] = days < 30 ? ["crit", "!", `very new (${days} days)`] : days < 180 ? ["warn", "!", `young (${Math.round(days / 30)} months)`] : ["ok", "✓", `${(days / 365).toFixed(1)} years old`];
    return ` <span class="badge-age ${cls}"><b aria-hidden="true">${ic}</b> ${esc(txt)}</span>`;
  }

  function actionsHtml(r) {
    if (r.type !== "domain" && !(r.type === "ip")) return "";
    const q = esc(r.query);
    const buttons = [];
    if (r.verdict === "blocked") buttons.push(`<button class="btn ghost small" data-allow="${q}" type="button">False positive: always allow</button>`);
    if (r.type === "domain" && r.verdict !== "blocked") buttons.push(`<button class="btn ghost small" data-block="${q}" type="button">Always block this</button>`);
    if (r.type === "ip" && r.verdict === "blocked") {/* allow only */}
    return buttons.length ? `<div class="inline" id="lk-actions">${buttons.join("")}<span class="small muted" id="lk-msg"></span></div>` : "";
  }
  $("lookupform").addEventListener("submit", (e) => { e.preventDefault(); const q = $("q").value.trim(); if (q) doLookup(q); });
  document.addEventListener("click", (e) => { const a = e.target.closest("[data-ex]"); if (a) { e.preventDefault(); $("q").value = a.dataset.ex; doLookup(a.dataset.ex); } });
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-copy]");
    if (!b) return;
    const done = () => { const o = b.textContent; b.textContent = "Copied"; setTimeout(() => (b.textContent = o), 1200); };
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(b.dataset.copy).then(done, () => {});
    else { const ta = document.createElement("textarea"); ta.value = b.dataset.copy; document.body.appendChild(ta); ta.select(); try { document.execCommand("copy"); done(); } catch {} ta.remove(); }
  });

  // ---------- Controls
  $("logout").addEventListener("click", async () => {
    try { await fetch("/auth/logout", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}", credentials: "same-origin" }); } catch {}
    location.href = "/login";
  });
  for (const k of ["domain", "ip"]) $("ov-" + k).addEventListener("click", () => { overlapKind = k; if (D) renderOverlap(); });
  $("theme").addEventListener("click", () => {
    const next = isDark() ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("ww-theme", next); } catch {}
    if (D) renderAll();
  });
  try { const t = localStorage.getItem("ww-theme"); if (t) document.documentElement.dataset.theme = t; } catch {}
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => D && renderAll());

  // ---------- Tabs (hash routing)
  const TABS = ["overview", "pihole", "radar", "feeds", "lists", "rules", "logs", "settings"];
  function showTab() {
    let name = (location.hash || "#overview").slice(1);
    const wantLookup = name === "lookup" || name === "lookupcard";       // old links: the lookup lives on the overview now
    if (wantLookup || !TABS.includes(name)) name = "overview";
    for (const p of document.querySelectorAll(".panel")) p.hidden = p.dataset.panel !== name;
    for (const a of document.querySelectorAll("#tabs a")) { if (a.dataset.tab === name) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); }
    document.body.dataset.tab = name;
    { const cp = document.getElementById("custpanel"); if (cp && name !== "overview") { cp.hidden = true; const cb = document.getElementById("customize"); if (cb) cb.setAttribute("aria-expanded", "false"); } }
    document.title = `wardwire · ${name[0].toUpperCase()}${name.slice(1)}`;
    document.dispatchEvent(new CustomEvent("ww:tab", { detail: name }));
    if (name === "overview" && D) renderMap().catch(() => {});
    if (wantLookup) setTimeout(() => $("q").focus(), 50);
  }
  function setNavMin(min, save) {
    document.body.classList.toggle("navmin", min);
    const b = document.getElementById("navtoggle");
    if (b) { b.setAttribute("aria-expanded", String(!min)); b.setAttribute("aria-label", min ? "Expand menu" : "Collapse menu"); b.title = min ? "Expand menu" : "Collapse menu"; }
    if (save) { try { localStorage.setItem("ww-navmin", min ? "1" : "0"); } catch {} }
  }
  try { setNavMin(localStorage.getItem("ww-navmin") === "1", false); } catch {}
  { const nt = document.getElementById("navtoggle"); if (nt) nt.addEventListener("click", () => setNavMin(!document.body.classList.contains("navmin"), true)); }
  addEventListener("hashchange", showTab);

  for (const sel of document.querySelectorAll(".mapstyle")) {
    sel.value = mapStyle;
    sel.addEventListener("change", (e) => {
      mapStyle = e.target.value;
      try { localStorage.setItem("ww-mapstyle", mapStyle); } catch {}
      for (const o of document.querySelectorAll(".mapstyle")) o.value = mapStyle;
      if (D) renderAll();
      document.dispatchEvent(new Event("ww:mapstyle"));
    });
  }
  $("palette").value = paletteName;
  $("palette").addEventListener("change", (e) => {
    paletteName = e.target.value;
    try { localStorage.setItem("ww-palette", paletteName); } catch {}
    if (D) renderAll();
  });

  async function renderAll() {
    renderHeader(); renderKpis(); renderCorro(); renderOverlap(); renderAsnTld();
    renderFeeds(); renderDelivery(); renderChanges(); renderExamples(); renderFooter();
    try { await renderMap(); } catch (e) { $("map").innerHTML = `<p class="muted small">Map could not be loaded: ${esc(e.message)}</p>`; }
    document.dispatchEvent(new CustomEvent("ww:data", { detail: D }));
  }

  async function load() {
    try {
      const resp = await fetch("/data.json", { cache: "no-store", credentials: "same-origin" });
      if (resp.status === 401) { location.href = "/login"; return; }
      const d = await resp.json();
      if (d.error) { $("status").className = "chip warn"; $("status").textContent = d.error; return; }
      const first = !D;
      D = d;
      if (first) await ensureGeoAssets().catch(() => {});
      await renderAll();
    } catch (e) {
      console.error("Dashboard error:", e);
      $("status").className = "chip crit"; $("status").innerHTML = `<b>✕</b> Error while loading/rendering`;
    }
  }
  window.WW = { geo: async () => { await ensureGeoAssets(); return { names: geoNames, topo: geoTopo }; }, drawWorld: (...a) => drawWorld(...a), names: () => geoNames, $, esc, fmt, ago, zone, bars: (...a) => bars(...a), catLabel, getData: () => D, doLookup: (q) => doLookup(q), ramp: (t) => ramp(t), isDark: () => isDark() };
  addEventListener("ww:refresh", () => load());
  showTab();
  load();
  renderVersion();
  setInterval(renderVersion, 3600000);
  setInterval(load, 60000);
  setInterval(tickBuildInfo, 1000);
})();
