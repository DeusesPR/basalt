"""Exercise the compiled Windows gate on random loopback ports, without a GPU model.

Run with Python 3.12 or later and the gate exe path as the first argument.
The mock responds through the same router process tree used in production.
"""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import venv
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

http = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def wait_until(predicate, seconds=12):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if predicate():
            return
        time.sleep(.05)
    raise AssertionError("Timed out waiting for " + repr(predicate))


def unused(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def server():
    root = Path.cwd()
    with open(root / "boots", "a") as out:
        out.write(str(os.getpid()) + "\n")

    class Backend(BaseHTTPRequestHandler):
        def reply(self, data):
            buf = json.dumps(data).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(buf)))
            self.end_headers()
            self.wfile.write(buf)

        def do_GET(self):
            if (root / "miss_health").exists():
                self.send_error(503)
                return
            self.reply(dict(service="basalt", loaded=(root / "loaded").exists()))

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/load":
                time.sleep(.15)
                (root / "loaded").touch()
            elif self.path == "/unload":
                with open(root / "unloads", "a") as f:
                    f.write("save\n")
                (root / "draining").touch()
                wait_until(lambda: not (root / "hold_save").exists(), 20)
                (root / "loaded").unlink(missing_ok=True)
            elif self.path == "/v1/vram":
                with open(root / "reserves", "a") as f:
                    f.write(json.dumps(data["reserve_mib"]) + "\n")
            else:
                assert (root / "loaded").exists()
                (root / "responding").touch()
                wait_until(lambda: not (root / "hold_answer").exists(), 20)
                return self.reply({"echo": data["request"]})
            self.reply({"status": "ok"})

    port = int(sys.argv[sys.argv.index("--port") + 1])
    ThreadingHTTPServer(("127.0.0.1", port), Backend).serve_forever()


def run(exe, root):
    venv.EnvBuilder(with_pip=False).create(root / ".venv")
    (root / "serve").mkdir()
    (root / "serve" / "__init__.py").touch()
    (root / "serve" / "server.py").write_bytes(Path(__file__).read_bytes())
    port = free_port()
    backend = free_port()
    assert port != backend
    config = root / "local.cfg"
    config.write_text(f"""listen=127.0.0.1:{port}
engine_port={backend}
basalt_dir={root}
engine={exe}
model={exe}
alias=qwen4
log_dir={root}
fast_ram_mib=999999
shared_args=--stub
need_free_ram_mib=1
share_min_free_vram_mib=1
ready_free_vram_mib=1
yield_free_vram_mib=0
yield_min_free_ram_mib=0
busy_load_percent=0
yield_load_percent=0
yield_extra_vram_mib=0
check_seconds=1
park_seconds=2
park_free_vram_mib=6528
""", encoding="utf-8")

    def request(path, body=None, code=200):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/" + path, data=data,
                                     headers={"Content-Type": "application/json"})
        try:
            response = http.open(req, timeout=25)
        except urllib.error.HTTPError as e:
            response = e
        with response:
            result = json.load(response)
            assert response.status == code, (path, response.status, result)
            return result

    def chat(n):
        return request("v1/chat/completions", {"request": n})["echo"]

    def status():
        return request("gate/status")

    proc = subprocess.Popen([str(exe), str(config)], cwd=root, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        wait_until(lambda: not unused(port))
        assert request("health")["engine"] == "off"
        assert request("v1/models")["data"][0]["id"] == "qwen4"
        assert request("v1/models/qwen4")["id"] == "qwen4"
        request("metrics", code=404)
        request("v1/unrecognized", {}, 404)
        request("v1/chat/completions", code=404)
        assert unused(backend) and not (root / "boots").exists()
        with ThreadPoolExecutor(4) as pool:
            (root / "hold_answer").touch()
            first = pool.submit(chat, 1)
            second = pool.submit(chat, 2)
            wait_until(lambda: (root / "responding").exists())
            request("gate/unload", {}, 409)
            (root / "hold_answer").unlink()
            assert [first.result(), second.result()] == [1, 2]
            assert status()["memoryMode"] == "shared"
            assert len((root / "boots").read_text().splitlines()) == 1
            wait_until(lambda: status()["parked"])
            assert chat(3) == 3 and not status()["parked"]
            assert (root / "reserves").read_text().splitlines() == ["6528", "null"]
            (root / "hold_save").touch()
            unloading = pool.submit(request, "gate/unload", {})
            wait_until(lambda: (root / "draining").exists())
            waiting = pool.submit(chat, 4)
            time.sleep(.4)
            assert status()["state"] == "stopping" and not waiting.done()
            assert len((root / "boots").read_text().splitlines()) == 1
            (root / "hold_save").unlink()
            unloading.result()
            assert waiting.result() == 4
            assert len((root / "boots").read_text().splitlines()) == 2
            (root / "miss_health").touch()
            request("gate/unload", {}, 503)
            assert status()["state"] == "stopping"
            (root / "miss_health").unlink()
            wait_until(lambda: status()["state"] == "off")
            assert unused(backend)
            assert (root / "unloads").read_text().splitlines() == ["save", "save"]
            # Refuse an occupied port without controlling or killing its listener.
            with socket.socket() as other:
                other.bind(("127.0.0.1", backend))
                other.listen()
                request("gate/load", {}, 503)
                assert status()["state"] == "off"
            assert request("gate/load", {})["state"] == "ready"
    except Exception:
        for name in ("qwen-gate.log", "desktop-server.log"):
            if (root / name).is_file():
                print((root / name).read_text(errors="replace")[-1500:])
        raise
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        wait_until(lambda: unused(backend))
    print("PASS: cold race, metadata, busy unload, park/resume, draining race, health failure, port conflict, job release")


if __name__ == "__main__":
    if "--lazy" in sys.argv:
        server()
    else:
        with tempfile.TemporaryDirectory(prefix="Basalt gate ") as d:
            run(Path(sys.argv[1]).resolve(), Path(d))
