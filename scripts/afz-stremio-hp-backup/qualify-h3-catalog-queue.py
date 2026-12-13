"""Qualify H3's Windows catalog listener during simultaneous Stremio row requests.

Uses isolated loopback listeners. The old and new local tests submit the same
eight anonymous requests before accepting any connections. The functional
canary uses the approved HP read routes. No private URLs are printed.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import http.client
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import threading
import urllib.request

ROOT = Path(r"C:\Users\Faiz\AppData\Local\AFZ\ONN-Internet-20261017")
WORK = Path(r"C:\Users\Faiz\AppData\Local\AFZ\NuvioH3\catalog-error-20261206\internet-relay")
STAGE = WORK / "queue-check"
BEFORE = "f360f9bbc45e57b25d235d55355afe4684884a22e3d3e3474432b2e291075c85"
KEYS = ["movie/afz_local_ready", "series/afz_local_series_ready", "movie/afz_for_you",
        "movie/netflix_top_movies_ca", "movie/netflix_top_thrillers_ca",
        "movie/available_now", "movie/new_digital", "movie/afz_hindi"]


def load_module(path):
    spec = importlib.util.spec_from_file_location("relay", path)
    code = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(code)
    return code


def check_waiting(code):
    # Model eight simultaneous arrivals before the first accept. No upstream.
    gateway = code.Gateway("a" * 43, "https://example.org")
    server = code.make_server("127.0.0.1", 0, gateway)
    queued = []
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    try:
        for _ in KEYS:
            c = http.client.HTTPConnection(*server.server_address, timeout=.4)
            try:
                c.request("GET", "/manifest.json")
                queued.append(c)
            except (TimeoutError, ConnectionRefusedError, ConnectionResetError):
                c.close()
        worker.start()
        for c in queued:
            c.sock.settimeout(3)
            r = c.getresponse()
            assert r.status == 404
            r.read()
        return len(queued)
    finally:
        for c in queued:
            c.close()
        if worker.is_alive():
            server.shutdown()
            worker.join(timeout=3)
        server.server_close()


def check_catalog(code, cfg):
    gate = code.Gateway(cfg["token"], cfg["publicOrigin"], cfg["upstream"])
    server = code.make_server("127.0.0.1", 0, gate)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        def fetch(key):
            conn = http.client.HTTPConnection(*server.server_address, timeout=18)
            try:
                conn.request("GET", "/"+cfg["token"]+"/catalog/"+key+".json",
                             headers={"Origin":"https://web.stremio.com"})
                r = conn.getresponse()
                assert r.status == 200 and r.headers["Access-Control-Allow-Origin"] == "*"
                items = json.load(r)["metas"]
                assert isinstance(items,list)
                if key == "movie/afz_local_ready":
                    assert all(i.get("poster") for i in items)
                    with urllib.request.urlopen(cfg["upstream"]+"/catalog/"+key+".json",timeout=10) as direct:
                        assert [i["id"] for i in items] == [i["id"] for i in json.load(direct)["metas"]]
                return len(items)
            finally:
                conn.close()
        with ThreadPoolExecutor(8) as pool:
            counts = list(pool.map(fetch, KEYS))
        assert counts[0] == 24 and counts[-1] > 0
        return dict(zip(KEYS,counts))
    finally:
        server.shutdown()
        worker.join(timeout=3)
        server.server_close()


def main():
    assert __debug__
    source = (ROOT/"gateway.py").read_bytes()
    assert hashlib.sha256(source).hexdigest() == BEFORE
    cfg = json.loads((ROOT/"gateway-private.json").read_text(encoding="utf-8-sig"))
    assert cfg["port"]==19088 and cfg["upstream"]=="https://hpenvy.tailc9bb62.ts.net:8448"
    decl = b"class BoundedHTTPServer(ThreadingHTTPServer):\n"
    assert source.count(decl) == 1 and b"request_queue_size" not in source
    patch = decl + b"    request_queue_size = 32  # Pending accepts only. Keep worker and upstream caps.\n"
    candidate = source.replace(decl,patch)
    STAGE.mkdir(exist_ok=True)
    for name,data in [("gateway.before.py",source), ("gateway.py",candidate),
                      ("test_gateway.py",(ROOT/"test_gateway.py").read_bytes()),
                      ("test_hp_posters.py",(WORK/"poster-check"/"test_hp_posters.py").read_bytes())]:
        f=STAGE/name
        if not f.exists():
            f.write_bytes(data)
        assert f.read_bytes()==data
    tests = subprocess.run([sys.executable,"-B","-m","unittest","discover","-v"],
                            cwd=STAGE,capture_output=True,timeout=45)
    (STAGE/"tests.log").write_bytes(tests.stdout + tests.stderr)
    n = sum(line.startswith(b"test_") for line in tests.stderr.splitlines())
    assert tests.returncode == 0 and n >= 35
    old = load_module(STAGE/"gateway.before.py")
    new = load_module(STAGE/"gateway.py")
    before = check_waiting(old)
    after = check_waiting(new)
    assert after == len(KEYS)
    counts = check_catalog(new,cfg)
    result = dict(testedUtc=datetime.now(timezone.utc).isoformat(),passed=True,
                  beforeSha=BEFORE,candidateSha=hashlib.sha256(candidate).hexdigest(),
                  previousQueue=old.BoundedHTTPServer.request_queue_size,
                  candidateQueue=new.BoundedHTTPServer.request_queue_size,
                  simultaneousRequests=len(KEYS),previousAccepted=before,nowAccepted=after,
                  tests=n,anonymousStillDenied=True,counts=counts,readyOrderPreserved=True)
    (STAGE/"results.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        import traceback
        print(json.dumps(dict(passed=False, error=type(e).__name__,
                              line=traceback.extract_tb(e.__traceback__)[-1].lineno)))
        raise SystemExit(1)
