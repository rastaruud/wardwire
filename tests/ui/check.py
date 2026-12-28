"""Browser test of the whole dashboard (real server, fake Pi-holes, headless Chrome).

    pip install playwright      # uses the installed Chrome (CHROME=/path/to/chrome)
    python3 tests/ui/check.py

Prints one line per check and exits 1 if anything fails."""
from __future__ import annotations

import os
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from harness import App, login  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")
SHOTS = Path(os.environ.get("SHOTS", "/tmp/ui/shots"))
TABS = ("overview", "pihole", "radar", "feeds", "lists", "rules", "logs", "settings")
SUBS = ("general", "connections", "security", "info", "prefs")
RESULTS: list[tuple[str, bool, str]] = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), str(detail)))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  -> {detail}"), flush=True)


# anything visible that sticks out of its card (tables inside scroll boxes are allowed to scroll)
OVERFLOW = """() => {
  const bad = [];
  if (document.documentElement.scrollWidth > innerWidth + 1) bad.push('page scrolls sideways ' + document.documentElement.scrollWidth);
  for (const card of document.querySelectorAll('.panel:not([hidden]) .card, .panel:not([hidden]) .node, .panel:not([hidden]) .kpi')) {
    const c = card.getBoundingClientRect(); if (!c.width) continue;
    if (c.width < 120 && !(innerWidth < 700 && card.classList.contains('kpi'))) bad.push('very narrow ' + card.className + ' ' + Math.round(c.width));
    for (const el of card.querySelectorAll('button, input, select, textarea, b, .btn, h2, h3, .md')) {
      const r = el.getBoundingClientRect(); if (!r.width) continue;
      let p = el.parentElement, scroll = false;
      while (p && p !== card) { const o = getComputedStyle(p).overflowX; if (o !== 'visible') scroll = true; p = p.parentElement; }
      if (!scroll && (r.right > c.right + 1.5 || r.left < c.left - 1.5)) { bad.push(card.className + ' <- ' + el.tagName + ' ' + (el.id || el.textContent.trim().slice(0, 30))); break; }
    }
  }
  return bad.slice(0, 6);
}"""


def watch(page, errors):
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and errors.append(m.text))


def go(page, app, tab, sub=None):
    page.goto(app.url + "/#" + tab)
    page.wait_for_selector(f'.panel[data-panel="{tab}"]:not([hidden])', timeout=8000)
    if sub:
        page.click(f'#subtabs [data-sub="{sub}"]')
    time.sleep(1.2)


def pages(browser, app, state):
    for w, h, label in ((1600, 950, "wide"), (1150, 850, "laptop"), (820, 1000, "tablet"), (390, 844, "phone")):
        errors: list[str] = []
        ctx = browser.new_context(viewport={"width": w, "height": h}, storage_state=state)
        page = ctx.new_page()
        watch(page, errors)
        for tab in TABS:
            for sub in (SUBS if tab == "settings" else (None,)):
                go(page, app, tab, sub)
                name = tab + (f"/{sub}" if sub else "")
                bad = page.evaluate(OVERFLOW)
                check(f"{label}: {name} fits", not bad, bad)
                page.screenshot(path=str(SHOTS / f"{label}-{name.replace('/', '-')}.png"), full_page=True)
                if tab == "settings" and sub == "connections":
                    off = page.evaluate("""() => [...document.querySelectorAll('label.alrow')].filter(l => l.offsetParent).filter(l => { const b = l.querySelector('input').getBoundingClientRect(), r = l.getBoundingClientRect(); return b.left - r.left > 6 || r.height > 60; }).length""")
                    check(f"{label}: alert checkboxes sit beside their text", off == 0, off)
                    lone = page.evaluate("""() => [...document.querySelectorAll('.acc .chev')].filter(c => c.offsetParent).filter(c => { const h = c.closest('.card').querySelector('h2').getBoundingClientRect(), r = c.getBoundingClientRect(); return r.top > h.bottom; }).length""")
                    check(f"{label}: fold arrows sit next to their heading", lone == 0, lone)
                if tab == "settings" and w > 900:
                    y = page.evaluate("""() => [document.getElementById('subtabs').getBoundingClientRect().top,
                        document.querySelector('[data-subpanel]:not([hidden])').getBoundingClientRect().top]""")
                    check(f"{label}: settings menu level with the content ({sub})", abs(y[0] - y[1]) < 3, y)
                    check(f"{label}: settings content starts at the top ({sub})", y[1] < 180, y)
        check(f"{label}: no script errors", not errors, errors[:4])
        ctx.close()


def slow_scripts(browser, app, state):
    """The data may arrive before a later script runs: delay every script in turn and look at the result."""
    scripts = ["app", "multidrop", "settingsux", "panels", "panels2", "panels3", "panels4", "panels5", "panels6", "layout", "prefs"]
    want = {
        "overview": "() => document.querySelectorAll('#kpis .kpi').length >= 3",
        "pihole": "() => { const n = [...document.querySelectorAll('#ph-nodes .node')]; return n.length === 2 && n.every(e => e.getBoundingClientRect().width > 400) && !!document.querySelector('#ph-strip, #ph-vip').textContent; }",
        "rules": "() => document.querySelectorAll('.panel[data-panel=rules] table tbody tr').length >= 2",
        "settings": "() => document.getElementById('set-allow').value === document.getElementById('set-allow').defaultValue && !!document.querySelector('#minscores input') && document.getElementById('dirtybar').hidden",
    }
    for name in scripts:
        ctx = browser.new_context(viewport={"width": 1600, "height": 950}, storage_state=state)
        page = ctx.new_page()

        def slow(route):
            resp = route.fetch()
            time.sleep(1.5)
            route.fulfill(response=resp)
        page.route(f"**/static/{name}.js*", slow)
        for tab, js in want.items():
            errors: list[str] = []
            watch(page, errors)
            page.goto("about:blank")
            page.goto(app.url + "/#" + tab)
            try:
                page.wait_for_function(js, timeout=7000)
                ok = True
            except Exception:
                ok = False
                page.screenshot(path=str(SHOTS / f"slow-{name}-{tab}.png"))
            check(f"slow {name}.js: {tab} loads correctly", ok and not errors, errors[:3] or "content missing or wrong")
        ctx.close()


def settings_flow(browser, app, state):
    errors: list[str] = []
    ctx = browser.new_context(viewport={"width": 1600, "height": 950}, storage_state=state)
    page = ctx.new_page()
    watch(page, errors)
    go(page, app, "settings", "general")
    hidden = lambda: page.eval_on_selector("#dirtybar", "e => e.hidden")
    chips = lambda: page.locator(".wl-dirty").count()
    val = lambda i: page.input_value("#" + i)
    check("unsaved: nothing marked at the start", hidden() and chips() == 0)
    page.click("#set-allow")
    page.keyboard.type("keep.example")
    check("unsaved: typing shows bar and chip", not hidden() and chips() == 1, (hidden(), chips()))
    page.emulate_media(color_scheme="dark")
    page.screenshot(path=str(SHOTS / "dark-unsaved.png"))
    page.emulate_media(color_scheme="light")
    page.click("#set-block")
    page.keyboard.type("block.example")
    check("unsaved: two changes counted", "2 unsaved changes" in page.text_content("#dirtybar"), page.text_content("#dirtybar"))
    page.click("#dirtybar [data-db=discard]")
    check("unsaved: Discard restores and hides", val("set-allow") == "" and val("set-block") == "" and hidden() and chips() == 0,
          (val("set-allow"), val("set-block"), hidden(), chips()))
    # saving one box must not lose what is typed in the other one
    page.fill("#set-allow", "one.example")
    page.fill("#set-block", "two.example")
    page.click("#save-allow")
    time.sleep(1.5)
    check("save one box keeps the other box", val("set-block") == "two.example" and val("set-allow") == "one.example", (val("set-allow"), val("set-block")))
    check("save one box: only the other stays marked", not hidden() and chips() == 1 and "Always block" in page.text_content("#dirtybar"), page.text_content("#dirtybar"))
    check("toast after saving, with a time", "Saved: Settings" in page.text_content("#toasts"), page.text_content("#toasts"))
    page.click("#dirtybar [data-db=save]")
    time.sleep(1.5)
    check("Save in the bar saves and clears", hidden() and chips() == 0 and val("set-block") == "two.example", (hidden(), chips()))
    page.reload()
    go(page, app, "settings", "general")
    check("saved values survive a reload", val("set-allow") == "one.example" and val("set-block") == "two.example", (val("set-allow"), val("set-block")))
    page.fill("#set-allow", "")
    page.fill("#set-block", "")
    page.click("#dirtybar [data-db=save]")
    time.sleep(1.5)
    check("both boxes saved from the bar", hidden(), page.text_content("#dirtybar"))
    # leave warning
    page.fill("#set-allow", "x.example")
    page.click('#tabs a[href="#overview"]')
    time.sleep(.6)
    check("leave warning opens", page.locator("#rl-ask[open]").count() == 1)
    page.get_by_role("button", name="Cancel", exact=True).click()
    check("Cancel stays in Settings with the text", page.url.endswith("#settings") and val("set-allow") == "x.example", page.url)
    page.click('#tabs a[href="#overview"]')
    page.get_by_role("button", name="Leave", exact=True).click()
    time.sleep(.6)
    check("Leave goes away and drops the change", page.url.endswith("#overview") and page.eval_on_selector("#dirtybar", "e => e.hidden"), page.url)
    go(page, app, "settings", "connections")
    check("connections: nothing marked", hidden())
    # alerts: a mute click re-draws the form and must keep typed input
    num = page.locator("#al-form input[type=number]").first
    old = num.input_value()
    num.fill("7")
    page.click('[data-mute="1"]')
    time.sleep(1.2)
    check("alerts: typed number survives a re-draw", page.locator("#al-form input[type=number]").first.input_value() == "7" and not hidden(),
          page.locator("#al-form input[type=number]").first.input_value())
    page.click("#al-save")
    time.sleep(1.2)
    check("alerts: Save clears the mark", hidden(), page.text_content("#dirtybar"))
    page.locator("#al-form input[type=number]").first.fill(old)
    page.click("#al-save")
    time.sleep(.8)
    page.click('[data-mute="0"]')
    time.sleep(1.2)
    bad = page.locator("#al-form input[type=number]").first
    bad.fill("999")
    page.click("#al-save")
    time.sleep(1.2)
    check("alerts: a refused value stays marked, with a red toast", not hidden() and "Not saved" in page.text_content("#toasts"), page.text_content("#toasts"))
    red = page.locator(".toast.crit").last
    check("refused save: the toast gives the reason", "1 to 60" in red.text_content(), red.text_content())
    t, d = red.bounding_box(), page.locator("#dirtybar").bounding_box()
    check("toast does not cover the unsaved bar", t["y"] + t["height"] <= d["y"] + 1, (t, d))
    page.click("#dirtybar [data-db=discard]")
    # a connection tile
    page.click('[data-conn-open="0"]')
    page.fill("#conn-form fieldset.open [data-conn=PIHOLE_1_DESC]", "Test box")
    check("connections: typing marks the tile", not hidden())
    page.click("#conn-form fieldset.open [data-save-conn]")
    time.sleep(2)
    check("connections: Save clears the mark", hidden() and page.input_value("#conn-form [data-conn=PIHOLE_1_DESC]") == "Test box", page.text_content("#dirtybar"))
    check("settings flow: no script errors", not errors, errors[:4])
    ctx.close()


def features(browser, app, state):
    errors: list[str] = []
    ctx = browser.new_context(viewport={"width": 1600, "height": 950}, storage_state=state, permissions=["clipboard-read", "clipboard-write"])
    page = ctx.new_page()
    watch(page, errors)
    count = "() => document.querySelectorAll('%s > *').length"
    go(page, app, "radar")
    try:
        page.wait_for_function(count % "#rd-pulses", timeout=20000)
        check("radar: pulses on the Radar page", True)
    except Exception:
        check("radar: pulses on the Radar page", False, "no pulse drawn")
    stray = page.evaluate("() => [...document.querySelectorAll('#rd-pulses circle')].filter(c => +c.getAttribute('cx') < 80 && +c.getAttribute('cy') > 400).length")
    check("radar: no dot in the lower left corner", stray == 0, stray)
    page.click("#rd-scope .md-btn")
    page.fill("#rd-scope .md-search input", "germ")
    check("radar: country search filters", page.locator("#rd-scope .md-list .md-row").count() == 1, page.locator("#rd-scope .md-list .md-row").count())
    page.locator("#rd-scope .md-list input").first.check()
    page.fill("#rd-scope .md-search input", "switz")
    page.locator("#rd-scope .md-list input").first.check()
    check("radar: two countries show '2 selected'", page.text_content("#rd-scope .md-sum") == "2 selected", page.text_content("#rd-scope .md-sum"))
    page.locator("#rd-scope [data-all]").check()
    page.click("h2.big >> nth=0") if page.locator(".panel[data-panel=radar] h2.big").count() else page.keyboard.press("Escape")
    go(page, app, "overview")
    page.select_option(".mapstyle >> nth=0", "radar")
    try:
        page.wait_for_function(count % "#ov-pulses", timeout=20000)
        check("radar: pulses on the Overview map", True)
    except Exception:
        check("radar: pulses on the Overview map", False, "no pulse drawn")
    page.click('.panel[data-panel="overview"] [data-wl-act="edit"]')
    check("overview: radar settings bar while editing", page.is_visible("#ov-radar-set"))
    page.click('.panel[data-panel="overview"] [data-wl-act="done"]')
    check("overview: radar settings bar gone after Done", not page.is_visible("#ov-radar-set"))
    page.select_option(".mapstyle >> nth=0", "shaded")
    # layout editor: hide, resize with the grip, persist, reset
    go(page, app, "pihole")
    page.click('.panel[data-panel="pihole"] [data-wl-act="edit"]')
    card = page.locator('[data-widget="phctl"]')
    card.scroll_into_view_if_needed()
    before = card.bounding_box()
    grip = card.locator(".wl-grip")
    grip.scroll_into_view_if_needed()
    g = grip.bounding_box()
    page.mouse.move(g["x"] + 5, g["y"] + 5)
    page.mouse.down()
    page.mouse.move(g["x"] - 550, g["y"] + 90, steps=12)
    page.mouse.up()
    after = card.bounding_box()
    check("layout: grip changes width and height", after["width"] < before["width"] - 200 and after["height"] > before["height"] + 40, (before, after))
    page.click('.panel[data-panel="pihole"] [data-wl-act="done"]')
    time.sleep(1)
    page.reload()
    time.sleep(2.5)
    again = page.locator('[data-widget="phctl"]').bounding_box()
    check("layout: size survives a reload", abs(again["width"] - after["width"]) < 5, (after, again))
    bad = page.evaluate(OVERFLOW)
    check("layout: resized page still fits", not bad, bad)
    page.click('.panel[data-panel="pihole"] [data-wl-act="edit"]')
    page.click('.panel[data-panel="pihole"] [data-wl-act="reset"]')
    page.get_by_role("button", name="Reset", exact=True).click()
    time.sleep(.8)
    check("layout: reset restores full width", page.locator('[data-widget="phctl"]').bounding_box()["width"] > before["width"] - 5)
    # pause/refresh several times: the cards must stay wide
    widths = []
    for _ in range(4):
        page.reload()
        time.sleep(1.8)
        widths += page.evaluate("() => [...document.querySelectorAll('#ph-nodes .node')].map(e => Math.round(e.getBoundingClientRect().width))")
    check("pihole: cards keep their width over reloads", len(widths) == 8 and min(widths) > 400, widths)
    # lists: click to copy
    go(page, app, "lists")
    code = page.locator("code.copyurl").first
    code.click()
    clip = page.evaluate("() => navigator.clipboard.readText().catch(() => '')")
    check("lists: click copies the address", code.text_content() == clip and clip.startswith("http"), (clip, code.text_content()))
    check("lists: no Copy buttons", page.locator("button[data-copy]").count() == 0)
    # rules: tags dropdown
    go(page, app, "rules")
    check("rules: group hidden with one group", not page.is_visible("#rl-groupf"))
    page.click("#rl-tags .md-btn")
    page.locator("#rl-tags .md-list input").first.check()
    page.fill("#rl-tags .md-new input", "Fresh")
    page.click("#rl-tags [data-ok]")
    check("rules: two tags show '2 selected'", page.text_content("#rl-tags .md-sum") == "2 selected", page.text_content("#rl-tags .md-sum"))
    box = page.locator("#rl-tags .md-list input").first.bounding_box()
    row = page.locator("#rl-tags .md-list .md-row").first.bounding_box()
    check("rules: checkbox sits left in the row", box["x"] - row["x"] < 20 and box["width"] < 24, (box, row))
    check("features: no script errors", not errors, errors[:4])
    ctx.close()


def preferences(browser, app, state):
    errors: list[str] = []
    ctx = browser.new_context(viewport={"width": 1500, "height": 950}, storage_state=state)
    page = ctx.new_page()
    watch(page, errors)
    go(page, app, "settings", "prefs")
    page.select_option("#pf-theme", "dark")
    page.select_option("#pf-density", "compact")
    page.select_option("#pf-palette", "teal")
    page.select_option("#pf-start", "rules")
    time.sleep(1.5)
    check("prefs: choosing does not count as unsaved change", page.eval_on_selector("#dirtybar", "e => e.hidden"))
    # a second, clean browser of the same user gets the same look
    other = browser.new_context(viewport={"width": 1500, "height": 950}, storage_state={"cookies": state["cookies"], "origins": []})
    p2 = other.new_page()
    watch(p2, errors)
    p2.goto(app.url + "/")
    time.sleep(3)
    got = p2.evaluate("() => [document.documentElement.dataset.theme, document.documentElement.dataset.density, document.getElementById('palette').value, location.hash]")
    check("prefs: follow the account to another browser (theme, density, colours, start page)", got == ["dark", "compact", "teal", "#rules"], got)
    # a new browser must show the start page at once, never the overview first
    fresh = browser.new_context(viewport={"width": 1500, "height": 950}, storage_state={"cookies": state["cookies"], "origins": []})
    fresh.add_init_script("""window.__tabs = []; new MutationObserver(() => { const t = document.body && document.body.dataset.tab;
        if (t && window.__tabs.at(-1) !== t) window.__tabs.push(t); }).observe(document, {subtree: true, childList: true, attributes: true});""")
    p4 = fresh.new_page()
    watch(p4, errors)
    p4.goto(app.url + "/")
    time.sleep(3)
    seen = p4.evaluate("window.__tabs")
    check("prefs: start page opens without showing the overview first", seen == ["rules"], seen)
    p4.goto(app.url + "/#radar")
    time.sleep(1)
    check("prefs: an address with a page wins over the start page", p4.evaluate("document.body.dataset.tab") == "radar")
    fresh.close()
    other.close()
    # Ctrl+K: go to a page, save a view, open it again, delete it
    go(page, app, "rules")
    page.fill("#rl-q", "bad")
    page.keyboard.press("Control+k")
    check("Ctrl+K opens the palette", page.locator("#cmdk[open]").count() == 1)
    page.fill("#cmdk-q", "My bad rules")
    page.locator("#cmdk-list li", has_text="Save this view").click()
    time.sleep(1)
    page.fill("#rl-q", "")
    page.keyboard.press("Control+k")
    page.fill("#cmdk-q", "radar")
    page.keyboard.press("Enter")
    time.sleep(1)
    check("Ctrl+K: Enter goes to the page", page.evaluate("location.hash") == "#radar", page.evaluate("location.href"))
    page.keyboard.press("Meta+k")
    page.fill("#cmdk-q", "bad rules")
    page.keyboard.press("Enter")
    time.sleep(1.5)
    check("saved view restores page and filter", page.evaluate("location.hash") == "#rules" and page.input_value("#rl-q") == "bad" and page.locator("#rl-table tbody tr").count() == 1,
          (page.evaluate("location.hash"), page.input_value("#rl-q")))
    page.keyboard.press("Control+k")
    page.fill("#cmdk-q", "tracker.example")
    check("Ctrl+K offers a lookup for a domain", page.locator("#cmdk-list li").first.text_content().startswith("Look up"), page.locator("#cmdk-list li").first.text_content())
    page.keyboard.press("Escape")
    check("Escape closes the palette", page.locator("#cmdk[open]").count() == 0)
    page.evaluate("document.body.classList.add('ro')")
    page.keyboard.press("Control+k")
    names = page.locator("#cmdk-list li span:first-child").all_text_contents()
    check("read-only user is not offered admin pages or rebuild", not {"Radar", "Rules", "Logs", "Rebuild lists now"} & set(names), names)
    page.keyboard.press("Escape")
    page.evaluate("document.body.classList.remove('ro')")
    go(page, app, "settings", "prefs")
    check("prefs: saved view listed", "My bad rules" in page.text_content("#pf-views"), page.text_content("#pf-views"))
    page.click("[data-view-del]")
    time.sleep(1)
    check("prefs: view deleted", "No saved views" in page.text_content("#pf-views"), page.text_content("#pf-views"))
    page.keyboard.press("Control+k")
    page.screenshot(path="/tmp/ui/shots/prefs-palette.png")
    page.keyboard.press("Escape")
    go(page, app, "settings", "prefs")
    page.screenshot(path="/tmp/ui/shots/prefs-page.png")
    # radar switches survive a fresh browser; the top bar stays in one row
    go(page, app, "radar")
    page.check("#rd-live")
    page.select_option("#rd-trails", "0")
    time.sleep(1.5)
    other = browser.new_context(viewport={"width": 1150, "height": 850}, storage_state={"cookies": state["cookies"], "origins": []})
    p3 = other.new_page()
    watch(p3, errors)
    p3.goto(app.url + "/#radar")
    time.sleep(3)
    got = p3.evaluate("() => [document.getElementById('rd-live').checked, document.getElementById('rd-trails').value]")
    check("prefs: radar live and trails follow the account", got == [True, "0"], got)
    for width in (1600, 1150):
        p3.set_viewport_size({"width": width, "height": 850})
        time.sleep(.5)
        tops = p3.evaluate("() => ['theme', 'cmdk-open', 'account-link'].map(i => document.getElementById(i)).filter(Boolean).map(e => Math.round(e.getBoundingClientRect().top))")
        check(f"top bar buttons in one row at {width} px", max(tops) - min(tops) <= 3, tops)
    other.close()
    go(page, app, "radar")
    page.uncheck("#rd-live")
    page.select_option("#rd-trails", "1")
    time.sleep(1.5)
    # unsaved bar must not hide the end of the page
    go(page, app, "settings", "general")
    page.fill("#set-allow", "x.example")
    page.evaluate("() => scrollTo(0, document.body.scrollHeight)")
    time.sleep(.5)
    foot = page.evaluate("() => [document.querySelector('main').lastElementChild.getBoundingClientRect().bottom, document.querySelector('[data-subpanel=general] > :last-child').getBoundingClientRect().bottom, document.getElementById('dirtybar').getBoundingClientRect().top]")
    check("unsaved bar leaves the last card reachable", foot[1] <= foot[2], foot)
    page.screenshot(path="/tmp/ui/shots/prefs-unsavedbar.png")
    page.click("#dirtybar [data-db=discard]")
    # back to the defaults, so that later groups start clean
    go(page, app, "settings", "prefs")
    for k, v in (("theme", "auto"), ("density", "comfortable"), ("palette", "red"), ("start", "overview")):
        page.select_option("#pf-" + k, v)
    time.sleep(1.5)
    check("preferences: no script errors", not errors, errors[:4])
    ctx.close()


def main():
    SHOTS.mkdir(parents=True, exist_ok=True)
    only = sys.argv[1:]
    app = App(delay=0.05)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox", "--no-proxy-server"])
            ctx = browser.new_context()
            login(ctx.new_page(), app)
            state = ctx.storage_state()
            ctx.close()
            for fn in (pages, slow_scripts, settings_flow, features, preferences):
                if only and fn.__name__ not in only:
                    continue
                try:
                    fn(browser, app, state)
                except Exception as e:  # a broken step is a failure, the other groups still run
                    traceback.print_exc()
                    check(f"{fn.__name__} ran to the end", False, str(e)[:400])
            browser.close()
    finally:
        app.close()
    bad = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(bad)} ok, {len(bad)} failed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
