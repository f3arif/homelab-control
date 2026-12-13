"""Qualify a read-only response overlay without changing the running edge."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import time
import urllib.request
import uuid
from datetime import datetime, timezone

HERE = Path(__file__).resolve().parent
BASE = Path("/home/coolyo/afz-nuvio-edge-20261015")
WRAPPER = HERE / "stremio_movie_cors_360.py"
OVERRIDE = HERE / "compose.stremio-movie-cors-360.yaml"
IMAGE = "sha256:0e109904539289904f09ae70d976a324adf1835831f55901f065749b51b1c281"
ORIGINAL = "4d95e4ade9889d26065925c83815f568443895996d5283df43419bce60444659"
POLICY = "ee4b42f04e3ca21da53e3bbfe72fabbbb6ae14e75ae6e2ddb9f6dadf644fce9b"
TV = "d6762731b904644a661b9a3016b1364d25f59e269c465e530722140bb9e8adfd"
WRAP = "ea23091a6a703ccfd17b872af8618bd868bfc22a808924b8be201ff15e203a00"
CONTAINER = "afz-nuvio-edge-tv"
PORT = 18802
TEST = 19862
WEB = "https://web.stremio.com"
READY = "/catalog/movie/afz_local_ready.json"


def require(test, reason):
    if not test:
        raise RuntimeError(reason)


def run(args, timeout=30, **kwargs):
    p = subprocess.run(args, cwd=BASE, capture_output=True, timeout=timeout, **kwargs)
    require(p.returncode == 0, "Local command failed: " + str(args[:2]))
    return p.stdout.decode().strip()


def compose(files, *args):
    return run(["docker", "compose"] + [s for p in files for s in ("-f", str(p))]
               + list(args), timeout=105)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inspect(name=CONTAINER):
    return json.loads(run(["docker", "inspect", name]))[0]


def verify_service(info, overlay):
    require(info["Image"] == IMAGE and info["State"]["Running"], "Edge or image drift")
    h = info["HostConfig"]
    require(h["ReadonlyRootfs"] and h["NetworkMode"] == "host"
            and info["Config"]["User"] == "1000:1000", "Runtime identity changed")
    mounts = {v["Destination"]: v for v in info["Mounts"]}
    require(len(mounts) == (2 if overlay else 1)
            and all(not v["RW"] for v in mounts.values()), "Unexpected mounts")
    root = Path("/proc", str(info["State"]["Pid"]), "root/app")
    require(sha(root/"device-policy.json") == POLICY, "Sony policy changed")
    require(sha(root/"tv_fast_v32.py") == TV, "TV code changed")
    if overlay:
        require(sha(root/WRAPPER.name) == WRAP, "Wrapper changed")


def plan():
    info = inspect()
    verify_service(info, False)
    labels = info["Config"]["Labels"]
    require(labels["com.docker.compose.config-hash"] == ORIGINAL, "Stack hash changed")
    files = [Path(f) for f in labels["com.docker.compose.project.config_files"].split(",")]
    require(len(files) == 6 and all(p.parent == BASE for p in files)
            and files[-1].name == "compose.sony-device-policy-365.yaml", "Stack changed")
    require(compose(files, "config", "--hash", "edge") == "edge "+ORIGINAL, "Inputs changed")
    require(sha(WRAPPER) == WRAP and not WRAPPER.is_symlink(), "Wrapper drift")
    require(sha(BASE/"app/device-policy.sony-365.json") == POLICY, "Policy drift")
    old = json.loads(compose(files, "config", "--format", "json"))
    stack = files + [OVERRIDE]
    new = json.loads(compose(stack, "config", "--format", "json"))
    edge = old["services"]["edge"]
    require(run(["docker", "image", "inspect", "-f", "{{.Id}}", edge["image"]]) == IMAGE,
            "Local image tag changed")
    require(edge["command"] == info["Config"]["Cmd"]
            and edge["command"][1] == "tv_fast_v32:app", "Command changed")
    edge["command"][1] = "stremio_movie_cors_360:app"
    edge["volumes"].append({"type":"bind", "source":str(WRAPPER),
                            "target":"/app/"+WRAPPER.name, "read_only":True, "bind":{}})
    require(new == old, "Overlay touched settings outside the wrapper")
    return info, files, stack, edge


def http(port, path, origin=WEB):
    req = urllib.request.Request(f"http://127.0.0.1:{port}"+path,
                                 headers={"Origin":origin} if origin else {})
    with urllib.request.urlopen(req, timeout=12) as f:
        require(f.status == 200, "Unexpected HTTP status")
        return json.load(f), f.headers.get_all("Access-Control-Allow-Origin") or []


def healthy(port, docker_health=False):
    for _ in range(80):
        try:
            if http(port, "/health", None)[0].get("ok") and (
                not docker_health or inspect()["State"]["Health"]["Status"] == "healthy"):
                return
        except OSError:
            pass
        time.sleep(1)
    raise RuntimeError("Edge failed health check")


def ready(port):
    body, cors = http(port, READY)
    ids = [r["id"] for r in body["metas"]]
    require(ids and len(set(ids)) == len(ids) and cors in (["*"],[WEB]), "Catalog check failed")
    return ids


def compare(port, ids, original):
    require(ready(port) == ids, "Ready list changed")
    counts = []
    for ref, expected in original.items():
        path = "/stream/movie/"+ref+".json"
        doc, allowed = http(port, path)
        require(allowed == [WEB] and doc == expected and doc["streams"], "Movie list failed")
        for site in (None, "https://example.org"):
            other, header = http(port, path, site)
            require(not header and other == doc, "Unexpected cross-origin response")
        counts.append(len(doc["streams"]))
    return counts


def sample(ids):
    data = {}
    for ref in (ids[0], ids[len(ids)//2], ids[-1]):
        require(ref.startswith("afzlib:") and len(ref)==31, "Need a ready local sample")
        expected, cors = http(PORT, "/stream/movie/"+ref+".json")
        require(not cors and expected["streams"], "Baseline changed")
        data[ref] = expected
    return data


def canary(info, edge, ids, original):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", TEST))
    name = "afz-stremio-360-test-" + uuid.uuid4().hex[:10]
    args = ["docker","run","--detach","--rm","--name",name,"--pull","never",
            "--read-only","--network","host","--no-healthcheck","--tmpfs","/tmp"]
    for mount in edge["volumes"]:
        args += ["--mount","type=bind,readonly,source="+mount["source"]+",target="+mount["target"]]
    for alias in info["HostConfig"].get("ExtraHosts") or []:
        args += ["--add-host",alias]
    env = dict(os.environ)
    env.update(edge["environment"])
    env.update(AFZ_TV_PREWARM_CATALOGS="", AFZ_TRAILER_PREWARM="")
    for key in set(edge["environment"]) | {"AFZ_TV_PREWARM_CATALOGS","AFZ_TRAILER_PREWARM"}:
        args += ["--env",key]
    cmd = edge["command"].copy()
    cmd[cmd.index("--port")+1] = str(TEST)
    cid = run(args + [IMAGE] + cmd, env=env)
    try:
        healthy(TEST)
        verify_service(inspect(cid),True)
        return compare(TEST,ids,original)
    finally:
        run(["docker","stop","--time","5",cid],timeout=20)


def up(files):
    compose(files,"up","-d","--no-deps","--no-build","--pull","never","edge")
    healthy(PORT, True)


def main():
    arg = argparse.ArgumentParser()
    arg.add_argument("--apply", action="store_true")
    apply = arg.parse_args().apply
    info, files, stack, edge = plan()
    ids = ready(PORT)
    original = sample(ids)
    counts = canary(info,edge,ids,original)
    out = dict(canary=True, applied=False, readyCount=len(ids), sourceCounts=counts,
               unchangedPolicy=True, unchangedSourceLists=True, webOrigin=WEB,
               otherOriginsAllowed=False, tvSourceSha256=TV, wrapperSha256=WRAP)
    if apply:
        require(plan()[0]["Id"] == info["Id"], "Deployment changed")
        require(ready(PORT)==ids, "Ready list changed before activation")
        for _ in range(3):
            require(not run(["ss","-Htn","state","established",f"( sport = :{PORT} )"]),
                    "Active edge clients")
            time.sleep(.45)
        try:
            up(stack)
            verify_service(inspect(),True)
            require(compare(PORT,ids,original)==counts, "Live browser verification failed")
            out["applied"] = True
        except BaseException:
            up(files)
            verify_service(inspect(),False)
            require(ready(PORT)==ids, "Check restored service")
            raise
    out["checkedUtc"] = datetime.now(timezone.utc).isoformat()
    report = json.dumps(out, indent=2)
    (HERE/("edge-live.json" if apply else "edge-canary.json")).write_text(report+"\n")
    print(report)


if __name__ == "__main__":
    main()
