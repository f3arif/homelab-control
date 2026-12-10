#!/usr/bin/env python3
"""Recognize the verified Sony TV without changing AFZ edge code or hardening.

Uses a read-only Compose policy mount. Keeps the original image and all other
configuration. Canary HTTP evidence is required before the edge is recreated.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time
import urllib.request

BASE = Path("/home/coolyo/afz-nuvio-edge-20261015")
ROOT = Path("/home/coolyo/AFZ/Recovery/sony-afz-playback-365")
NAME = "afz-nuvio-edge-tv"
SONY = "100.105.28.110"
OVERRIDE = BASE / "compose.sony-device-policy-365.yaml"
POLICY = BASE / "app/device-policy.sony-365.json"
IMAGE = "sha256:0e109904539289904f09ae70d976a324adf1835831f55901f065749b51b1c281"

def run(args, timeout=30):
    p = subprocess.run(args, cwd=BASE, capture_output=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError(p.stderr.decode(errors="replace")[:500])
    return p.stdout

def compose(files, args, timeout=30):
    cmd = ["docker", "compose"]
    for f in files:
        cmd += ["-f", str(f)]
    return run(cmd + args, timeout)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def http(path, sony=False, timeout=20):
    req = urllib.request.Request("http://127.0.0.1:18802/"+path,
              headers={"X-Forwarded-For": SONY if sony else "100.77.196.70"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r), dict(r.headers)

def wait_health():
    deadline = time.monotonic()+100
    while time.monotonic() < deadline:
        try:
            health, _ = http("health", timeout=2)
            if health.get("ok"):
                return
        except Exception:
            pass
        time.sleep(1)
    raise RuntimeError("Edge did not become healthy")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    ROOT.mkdir(parents=True, exist_ok=True)
    info = json.loads(run(["docker", "inspect", NAME]))[0]
    assert info["Image"] == IMAGE, "Deployment image drift"
    assert info["HostConfig"]["ReadonlyRootfs"], "Read-only hardening drift"
    files = [Path(p) for p in info["Config"]["Labels"][
        "com.docker.compose.project.config_files"].split(",")]
    assert all(p.parent == BASE for p in files)
    if OVERRIDE in files:
        print("Sony policy override already active")
        return
    original = run(["docker", "exec", NAME, "cat", "/app/device-policy.json"])
    current = json.loads(original)
    assert current.get("schema_version") == 1 and isinstance(current.get("tv"), list)
    assert SONY not in current.get("phone", [])
    candidate = dict(current, tv=[*current["tv"]])
    if SONY not in candidate["tv"]:
        candidate["tv"].append(SONY)
    encoded = (json.dumps(candidate, indent=2)+"\n").encode()
    backup = ROOT / "device-policy.before.json"
    if backup.exists():
        assert backup.read_bytes() == original, "Backup drift"
    else:
        backup.write_bytes(original)
    POLICY.write_bytes(encoded)
    POLICY.chmod(0o644)
    override = (
        "# Identity-verified Sony BRAVIA 4K VH2. Preserve the read-only edge.\n"
        "services:\n  edge:\n    volumes:\n"
        "      - ./app/device-policy.sony-365.json:/app/device-policy.json:ro\n"
    )
    if OVERRIDE.exists():
        assert OVERRIDE.read_text() == override, "Override drift"
    else:
        OVERRIDE.write_text(override)
    before = json.loads(compose(files, ["config", "--format", "json"]))
    after_files = files + [OVERRIDE]
    after = json.loads(compose(after_files, ["config", "--format", "json"]))
    expected = json.loads(json.dumps(before["services"]))
    expected["edge"]["volumes"] = [{
        "type": "bind", "source": str(POLICY), "target": "/app/device-policy.json",
        "read_only": True, "bind": {"create_host_path": True}
    }]
    assert after["services"] == expected, "Unexpected Compose change"
    canary = json.loads((ROOT / "canary-policy-check.json").read_text())
    assert canary["headers"].get("x-afz-device-class") == "tv"
    selected = json.loads((ROOT / "canary-selected-source.json").read_text())
    assert selected["status"] == 206 and selected["bytes"] == 65536
    ready, _ = http("catalog/movie/afz_local_ready.json")
    ready_ids = [x["id"] for x in ready["metas"]]
    assert ready_ids, "Ready catalog is empty"
    private = ROOT / "container-before.private.json"
    private.write_text(json.dumps(info))
    private.chmod(0o600)
    report = {"sonyIdentity": "Sony BRAVIA 4K VH2; Tailscale TV",
              "policyBeforeSha256": digest(original),
              "policyAfterSha256": digest(encoded),
              "imageId": IMAGE, "readOnlyPreserved": True,
              "composeOnlyChange": "edge read-only policy mount",
              "readyCountBefore": len(ready_ids), "applied": False}
    if args.apply:
        try:
            compose(after_files, ["up", "-d", "--no-deps", "--no-build",
                                 "--pull", "never", "edge"], timeout=100)
            wait_health()
            listing, headers = http("stream/movie/tt11460992.json", sony=True, timeout=40)
            assert headers.get("x-afz-device-class") == "tv", "Sony was not classified as TV"
            assert listing.get("streams"), "No TV sources"
            assert listing["streams"][0]["name"] == "AFZ Play Best"
            assert "TV optimized" in listing["streams"][0].get("title", "")
            ready_after, _ = http("catalog/movie/afz_local_ready.json")
            assert [x["id"] for x in ready_after["metas"]] == ready_ids
            active = json.loads(run(["docker", "inspect", NAME]))[0]
            assert active["HostConfig"]["ReadonlyRootfs"] and active["Image"] == IMAGE
            report.update(applied=True, readyCountAfter=len(ready_ids),
                          headers={k: v for k, v in headers.items()
                                   if k.lower().startswith("x-afz")},
                          bestTitle=listing["streams"][0]["title"])
            safe = ROOT / "sony-live-streams.private.json"
            safe.write_text(json.dumps(listing))
            safe.chmod(0o600)
        except Exception:
            compose(files, ["up", "-d", "--no-deps", "--no-build",
                            "--pull", "never", "edge"], timeout=100)
            wait_health()
            raise
    (ROOT / "policy-verification.json").write_text(json.dumps(report, indent=2)+"\n")
    print(json.dumps(report, indent=2), flush=True)

if __name__ == "__main__":
    main()
