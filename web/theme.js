"use strict";
// Applies the saved light/dark choice before the page paints. Pages with data-page (login, setup, account)
// also get working toggle button; the dashboard binds its own handler in app.js (it has to redraw charts).
(() => {
  const root = document.documentElement;
  try { const t = localStorage.getItem("ww-theme"); if (t === "dark" || t === "light") root.dataset.theme = t; } catch {}
  const isDark = () => (root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches);
  document.addEventListener("DOMContentLoaded", () => {
    const b = document.getElementById("theme");
    if (!b || !document.body.dataset.page) return;
    b.addEventListener("click", () => {
      const next = isDark() ? "light" : "dark";
      root.dataset.theme = next;
      try { localStorage.setItem("ww-theme", next); } catch {}
    });
  });
})();
