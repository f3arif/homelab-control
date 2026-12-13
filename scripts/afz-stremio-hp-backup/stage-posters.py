"""Adapt missing poster values to HP's existing art endpoint. No other URL types."""
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import threading
import urllib.request
import urllib.error
import importlib.util

ROOT = Path(r"C:\Users\Faiz\AppData\Local\AFZ\ONN-Internet-20261017")
WORK = Path(r"C:\Users\Faiz\AppData\Local\AFZ\NuvioH3\catalog-error-20261206\internet-relay")
STAGE = WORK / "poster-check"
BASE_SHA = "ff675d1a98bb13dd9d6cbea51ba2c60926e0b7da733533f052f6ef3ff6e4625c"
HP = "https://hpenvy.tailc9bb62.ts.net:8448"

PATCH = r'''
    def fill_hp_poster(self, item):
        if self.upstream != 'https://hpenvy.tailc9bb62.ts.net:8448' or not isinstance(item, dict):
            return
        kind, vid = item.get('type'), item.get('id')
        if item.get('poster') or kind not in ('movie', 'series') or not isinstance(vid, str):
            return
        if re.fullmatch(r'tt[0-9]{5,10}', vid):
            ref = vid
        elif kind == 'movie' and re.fullmatch(r'afzlib:[0-9a-f]{24}', vid):
            ref = 'afzlib_' + vid[7:]
        else:
            return
        item['poster'] = self.base+'/art/poster/'+ref+'.jpg?media='+kind

    def hp_poster_route(self, route):
        # Only resolve the exact local-cover form. Never follow URLs in metadata.
        match = re.fullmatch(r'/art/poster/afzlib_([0-9a-f]{24})\.jpg\?media=movie', route)
        if not match or self.upstream != 'https://hpenvy.tailc9bb62.ts.net:8448':
            return route
        vid = 'afzlib:' + match[1]
        req = urllib.request.Request(self.upstream+'/meta/movie/'+vid+'.json',
                                     headers={'User-Agent':'AFZInternet/1.0','Accept-Encoding':'identity'})
        try:
            with self.opener.open(req, timeout=6) as response:
                if response.status != 200:
                    return None
                raw = response.read(1024*1024+1)
        except urllib.error.HTTPError as error:
            error.close()
            return None
        if len(raw) > 1024*1024:
            return None
        obj = json.loads(raw)
        meta = obj.get('meta') if isinstance(obj, dict) else None
        if not isinstance(meta, dict) or meta.get('id') != vid or meta.get('type') != 'movie':
            return None
        imdb = meta.get('imdb_id')
        if isinstance(imdb, str) and re.fullmatch(r'tt[0-9]{5,10}', imdb):
            return '/art/poster/'+imdb+'.jpg?media=movie'
        return None
'''


def build(source):
    def add(at, change):
        nonlocal source
        assert source.count(at) == 1
        source = source.replace(at, change+at)
    add('    def transform(self, obj, manifest=False):', PATCH+'\n')
    add('        if manifest:\n', """        if not manifest and isinstance(result, dict):
            if isinstance(result.get('metas'), list):
                for item in result['metas']:
                    self.fill_hp_poster(item)
            self.fill_hp_poster(result.get('meta'))
""")
    add("            req = urllib.request.Request(gw.upstream+route,", """            if kind == 'art':
                route = gw.hp_poster_route(route)
                if not route:
                    return self.body(404,b'{}')
""")
    return source


def stage():
    assert __debug__
    STAGE.mkdir(exist_ok=True)
    original=(ROOT/"gateway.py").read_bytes()
    assert hashlib.sha256(original).hexdigest() == BASE_SHA
    candidate=build(original.decode()).encode()
    for name, value in [("gateway.before.py", original), ("gateway.py",candidate),
                        ("test_gateway.py", (ROOT/"test_gateway.py").read_bytes())]:
        destination = STAGE/name
        if not destination.exists():
            destination.write_bytes(value)
        assert destination.read_bytes()==value
    config=json.loads((ROOT/"gateway-private.json").read_text(encoding="utf-8-sig"))
    assert config["upstream"] == HP and config["port"] == 19088
    tests=subprocess.run([sys.executable,"-B","-m","unittest","discover","-v"],
                         capture_output=True,cwd=STAGE,timeout=45)
    (STAGE/"tests.log").write_bytes(tests.stdout+tests.stderr)
    assert tests.returncode==0, "See tests.log"
    spec=importlib.util.spec_from_file_location("gateway",STAGE/"gateway.py")
    server=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    gate=server.Gateway(config["token"],config["publicOrigin"],HP)
    listener=server.make_server("127.0.0.1",0,gate)
    thread=threading.Thread(target=listener.serve_forever, daemon=True)
    thread.start()
    address="http://127.0.0.1:"+str(listener.server_port)+"/"+config["token"]
    def catalog(url):
        with urllib.request.urlopen(url, timeout=15) as response:
            return json.load(response)["metas"]
    def check(item):
        poster=item["poster"]
        assert poster.startswith(gate.base+"/art/poster/")
        relative=poster[len(gate.base):]
        assert gate.authorize("/"+config["token"]+relative)==relative
        with urllib.request.urlopen(address+relative,timeout=25) as r:
            data=r.read(5000000)
            assert (r.status==200 and r.headers.get_content_type()=="image/jpeg" and
                    r.headers.get("Access-Control-Allow-Origin")=="*" and
                    data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"))
            return hashlib.sha256(data).hexdigest()
    try:
        counts={}
        for group in ("movie/afz_local_ready","movie/afz_for_you","movie/afz_hindi","series/afz_trending_series"):
            route="/catalog/"+group+".json"
            rows=catalog(address+route)
            assert [r["id"] for r in rows]==[r["id"] for r in catalog(HP+route)]
            assert all(r.get("poster") for r in rows)
            assert ".ts.net:19543" not in json.dumps(rows)
            selected=rows if group.endswith("local_ready") else rows[:3]
            with ThreadPoolExecutor(4) as pool:
                images=list(pool.map(check,selected))
            counts[group]=dict(items=len(rows),jpeg=len(images),distinct=len(set(images)))
        result=dict(testedUtc=datetime.now(timezone.utc).isoformat(),passed=True,
                    tests=sum(line.startswith(b"test_") for line in tests.stderr.splitlines()),
                    beforeSha=BASE_SHA, candidateSha=hashlib.sha256(candidate).hexdigest(),
                    liveChanged=False, groups=counts)
        (STAGE/"results.json").write_text(json.dumps(result,indent=2)+"\n")
        print(json.dumps(result))
    finally:
        listener.shutdown()
        listener.server_close()
        thread.join(3)


if __name__=="__main__":
    try:
        stage()
    except Exception as error:
        print(json.dumps(dict(passed=False, reason=type(error).__name__,
                              line=__import__("traceback").extract_tb(error.__traceback__)[-1].lineno,
                              status=getattr(error,"code",None))))
        raise SystemExit(1)
