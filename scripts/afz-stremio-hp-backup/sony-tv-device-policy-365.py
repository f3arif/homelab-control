#!/usr/bin/env python3
"""Add the identity-verified Sony to the existing AFZ edge TV policy.

The container reloads this JSON by mtime. No restart, stream-order algorithm,
provider setting, media or other device policy is changed. Keep this change
in the policy input at the next image rebuild. Requires ordinary Docker access.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time
import urllib.request

CONTAINER = "afz-nuvio-edge-tv"
POLICY = "/app/device-policy.json"
SONY = "100.105.28.110"
ROOT = Path.home() / "AFZ/Recovery/sony-afz-playback-365"

def docker(*args, data=None):
    return subprocess.run(["docker", *args], input=data, capture_output=True,
                          check=True, timeout=15).stdout

def digest(data):
    return hashlib.sha256(data).hexdigest()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    original = docker("exec", CONTAINER, "cat", POLICY)
    current = json.loads(original)
    assert current.get("schema_version") == 1
    assert isinstance(current.get("tv"), list)
    assert SONY not in current.get("phone", []), "Conflicting phone identity"
    candidate = dict(current)
    candidate["tv"] = [*current["tv"]]
    if SONY not in candidate["tv"]:
        candidate["tv"].append(SONY)
    encoded = (json.dumps(candidate, indent=2) + "\n").encode()
    report = {"sonyIdentity": "Sony BRAVIA 4K VH2; existing Tailscale TV peer",
              "policyBeforeSha256": digest(original),
              "policyAfterSha256": digest(encoded),
              "changed": candidate != current, "applied": False}
    ROOT.mkdir(parents=True, exist_ok=True)
    (ROOT / "device-policy.candidate.json").write_bytes(encoded)
    if args.apply and candidate != current:
        backup = ROOT / "device-policy.before.json"
        if backup.exists():
            assert backup.read_bytes() == original, "Existing backup differs"
        else:
            backup.write_bytes(original)
        writer = (
            "import pathlib,sys,hashlib,os;"
            "p=pathlib.Path(sys.argv[1]);"
            "assert hashlib.sha256(p.read_bytes()).hexdigest()==sys.argv[2];"
            "q=p.with_name(p.name+'.sony-365.tmp');"
            "q.write_bytes(sys.stdin.buffer.read());"
            "q.chmod(p.stat().st_mode&0o777);os.replace(q,p)"
        )
        docker("exec", "-i", CONTAINER, "python3", "-c", writer,
               POLICY, digest(original), data=encoded)
        report["applied"] = True
    if args.apply:
        assert json.loads(docker("exec", CONTAINER, "cat", POLICY)) == candidate
        started = time.monotonic()
        req = urllib.request.Request(
            "http://127.0.0.1:18802/stream/movie/tt11460992.json",
            headers={"X-Forwarded-For": SONY, "User-Agent": "ExoPlayerLib/2.19.1"})
        with urllib.request.urlopen(req, timeout=18) as response:
            listing = json.load(response)
            report["seconds"] = round(time.monotonic()-started, 2)
            report["headers"] = {k: v for k, v in response.headers.items()
                                 if k.lower().startswith("x-afz")}
            report["leadingRows"] = [
                {"name": s.get("name"), "title": s.get("title")}
                for s in listing.get("streams", [])[:3]]
            assert listing.get("streams"), "No sources after policy update"
        (ROOT / "sony-source-list.private.json").write_text(json.dumps(listing))
        (ROOT / "sony-source-list.private.json").chmod(0o600)
    (ROOT / "policy-verification.json").write_text(json.dumps(report, indent=2)+"\n")
    print(json.dumps(report, indent=2))

if __name__ == "__main__":
    main()
