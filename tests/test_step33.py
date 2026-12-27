"""0.21.2: static checks of the UI files (multi-select dropdowns, click-to-copy, group field)."""
from pathlib import Path

W = Path(__file__).resolve().parent.parent / "web"


def test_ui_files():
    html = (W / "index.html").read_text()
    assert "/static/multidrop.js" in html and (W / "multidrop.js").exists()
    assert 'id="rl-tags"' in html and 'id="rl-groupf"' in html and 'id="rl-note"' not in html
    assert '<select id="rd-scope"' not in html
    app = (W / "app.js").read_text()
    assert "Click to copy" in app and ">Copy</button>" not in app
    assert "a.btn { display: inline-flex; }" in (W / "style.css").read_text()
    p5 = (W / "panels5.js").read_text()
    assert "R.show" in p5 and "onRadar" in p5


def test_no_home_dropdown_and_overview_settings():
    html = (W / "index.html").read_text()
    assert 'id="rd-home"' not in html and 'id="ov-radar-set"' in html and 'id="ov-scope"' in html


def test_settings_ux_files():
    assert "/static/settingsux.js" in (W / "index.html").read_text()
    js = (W / "settingsux.js").read_text()
    assert "window.WW.toast" in js and "beforeunload" in js and "dirtybar" in js
    assert "#dirtybar" in (W / "style.css").read_text()
