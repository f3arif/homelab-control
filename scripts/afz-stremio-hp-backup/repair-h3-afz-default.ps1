$ErrorActionPreference='Stop'
$root='C:\Users\Faiz\AFZ-Stremio-Mobile-Order'
$target=Join-Path $root 'bridge.mjs'
$recovery='C:\Users\Faiz\AppData\Local\AFZ\NuvioH3\catalog-error-20261206'
[void][IO.Directory]::CreateDirectory($recovery)
$body=[IO.File]::ReadAllText($target)
$start=$body.IndexOf("const AFZ_PRIVATE_MANIFEST=")
$end=$body.IndexOf("const AFZ_BASE=")
if($start -lt 0 -or $end -le $start){throw 'Unexpected bridge configuration section'}
$old=$body.Substring($start,$end-$start)
if($old -notmatch 'desktop-h3r6cqn.tailc9bb62.ts.net:10000' -or $old -notmatch 'AFZ_FETCH_MANIFEST'){throw 'Unexpected existing AFZ endpoints'}
$new="const AFZ_MANIFEST=process.env.AFZ_STREMIO_MANIFEST||'https://hpenvy.tailc9bb62.ts.net:8448/manifest.json';"+[Environment]::NewLine+"const AFZ_FETCH_MANIFEST=AFZ_MANIFEST;"+[Environment]::NewLine
$next=$body.Substring(0,$start)+$new+$body.Substring($end)
foreach($identifier in 'AFZ_PRIVATE_MANIFEST','AFZ_PUBLIC_MANIFEST','AFZ_PUBLIC_TOKEN_FILE','afzPublicToken'){
 if($next -match ('\b'+$identifier+'\b')){throw ('Unexpected later use of '+$identifier)}
}
$backup=Join-Path $recovery 'bridge.before.mjs'
if(Test-Path $backup){throw 'Bridge rollback file already exists. Inspect before reapplying.'}
[IO.File]::WriteAllText($backup,$body,[Text.UTF8Encoding]::new($false))
$candidate=Join-Path $recovery 'bridge.candidate.mjs'
[IO.File]::WriteAllText($candidate,$next,[Text.UTF8Encoding]::new($false))
& 'C:\Program Files\nodejs\node.exe' --check $candidate
if($LASTEXITCODE -ne 0){throw 'Bridge candidate syntax check failed'}
if([IO.File]::ReadAllText($target) -ne $body){throw 'Bridge changed during preparation'}
[IO.File]::WriteAllText($target,$next,[Text.UTF8Encoding]::new($false))
@{source='H3 AFZ Stremio catalog connection';before=(Get-FileHash $backup).Hash.ToLowerInvariant();after=(Get-FileHash $target).Hash.ToLowerInvariant();manifest='https://hpenvy.tailc9bb62.ts.net:8448/manifest.json';changedUtc=[DateTime]::UtcNow.ToString('o')} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $recovery 'bridge-repair.json') -Encoding UTF8
"Updated bridge catalog default and fetch address"
foreach($scope in 'Machine','User'){
 $val=[Environment]::GetEnvironmentVariable('AFZ_STREMIO_MANIFEST',$scope)
 if($val){$u=[uri]$val;"Existing environment override in $scope uses "+$u.Host+':'+$u.Port}
}
