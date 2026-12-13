"""Check the installed AFZ Internet relay from H3 without printing its private URLs."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(r"C:\Users\Faiz\AppData\Local\AFZ\ONN-Internet-20261017")
WORK = Path(r"C:\Users\Faiz\AppData\Local\AFZ\NuvioH3\catalog-error-20261206\internet-relay")
UPSTREAM = "https://hpenvy.tailc9bb62.ts.net:8448"
APP_ID = "com.afzengineering.releasecatalog.internet"
ORIGIN = "https://web.stremio.com"


def read(base, path):
    request = Request(base + "/" + path, headers={"Origin": ORIGIN, "Accept": "application/json"})
    with urlopen(request, timeout=20) as response:
        if response.status != 200 or response.headers.get("Access-Control-Allow-Origin") != "*":
            raise ValueError("Unexpected HTTP response or CORS policy")
        return json.load(response)


def verify():
    cfg = json.loads((ROOT / "gateway-private.json").read_text(encoding="utf-8-sig"))
    if cfg["publicOrigin"] != "https://desktop-h3r6cqn.tailc9bb62.ts.net" or cfg["port"] != 19088:
        raise ValueError("Relay address changed")
    base = cfg["publicOrigin"] + "/" + cfg["token"]
    local = "http://127.0.0.1:19088/" + cfg["token"]
    manifest = read(base, "manifest.json")
    if manifest.get("id") != APP_ID or read(local, "manifest.json").get("id") != APP_ID:
        raise ValueError("Unexpected add-on ID")
    try:
        with urlopen("http://127.0.0.1:19088/manifest.json", timeout=4):
            raise ValueError("Anonymous manifest request was accepted")
    except HTTPError as error:
        if error.code != 404:
            raise
    rows = [c for c in manifest["catalogs"] if "search" not in c["id"]
            and not any(x.get("isRequired") for x in c.get("extra", []))]
    ids = {c["id"] for c in rows}
    if not {"afz_local_ready", "afz_local_series_ready", "afz_for_you", "netflix_top_movies_ca",
            "netflix_top_thrillers_ca", "available_now", "new_digital", "afz_hindi",
            "afz_trending_movies"}.issubset(ids):
        raise ValueError("Missing catalog from the reported screen")
    def check(c):
        path = "catalog/{}/{}.json".format(c["type"], c["id"])
        start = time.monotonic()
        try:
            metas = read(base, path)["metas"]
            if not isinstance(metas, list):
                raise ValueError("Invalid catalog response")
            result = dict(id=c["id"], status=200, count=len(metas),
                          seconds=round(time.monotonic()-start, 2))
            if c["id"] == "afz_local_ready":
                keys = [item["id"] for item in metas]
                result["sameReadyList"] = bool(keys) and all(
                    keys == [item["id"] for item in read(route, path)["metas"]]
                    for route in (UPSTREAM, local))
            return result
        except Exception as exc:
            return dict(id=c["id"], error=type(exc).__name__, status=getattr(exc, "code", None))
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(check, rows))
    out = dict(checkedUtc=datetime.now(timezone.utc).isoformat(), manifestId=APP_ID,
               catalogCount=len(manifest["catalogs"]), anonymousLoopbackStatus=404,
               publicRows=results, passed=all(x["status"] == 200 and
               x.get("sameReadyList", True) for x in results))
    (WORK / "verified-public.json").write_text(json.dumps(out, indent=2)+"\n", encoding="utf-8")
    return out


if __name__ == "__main__":
    try:
        result = verify()
    except Exception as error:
        print(json.dumps(dict(passed=False, error=type(error).__name__,
                              status=getattr(error, "code", None))))
        raise SystemExit(1)
    print(json.dumps(result))
    raise SystemExit(0 if result["passed"] else 1)
