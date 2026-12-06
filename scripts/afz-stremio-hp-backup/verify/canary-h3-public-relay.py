from pathlib import Path
import json,os,socket,subprocess,time,urllib.request
root=Path(r"C:\AFZ\Stremio-Failover-H3")
work=Path(r"C:\Users\Faiz\AppData\Local\AFZ\NuvioH3\catalog-error-20261206")
secret=(root/"state"/"public-transport-token.txt").read_text().strip()
assert len(secret)>=24
with socket.socket() as check:
 check.bind(("127.0.0.1",18973))
env=dict(os.environ,AFZ_PUBLIC_UPSTREAM="https://hpenvy.tailc9bb62.ts.net:8448",AFZ_PUBLIC_PREFIX=secret,AFZ_PUBLIC_BASE="https://desktop-h3r6cqn.tailc9bb62.ts.net:10000/"+secret,AFZ_SOURCE_PUBLIC_BASE="https://hpenvy.tailc9bb62.ts.net:8448")
python=root/".venv/Scripts/python.exe"
with (work/"public-canary.stdout").open("wb") as out,(work/"public-canary.stderr").open("wb") as err:
 proc=subprocess.Popen([str(python),"-m","uvicorn","afz_public_proxy:app","--host","127.0.0.1","--port","18973","--lifespan","off","--log-level","warning","--no-access-log"],cwd=root,env=env,stdout=out,stderr=err)
 try:
  base="http://127.0.0.1:18973/"+secret
  for _ in range(30):
   try:
    with urllib.request.urlopen(base+"/manifest.json",timeout=3) as r:manifest=json.load(r)
    break
   except Exception:
    if proc.poll() is not None:raise RuntimeError("Canary stopped during startup")
    time.sleep(0.3)
  else:raise RuntimeError("Canary did not start")
  assert manifest["version"]=="0.6.243"
  req=urllib.request.Request(base+"/catalog/movie/afz_local_ready.json",headers={"Origin":"https://web.stremio.com"})
  with urllib.request.urlopen(req,timeout=20) as r:
   body=json.load(r);cors=r.headers.get("Access-Control-Allow-Origin");status=r.status
  assert status==200 and cors=="*" and len(body["metas"])==24
  result={"canary":"passed","readyCount":len(body["metas"]),"allowOrigin":cors,"upstream":"https://hpenvy.tailc9bb62.ts.net:8448","liveLauncherModified":False}
  (work/"public-canary.json").write_text(json.dumps(result,indent=2)+"\n")
  print(json.dumps(result))
 finally:
  proc.terminate()
  try:proc.wait(timeout=5)
  except subprocess.TimeoutExpired:proc.kill();proc.wait()
