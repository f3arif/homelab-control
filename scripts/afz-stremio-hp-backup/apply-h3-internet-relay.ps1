$ErrorActionPreference='Stop'
$root='C:\Users\Faiz\AppData\Local\AFZ\ONN-Internet-20261017'
$work='C:\Users\Faiz\AppData\Local\AFZ\NuvioH3\catalog-error-20261206\internet-relay'
$task='AFZ ONN Internet Gateway'
$code=Join-Path $root 'gateway.py'
$config=Join-Path $root 'gateway-private.json'
$canary=Get-Content (Join-Path $work 'canary-result.json') -Raw|ConvertFrom-Json
if($canary.canary -ne 'passed' -or $canary.readyCount -ne 24){throw 'Successful relay canary required'}
if((Get-FileHash $code).Hash.ToLowerInvariant() -ne $canary.gatewayBeforeSha256){throw 'Gateway source changed'}
if((Get-FileHash (Join-Path $work 'gateway.candidate.py')).Hash.ToLowerInvariant() -ne $canary.gatewayCandidateSha256){throw 'Gateway candidate changed'}
if((Get-FileHash $config).Hash -ne (Get-FileHash (Join-Path $work 'gateway-private.before.json')).Hash){throw 'Gateway configuration changed'}
$expected=Get-Content (Join-Path $work 'gateway-private.candidate.json') -Raw | ConvertFrom-Json
$current=Get-Content $config -Raw | ConvertFrom-Json
if($current.port -ne 19088 -or $expected.port -ne 19088 -or $expected.token -cne $current.token -or $expected.publicOrigin -cne $current.publicOrigin -or $expected.upstream -ne 'https://hpenvy.tailc9bb62.ts.net:8448'){throw 'Unexpected candidate identity'}
if((Get-FileHash (Join-Path $work 'gateway.before.py')).Hash -ne (Get-FileHash $code).Hash){throw 'Source backup drifted'}
if($current.upstream -ne 'http://127.0.0.1:18774'){throw 'Unexpected current upstream'}
$registration=Get-ScheduledTask -TaskName $task
if(@($registration.Actions).Count -ne 1 -or $registration.Actions[0].Arguments -notlike '*ONN-Internet-20261017*Run-Gateway.ps1*'){throw 'Gateway task differs'}
function Write-CheckedFile($source,$destination){
 # Windows PowerShell 5.1 converts a null string argument to an empty path.
 # File.Replace needs a real backup path. Keep the durable rollback copies in $work.
 $suffix='.repair360.'+[guid]::NewGuid().ToString('N')
 $temporary=$destination+$suffix+'.new'
 $backup=$destination+$suffix+'.previous'
 try{
  [IO.File]::Copy($source,$temporary,$false)
  [IO.File]::Replace($temporary,$destination,$backup)
  if((Get-FileHash -LiteralPath $destination).Hash -ne (Get-FileHash -LiteralPath $source).Hash){
   throw 'Replacement failed content verification'
  }
  [IO.File]::Delete($backup)
 }finally{if([IO.File]::Exists($temporary)){[IO.File]::Delete($temporary)}}
}
if($registration.State -ne 'Running'){throw 'Gateway is not running'}
if(Get-NetTCPConnection -State Established -LocalPort 19088 -ErrorAction SilentlyContinue){throw 'Gateway has active connections'}
try{
 Stop-ScheduledTask -TaskName $task
 for($i=0;$i -lt 20;$i++){
  if(!(Get-NetTCPConnection -LocalPort 19088 -State Listen -ErrorAction SilentlyContinue)){break}
  Start-Sleep -Milliseconds 250
 }
 if(Get-NetTCPConnection -LocalPort 19088 -State Listen -ErrorAction SilentlyContinue){throw 'Gateway has not stopped'}
 Write-CheckedFile (Join-Path $work 'gateway.candidate.py') $code
 Write-CheckedFile (Join-Path $work 'gateway-private.candidate.json') $config
 Start-ScheduledTask -TaskName $task
 $base='http://127.0.0.1:19088/'+$expected.token
 $ready=$false
 for($i=0;$i -lt 20;$i++){
  try{
   $r=Invoke-WebRequest -UseBasicParsing ($base+'/catalog/movie/afz_local_ready.json') -Headers @{Origin='https://web.stremio.com'} -TimeoutSec 8
   $data=$r.Content|ConvertFrom-Json
   if($r.StatusCode -eq 200 -and $r.Headers['Access-Control-Allow-Origin'] -eq '*' -and $data.metas.Count -eq 24){$ready=$true;break}
  }catch{}
  Start-Sleep -Milliseconds 500
 }
 if(!$ready){throw 'Updated public relay did not qualify'}
 [ordered]@{stage='applied-healthy';task=$task;readyCount=24;upstream=$expected.upstream;sourceSha256=(Get-FileHash $code).Hash.ToLowerInvariant();checkedUtc=[DateTime]::UtcNow.ToString('o')}|ConvertTo-Json|Set-Content (Join-Path $work 'deployment.json') -Encoding UTF8
 'AFZ Internet relay is serving 24 ready movies from HP Envy'
}catch{
 $failure=$_.Exception.Message
 Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
 if((Get-FileHash $code).Hash.ToLowerInvariant() -eq $canary.gatewayCandidateSha256){Write-CheckedFile (Join-Path $work 'gateway.before.py') $code}
 if((Get-FileHash $config).Hash -eq (Get-FileHash (Join-Path $work 'gateway-private.candidate.json')).Hash){Write-CheckedFile (Join-Path $work 'gateway-private.before.json') $config}
 Start-ScheduledTask -TaskName $task
 throw $failure
}
