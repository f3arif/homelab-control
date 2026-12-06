$ErrorActionPreference='Stop'
$work='C:\Users\Faiz\AppData\Local\AFZ\NuvioH3\catalog-error-20261206'
$target='C:\AFZ\Stremio-Failover-H3\Start-AFZ-Stremio-H3-Public.ps1'
$original=[IO.File]::ReadAllText($target)
$old="AFZ_PUBLIC_UPSTREAM='http://127.0.0.1:18774'"
$new="AFZ_PUBLIC_UPSTREAM='https://hpenvy.tailc9bb62.ts.net:8448'"
if(($original.Split(@($old),[StringSplitOptions]::None).Length-1) -ne 1){throw 'Public relay upstream differs from inspected configuration'}
$candidate=$original.Replace($old,$new)
$oldSource='$sourceBase=''https://desktop-h3r6cqn.tailc9bb62.ts.net:8445'''
$newSource='$sourceBase=''https://hpenvy.tailc9bb62.ts.net:8448'''
if(!$candidate.Contains($oldSource)){throw 'Expected public source-link origin is absent'}
$candidate=$candidate.Replace($oldSource,$newSource)
[IO.File]::WriteAllText((Join-Path $work 'public-launcher.before.ps1'),$original,[Text.UTF8Encoding]::new($false))
[IO.File]::WriteAllText((Join-Path $work 'public-launcher.candidate.ps1'),$candidate,[Text.UTF8Encoding]::new($false))
"Prepared public relay upstream and source-link correction"
