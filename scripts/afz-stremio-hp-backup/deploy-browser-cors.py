from pathlib import Path
from datetime import datetime,timezone
import hashlib,json,os,subprocess,tempfile,time,urllib.request
work=Path('/home/coolyo/AFZ/Recovery/stremio-browser-cors-360')
proof=json.loads((work/'source-hashes.json').read_bytes())
target=Path(proof['target'])
service='afz-nuvio-noh3-origin-preview.service'
env=dict(os.environ,XDG_RUNTIME_DIR='/run/user/1000')
def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
assert digest(target)==proof['before'],'runtime source drift'
assert digest(work/'origin.candidate.py')==proof['candidate'],'candidate source drift'
assert (work/'candidate-tests.log').read_text().rstrip().endswith('OK'),'tests did not pass'
assert subprocess.check_output(['systemctl','--user','is-active',service],env=env,text=True).strip()=='active'
def request(path):
    req=urllib.request.Request('http://127.0.0.1:18813'+path,headers={'Origin':'https://web.stremio.com','Cache-Control':'no-cache'})
    with urllib.request.urlopen(req,timeout=12) as r:
        body=r.read();return r.status,dict(r.headers),json.loads(body)
status,headers,body=request('/catalog/movie/afz_local_ready.json')
beforeIds=[x['id'] for x in body.get('metas',[])]
assert status==200 and len(beforeIds)==24,'unexpected ready catalog before activation'
def write(value):
    fd,tmp=tempfile.mkstemp(prefix='.cors360-',dir=target.parent)
    try:
        with os.fdopen(fd,'wb') as out:
            out.write(value);out.flush();os.fsync(out.fileno())
        os.chmod(tmp,0o600);os.replace(tmp,target)
    finally:
        if Path(tmp).exists():Path(tmp).unlink()
try:
    write((work/'origin.candidate.py').read_bytes())
    subprocess.run(['systemctl','--user','restart',service],env=env,check=True,timeout=40)
    for retry in range(12):
        try:
            status,headers,body=request('/catalog/movie/afz_local_ready.json')
            assert status==200 and headers.get('access-control-allow-origin',headers.get('Access-Control-Allow-Origin'))=='*'
            assert [x['id'] for x in body.get('metas',[])]==beforeIds
            break
        except Exception:
            if retry==11:raise
            time.sleep(0.5)
    assert digest(target)==proof['candidate']
    receipt={'stage':'applied-healthy','checkedUtc':datetime.now(timezone.utc).isoformat(),'sourceSha256':proof['candidate'],'readyCount':len(beforeIds),'catalogOrderPreserved':True,'origin':'https://web.stremio.com','allowOrigin':'*','focusedTests':4}
    (work/'deployment.json').write_text(json.dumps(receipt,indent=2)+'\n');print(json.dumps(receipt))
except Exception:
    write((work/'origin.before.py').read_bytes())
    subprocess.run(['systemctl','--user','restart',service],env=env,check=True,timeout=40)
    raise
