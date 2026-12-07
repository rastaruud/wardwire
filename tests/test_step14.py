"""Step 14: UNIFI_URL_FALLBACK - second address when the first one cannot be reached."""
import json
import socket
import threading
import http.server

import pytest

from wardwire import unifi


def _server(code=200, seen=None):
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):  # noqa: N802
            if seen is not None:
                seen.append(self.headers.get("X-API-KEY"))
            body = json.dumps({"data": [{"name": "DNS Server", "group_type": "address-group", "group_members": ["10.0.0.8"]}]}).encode()
            self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body)))
            self.end_headers(); self.wfile.write(body)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _dead_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return f"http://127.0.0.1:{p}"


def test_fallback_is_used_when_primary_is_down():
    seen = []
    srv, good = _server(seen=seen)
    try:
        c = unifi.Client(_dead_port(), "", "", "default", "true", "key1", fallback_url=good)
        assert [g["name"] for g in c.groups()] == ["DNS Server"]
        assert c.using_fallback and c.url == good and seen == ["key1"]      # the key travels to the fallback too
        c.groups()
        assert seen == ["key1", "key1"]                                       # stays on the working address
    finally:
        srv.shutdown()


def test_primary_is_preferred_when_it_works():
    s1, a = _server(); s2, b = _server()
    try:
        c = unifi.Client(a, "", "", "default", "true", "k", fallback_url=b)
        c.groups()
        assert not c.using_fallback and c.url == a
    finally:
        s1.shutdown(); s2.shutdown()


def test_no_fallback_without_setting_and_no_loop_when_both_down():
    c = unifi.Client(_dead_port(), "", "", "default", "true", "k")
    with pytest.raises(OSError):
        c.groups()
    c2 = unifi.Client(_dead_port(), "", "", "default", "true", "k", fallback_url=_dead_port())
    with pytest.raises(OSError):
        c2.groups()


def test_http_error_does_not_switch_address():
    """A 401/403 from the console means the key is wrong: the other address would say the same."""
    import urllib.error
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):  # noqa: N802
            self.send_response(401); self.send_header("Content-Length", "0"); self.end_headers()
    bad = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=bad.serve_forever, daemon=True).start()
    s2, good = _server()
    try:
        c = unifi.Client(f"http://127.0.0.1:{bad.server_address[1]}", "", "", "default", "true", "k", fallback_url=good)
        with pytest.raises(urllib.error.HTTPError):
            c.groups()
        assert not c.using_fallback
    finally:
        bad.shutdown(); s2.shutdown()


def test_make_client_reads_fallback_from_env(monkeypatch):
    monkeypatch.setenv("UNIFI_URL", "https://unifi.example.lan")
    monkeypatch.setenv("UNIFI_API_KEY", "k")
    monkeypatch.setenv("UNIFI_URL_FALLBACK", "https://10.0.0.1/")
    monkeypatch.setenv("UNIFI_VERIFY_TLS", "true")
    monkeypatch.setenv("UNIFI_VERIFY_TLS_FALLBACK", "false")
    c = unifi.make_client()
    assert c.fallback_url == "https://10.0.0.1" and c._fallback_verify == "false"


def test_status_records_fallback(env, monkeypatch):
    from wardwire import build
    build.run_build(env.cfg, refresh_geo=False)
    (env.cfg.public_dir / "ips-doh.txt").write_text("# doh\n1.1.1.1/32\n")
    monkeypatch.setenv("UNIFI_GROUP", "-")
    monkeypatch.setenv("UNIFI_GROUP_DOH", "wardwire-doh-ips")
    class C:
        using_fallback = True
        def groups(self): return []
        def create_group(self, *a): pass
    r = unifi.run(env.cfg, "preview", client=C())
    assert r["via_fallback"] is True


def test_connection_values_for_fallback(env):
    from wardwire import connections
    connections.update(env.cfg, {"UNIFI_URL_FALLBACK": "https://10.0.0.1", "UNIFI_VERIFY_TLS_FALLBACK": "false"})
    with pytest.raises(connections.ConnectionsError):
        connections.update(env.cfg, {"UNIFI_URL_FALLBACK": "10.0.0.1"})        # needs https://
