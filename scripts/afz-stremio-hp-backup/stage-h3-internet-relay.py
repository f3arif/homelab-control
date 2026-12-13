from pathlib import Path
from datetime import datetime,timezone
import copy,hashlib,json,os,socket,subprocess,time,urllib.request
root=Path(r"C:\Users\Faiz\AppData\Local\AFZ\ONN-Internet-20261017")
work=Path(r"C:\Users\Faiz\AppData\Local\AFZ\NuvioH3\catalog-error-20261206\internet-relay")
work.mkdir(exist_ok=True)
original=(root/"gateway.py").read_bytes()
source=original.decode("utf-8")
needle="if upstream not in (UPSTREAM,'http://127.0.0.1:18774'):"
replacement="if upstream not in (UPSTREAM,'http://127.0.0.1:18774','https://hpenvy.tailc9bb62.ts.net:8448'):"
assert source.count(needle)==1,"Gateway allowlist differs"
candidate=source.replace(needle,replacement).encode("utf-8")
config_bytes=(root/"gateway-private.json").read_bytes()
cfg=json.loads(config_bytes.decode("utf-8-sig"))
assert cfg["upstream"]=="http://127.0.0.1:18774" and cfg["port"]==19088
for name,data in [("gateway.before.py",original),("gateway.candidate.py",candidate),("gateway-private.before.json",config_bytes)]:
 p=work/name
 if not p.exists():p.write_bytes(data)
 else:assert p.read_bytes()==data
desired=dict(cfg,upstream="https://hpenvy.tailc9bb62.ts.net:8448")
(work/"gateway-private.candidate.json").write_text(json.dumps(desired,indent=2)+"\n")
canary=dict(desired,port=19089)
(work/"gateway-private.canary.json").write_text(json.dumps(canary,indent=2)+"\n")
with socket.socket() as sock:sock.bind(("127.0.0.1",19089))
with (work/"canary.stdout").open("wb") as out,(work/"canary.stderr").open("wb") as err:
 proc=subprocess.Popen([os.sys.executable,str(work/"gateway.candidate.py"),"--config",str(work/"gateway-private.canary.json")],cwd=work,stdout=out,stderr=err)
 try:
  base="http://127.0.0.1:19089/"+cfg["token"]
  for attempt in range(25):
   try:
    with urllib.request.urlopen(base+"/manifest.json",timeout=4) as r:manifest=json.load(r)
    break
   except Exception:
    if proc.poll() is not None:raise RuntimeError("Internet relay candidate did not start")
    time.sleep(0.3)
  else:raise RuntimeError("Internet relay candidate did not respond")
  req=urllib.request.Request(base+"/catalog/movie/afz_local_ready.json",headers={"Origin":"https://web.stremio.com"})
  with urllib.request.urlopen(req,timeout=20) as r:
   rows=json.load(r);cors=r.headers.get("Access-Control-Allow-Origin");status=r.status
  assert manifest["id"]=="com.afzengineering.releasecatalog.internet"
  assert status==200 and cors=="*" and len(rows["metas"])==24
  result={"checkedUtc":datetime.now(timezone.utc).isoformat(),"canary":"passed","livePort":19088,"canaryPort":19089,"readyCount":24,"catalogCount":len(manifest["catalogs"]),"manifestId":manifest["id"],"upstream":desired["upstream"],"gatewayBeforeSha256":hashlib.sha256(original).hexdigest(),"gatewayCandidateSha256":hashlib.sha256(candidate).hexdigest(),"liveConfigurationChanged":False}
  (work/"canary-result.json").write_text(json.dumps(result,indent=2)+"\n")
  print(json.dumps(result))
 finally:
  proc.terminate()
  try:proc.wait(timeout=5)
  except subprocess.TimeoutExpired:proc.kill();proc.wait()
