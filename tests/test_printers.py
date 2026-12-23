"""PrusaLink / OctoPrint / Moonraker uploads against a mock server: right URL, key header, never starts a print."""
import json, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import pytest
from crabville import printers, settings

SEEN = []


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _do(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n)
        SEEN.append((self.command, self.path, dict(self.headers), body))
        code = 409 if "dup" in self.path else 401 if self.headers.get("X-Api-Key") != "secret" and "version" in self.path else 200
        out = json.dumps({"hostname": "mock", "text": "OctoPrint 1.x"}).encode()
        self.send_response(code); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
    do_GET = do_PUT = do_POST = _do


@pytest.fixture(scope="module")
def host():
    s = HTTPServer(("127.0.0.1", 0), Mock)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"127.0.0.1:{s.server_port}"
    s.shutdown()


def rec(host, typ, pid="t1"):
    settings.ensure_dirs(); settings.set_key(pid, "secret")
    return dict(id=pid, name="T", type=typ, host=host, storage="usb", profile="x")


def test_prusalink_put_never_starts(host, tmp_path):
    f = tmp_path / "a.bgcode"; f.write_bytes(b"GCDE")
    SEEN.clear(); r = printers.send(rec(host, "prusalink"), str(f), "crab_x.bgcode")
    m, path, h, body = SEEN[-1]
    assert r["ok"] and m == "PUT" and path == "/api/v1/files/usb/crab_x.bgcode" and body == b"GCDE"
    assert h["X-Api-Key"] == "secret" and h["Print-After-Upload"] == "?0" and h["Overwrite-File"] == "?0"


def test_octoprint_multipart_no_print(host, tmp_path):
    f = tmp_path / "a.gcode"; f.write_bytes(b"G1 X1")
    SEEN.clear(); printers.send(rec(host, "octoprint"), str(f), "crab_x.gcode")
    m, path, h, body = SEEN[-1]
    assert m == "POST" and path == "/api/files/local" and b'name="print"\r\n\r\nfalse' in body and b"G1 X1" in body and h["X-Api-Key"] == "secret"


def test_moonraker_multipart_no_print(host, tmp_path):
    f = tmp_path / "a.gcode"; f.write_bytes(b"G1 X1")
    SEEN.clear(); printers.send(rec(host, "moonraker"), str(f), "crab_x.gcode")
    m, path, h, body = SEEN[-1]
    assert path == "/server/files/upload" and b'name="print"\r\n\r\nfalse' in body


def test_binary_gcode_refused_for_octoprint(host, tmp_path):
    f = tmp_path / "a.bgcode"; f.write_bytes(b"GCDE")
    with pytest.raises(RuntimeError, match="do not take"):
        printers.send(rec(host, "octoprint"), str(f), "x.bgcode")


def test_duplicate_file_message(host, tmp_path):
    f = tmp_path / "a.bgcode"; f.write_bytes(b"GCDE")
    with pytest.raises(RuntimeError, match="already has"):
        printers.send(rec(host, "prusalink"), str(f), "dup.bgcode")


def test_test_button(host):
    r = rec(host, "prusalink")
    assert printers.test(r)["ok"]
    settings.set_key("t1", "wrong")
    assert "refused" in printers.test(r)["message"]


def test_host_validation():
    for bad in ("", "http://user:pw@h", "http://h/path", "ftp://h"):
        with pytest.raises(ValueError):
            printers.base_url(dict(host=bad))
    assert printers.base_url(dict(host="192.168.1.5")) == "http://192.168.1.5"
    assert printers.base_url(dict(host="http://p.local:7125/")) == "http://p.local:7125"


def test_remote_name_short():
    n = printers.remote_name("261223-164107-c3bf", "plate 1 - Crab T1 + C1 + pins 2x7.9.bgcode", ".bgcode")
    assert n.endswith(".bgcode") and len(n) <= 60 and n.startswith("crab_1223")
