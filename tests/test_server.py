"""HTTP surface: CSRF header, Host check, secrets never returned, settings/printers/profiles/library endpoints."""
import json, threading, urllib.request, urllib.error
from http.server import HTTPServer
import pytest
from crabville import server, settings


@pytest.fixture(scope="module")
def base():
    settings.ensure_dirs()
    s = HTTPServer(("127.0.0.1", 0), server.H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


def call(base, path, body=None, headers=None):
    h = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode(); h.setdefault("X-Crabville", "1")
    try:
        with urllib.request.urlopen(urllib.request.Request(base + path, data=data, headers=h), timeout=20) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read())
        except Exception: return e.code, {}


def test_post_needs_header(base):
    assert call(base, "/api/settings", {}, {"X-Crabville": "0"})[0] == 403


def test_foreign_host_refused(base):
    req = urllib.request.Request(base + "/api/settings", headers={"Host": "evil.example"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req)
    assert e.value.code == 403


def test_printer_key_is_never_returned(base):
    c, r = call(base, "/api/printers", dict(name="Shop", type="prusalink", host="10.0.0.5", key="TOPSECRET"))
    assert c == 200
    c, s = call(base, "/api/settings")
    assert "TOPSECRET" not in json.dumps(s) and s["printers"][0]["has_key"] is True
    import os
    p = settings.key_path(r["id"]); assert oct(os.stat(p).st_mode & 0o777) == "0o600"
    assert call(base, "/api/printers/delete", dict(id=r["id"]))[0] == 200 and not os.path.exists(p)


def test_printer_validation(base):
    assert call(base, "/api/printers", dict(name="", type="prusalink", host="1.2.3.4"))[0] == 400
    assert call(base, "/api/printers", dict(name="x", type="bambu", host="1.2.3.4"))[0] == 400
    assert call(base, "/api/printers", dict(name="x", type="prusalink", host="http://u:p@h"))[0] == 400


def test_profile_upload_strips_host_secrets(base):
    ini = "bed_shape = 0x0,300x0,300x300,0x300\nbinary_gcode = 0\nprinthost_apikey = LEAK\nprint_host = 1.2.3.4\n"
    c, r = call(base, "/api/profiles", dict(name="Mine", ini=ini))
    assert c == 200 and r["bed"] == [300, 300] and r["binary"] is False
    txt = open(settings.path("profiles", r["id"] + ".ini")).read()
    assert "LEAK" not in txt and "print_host" not in txt
    assert call(base, "/api/profiles", dict(name="Bad", ini="nothing"))[0] == 400
    assert call(base, "/api/profiles/delete", dict(id=r["id"]))[0] == 200
    assert call(base, "/api/profiles/delete", dict(id="prusa-mk4s-petg"))[0] == 400


def test_import_rejects_non_model(base):
    req = urllib.request.Request(base + "/api/import/upload", data=b"x", headers={"X-Crabville": "1", "X-Filename": "a.exe"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req)
    assert e.value.code == 400


def test_cannot_delete_builtin(base):
    assert call(base, "/api/library/delete", dict(id="T1"))[0] == 400
