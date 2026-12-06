import fs from "node:fs";
const root="C:/Users/Faiz/AppData/Local/AFZ/NuvioH3/catalog-error-20261206";
const pages=await(await fetch("http://127.0.0.1:9238/json/list")).json();
const page=pages.find(p=>p.type==="page"&&p.url.startsWith("https://web.stremio.com"));
if(!page)throw Error("Stremio page unavailable");
const ws=new WebSocket(page.webSocketDebuggerUrl);
await new Promise((resolve,reject)=>{ws.addEventListener("open",resolve,{once:true});ws.addEventListener("error",reject,{once:true})});
let id=0;const pending=new Map();
ws.addEventListener("message",event=>{const msg=JSON.parse(event.data);const row=pending.get(msg.id);if(row){pending.delete(msg.id);msg.error?row.reject(Error(msg.error.message)):row.resolve(msg.result)}});
ws.addEventListener("close",()=>{for(const row of pending.values())row.reject(Error("Stremio session closed"));pending.clear()});
const send=(method,params={})=>new Promise((resolve,reject)=>{let n=++id;pending.set(n,{resolve,reject});ws.send(JSON.stringify({id:n,method,params}))});
async function evaluate(expression){
 const reply=await send("Runtime.evaluate",{expression,awaitPromise:true,returnByValue:true});
 if(reply.exceptionDetails)throw Error(reply.exceptionDetails.exception?.description?.split("\n")[0]||"Stremio source repair failed");
 return reply.result.value;
}
try{
 const prepared=await evaluate("(async()=>{\nconst current=JSON.parse(localStorage.getItem(\"profile\")||\"{}\");\nconst auth=current.auth?.key;\nif(!auth)throw Error(\"Stremio signed-in session unavailable\");\nconst get=async()=>{const r=await fetch(\"https://api.strem.io/api/addonCollectionGet\",{method:\"POST\",body:JSON.stringify({type:\"AddonCollectionGet\",authKey:auth,update:true})});const d=await r.json();if(!r.ok||!Array.isArray(d.result?.addons))throw Error(\"Unable to read saved Stremio add-ons\");return d.result.addons};\nconst before=await get();\nconst selected=before.filter(a=>a.manifest?.id===\"com.afzengineering.releasecatalog\");\nif(selected.length!==1)throw Error(\"Expected one AFZ add-on\");\nconst url=\"https://hpenvy.tailc9bb62.ts.net:8448/manifest.json\";\nconst r=await fetch(url,{cache:\"no-store\",signal:AbortSignal.timeout(10000)});\nconst manifest=await r.json();\nif(!r.ok||manifest.id!==selected[0].manifest.id||!manifest.catalogs?.length)throw Error(\"Replacement AFZ manifest unavailable\");\nwindow.__afzCatalogRepair360={auth,get,before,manifest,url};\nreturn {ready:true,before:selected[0],count:before.length,previousOrigin:new URL(selected[0].transportUrl).origin};\n})()");
 if(!prepared.ready)throw Error("Preparation failed");
 fs.writeFileSync(root+"/stremio-afz-before.json",JSON.stringify(prepared.before,null,2)+"\n",{flag:"wx",mode:0o600});
 const result=await evaluate("(async()=>{\nconst state=window.__afzCatalogRepair360;\nif(!state)throw Error(\"Prepared source repair is absent\");\nconst fresh=await state.get();\nif(JSON.stringify(fresh)!==JSON.stringify(state.before))throw Error(\"Add-on collection changed during repair\");\nconst same=JSON.parse(localStorage.getItem(\"profile\")||\"{}\");\nif(same.auth?.key!==state.auth)throw Error(\"Stremio account changed\");\nconst next=fresh.map(a=>a.manifest?.id===\"com.afzengineering.releasecatalog\"?{...a,manifest:state.manifest,transportUrl:state.url}:a);\nconst response=await fetch(\"https://api.strem.io/api/addonCollectionSet\",{method:\"POST\",body:JSON.stringify({type:\"AddonCollectionSet\",authKey:state.auth,addons:next})});\nconst result=await response.json();\nif(!response.ok||!result.result)throw Error(\"Stremio did not accept the source repair\");\nconst checked=await state.get();\nconst afz=checked.find(a=>a.manifest?.id===\"com.afzengineering.releasecatalog\");\nconst other=a=>JSON.stringify(a.filter(x=>x.manifest?.id!==\"com.afzengineering.releasecatalog\"));\nif(afz?.transportUrl!==state.url||other(checked)!==other(state.before))throw Error(\"Saved add-on verification failed\");\nsame.addons=checked;\nlocalStorage.setItem(\"profile\",JSON.stringify(same));\ndelete window.__afzCatalogRepair360;\nreturn {saved:true,origin:new URL(afz.transportUrl).origin,addonCount:checked.length,otherAddonsPreserved:true,catalogCount:afz.manifest.catalogs.length};\n})()");
 fs.writeFileSync(root+"/stremio-repair.json",JSON.stringify({...result,checkedUtc:new Date().toISOString()},null,2)+"\n");
 console.log(JSON.stringify(result));
 await send("Page.reload",{ignoreCache:true});
}finally{ws.close()}
