param([switch]$PreflightOnly)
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
$python='C:\Users\Faiz\AppData\Local\Programs\Python\Python311\python.exe'
$launcher=Join-Path $root 'Run-Gateway.ps1'
if((Get-FileHash -LiteralPath $launcher).Hash -ne '6993c16e377791eeaa73c0a842d1e6367308733a3bad0a6efdc6d68e46f89464'){throw 'Gateway launcher drifted'}
if($env:COMPUTERNAME -ne 'DESKTOP-H3R6CQN' -or $registration.TaskPath -ne '\'){throw 'Unexpected task location'}
if($registration.State -ne 'Running'){throw 'Gateway is not running'}
if($current.publicOrigin -cne 'https://desktop-h3r6cqn.tailc9bb62.ts.net' -or !$current.token){throw 'Relay address or token missing'}
if((@($expected.PSObject.Properties.Name|Sort-Object) -join ',') -cne 'port,publicOrigin,token,upstream' -or
   (@($current.PSObject.Properties.Name|Sort-Object) -join ',') -cne 'port,publicOrigin,token,upstream'){throw 'Unexpected configuration keys'}
$taskXml=Export-ScheduledTask -TaskName $task
function Get-RelayOwners {
 # Get-NetTCPConnection can collapse duplicate Windows SO_REUSEADDR listeners.
 $lines=& "$env:SystemRoot\System32\netstat.exe" -ano -p TCP
 if($LASTEXITCODE -ne 0){throw 'Cannot inspect relay sockets'}
 foreach($line in $lines){
  if($line -match '^\s*TCP\s+(\S+):19088\s+\S+\s+LISTENING\s+(\d+)\s*$'){
   if($Matches[1] -ne '127.0.0.1'){throw 'Unexpected listening address'}
   [int]$Matches[2]
  }
 }
}
function Confirm-Idle {
 if(Get-NetTCPConnection -State Established -LocalPort 19088 -ErrorAction SilentlyContinue){throw 'Gateway has active connections'}
}
function Get-RelayIdentity([int]$ownerId) {
 $p=Get-CimInstance Win32_Process -Filter "ProcessId=$ownerId"
 $signature='"'+$python+'" -u "'+$code+'" --config "'+$config+'"'
 if(!$p -or $p.SessionId -ne 0 -or $p.ExecutablePath -ine $python -or $p.CommandLine.Trim() -ine $signature){throw 'Unrecognized listener, refusing restart'}
 $p.CreationDate.ToUniversalTime().Ticks
}
function Get-RelaySnapshot {
 $owners=@(Get-RelayOwners)
 if(!$owners.Count -or $owners.Count -gt 2){throw 'Unexpected listener count'}
 $ids=@{}
 foreach($ownerId in $owners){$ids[$ownerId]=Get-RelayIdentity $ownerId}
 Confirm-Idle
 $ids
}
function Stop-VerifiedRelay($snapshot) {
 if($taskXml -cne (Export-ScheduledTask -TaskName $task)){throw 'Task changed before restart'}
 Confirm-Idle
 Stop-ScheduledTask -TaskName $task
 for($i=0;$i -lt 25 -and (Get-ScheduledTask -TaskName $task).State -eq 'Running';$i++){Start-Sleep -Milliseconds 200}
 if((Get-ScheduledTask -TaskName $task).State -ne 'Ready'){throw 'Launcher still active'}
 # A scheduled PowerShell launcher can exit while its Python child survives.
 # Pin the original process handle, recheck creation time, command and socket.
 foreach($ownerId in @(Get-RelayOwners)){
  if(!$snapshot.ContainsKey($ownerId)){throw 'Relay changed during restart'}
  $child=Get-Process -Id $ownerId -ErrorAction SilentlyContinue
  if(!$child){continue}
  try{
   $null=$child.Handle
   if((Get-RelayIdentity $ownerId) -ne $snapshot[$ownerId]){throw 'Relay process identity changed'}
   Confirm-Idle
   if(!$child.HasExited -and @(Get-RelayOwners) -contains $ownerId){
    $child.Kill()
    if(!$child.WaitForExit(5000)){throw 'Relay child still running'}
   }
  }finally{$child.Dispose()}
 }
 if(@(Get-RelayOwners).Count -or (Get-NetTCPConnection -LocalPort 19088 -State Listen -ErrorAction SilentlyContinue)){throw 'Relay port is occupied'}
}
$initial=Get-RelaySnapshot
if($PreflightOnly){
 [ordered]@{idle=$true;verifiedRelayOwners=@($initial.Keys|Sort-Object);verifiedTask=$task;rollbackFiles=$true}|ConvertTo-Json
 return
}
$started=$false
try{
 Stop-VerifiedRelay $initial
 Write-CheckedFile (Join-Path $work 'gateway.candidate.py') $code
 Write-CheckedFile (Join-Path $work 'gateway-private.candidate.json') $config
 if(@(Get-RelayOwners).Count -or $taskXml -cne (Export-ScheduledTask -TaskName $task)){throw 'Unexpected change before start'}
 Start-ScheduledTask -TaskName $task
 $started=$true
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
 $after=@(Get-RelayOwners)
 if($after.Count -ne 1 -or (Get-ScheduledTask -TaskName $task).State -ne 'Running'){throw 'Expected a single managed relay'}
 $null=Get-RelayIdentity $after[0]
 if($taskXml -cne (Export-ScheduledTask -TaskName $task)){throw 'Task changed during restart'}
 [ordered]@{stage='applied-healthy';task=$task;priorListeners=$initial.Count;currentListeners=$after.Count;taskUnchanged=$true;readyCount=24;upstream=$expected.upstream;sourceSha256=(Get-FileHash $code).Hash.ToLowerInvariant();checkedUtc=[DateTime]::UtcNow.ToString('o')}|ConvertTo-Json|Set-Content (Join-Path $work 'deployment.json') -Encoding UTF8
 'AFZ Internet relay is serving 24 ready movies from HP Envy'
}catch{
 $failure=$_.Exception.Message
 if($started -and @(Get-RelayOwners).Count){Stop-VerifiedRelay (Get-RelaySnapshot)}
 if((Get-FileHash $config).Hash -eq (Get-FileHash (Join-Path $work 'gateway-private.candidate.json')).Hash){Write-CheckedFile (Join-Path $work 'gateway-private.before.json') $config}
 if((Get-FileHash $code).Hash.ToLowerInvariant() -eq $canary.gatewayCandidateSha256){Write-CheckedFile (Join-Path $work 'gateway.before.py') $code}
 if(!@(Get-RelayOwners).Count -and (Get-ScheduledTask -TaskName $task).State -eq 'Ready' -and $taskXml -ceq (Export-ScheduledTask -TaskName $task)){Start-ScheduledTask -TaskName $task}
 throw $failure
}
