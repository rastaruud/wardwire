"""0.16.1: sidebar navigation (static checks of the web files)."""
import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"


def _html():
    return (WEB / "index.html").read_text(encoding="utf-8")


def test_every_tab_is_in_the_sidebar_in_the_agreed_groups():
    nav = re.search(r'<nav class="tabs".*?</nav>', _html(), re.S).group(0)
    order = re.findall(r'data-tab="(\w+)"|class="grp">([^<]+)<', nav)
    flat = [a or b for a, b in order]
    assert flat == ["overview", "Watch", "pihole", "radar", "logs", "Block", "feeds", "lists", "rules", "Configure", "settings"]
    assert 'id="navtoggle"' in nav and 'id="customize"' in nav and 'id="menubtn"' in nav


def test_phone_layout_keeps_its_bar_and_hides_the_new_parts():
    css = (WEB / "style.css").read_text(encoding="utf-8")
    assert ".tabs .brandbox, .tabs .grp, .tabs .colbtn, .tabs .ic2 { display: none; }" in css      # hidden outside the desktop block
    desktop = css[css.index("@media (min-width: 701px)"):]
    assert "grid-template-columns: var(--sbw)" in desktop
    assert 'body:not([data-tab="overview"]) #customize { display: none; }' in desktop              # Customize: Overview only
    assert '.tabs a[data-tab="rules"] { display: none; }' in css                                   # not in the phone bottom bar


def test_app_js_tracks_the_tab_and_remembers_the_collapsed_menu():
    js = (WEB / "app.js").read_text(encoding="utf-8")
    assert "document.body.dataset.tab = name" in js and "ww-navmin" in js
    assert '"rules"' in js and 'TABS = ["overview"' in js


def test_menu_sheet_still_lists_rules_for_phones():
    sheet = re.search(r'<div id="menusheet".*?</div>', _html(), re.S).group(0)
    assert 'data-menu="rules"' in sheet
