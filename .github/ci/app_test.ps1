# Run on a Windows CI machine after "install.ps1 -Unattended": trains briefly, then starts the app
# the way the Desktop shortcut does and checks it answers.
$ErrorActionPreference = "Continue"
$App = Join-Path $env:LOCALAPPDATA "GameLearner\app"
$Py = Join-Path $App ".venv\Scripts\python.exe"
$env:PYTHONUTF8 = "1"; $env:PYTHONUNBUFFERED = "1"
Set-Location $App

Write-Host "== games the engine can see"
& $Py learner.py list airstriker
if ($LASTEXITCODE -ne 0) { exit 1 }

Write-Host "== short training run (2 game copies in separate processes, records a milestone)"
& $Py learner.py train Airstriker-Genesis-v0 --steps 2048 --envs 2 --record-every 1024 --max-steps 200 --name ci-test
if ($LASTEXITCODE -ne 0) { Get-Content -Tail 60 (Join-Path $App "runs\ci-test\train.log") -ErrorAction SilentlyContinue; exit 1 }
$run = (Get-ChildItem (Join-Path $App "runs") -Directory -Filter "ci-test*" | Select-Object -First 1).FullName
Get-ChildItem -Recurse $run | Select-Object -ExpandProperty FullName | Select-Object -First 40
if (-not (Get-ChildItem -Recurse $run -Filter *.mp4)) { Write-Host "no milestone video was recorded"; exit 1 }

Write-Host "== record play for the AI, then a run that studies it first"
& $Py (Join-Path $PSScriptRoot "demo_test.py")
if ($LASTEXITCODE -ne 0) { exit 1 }

Write-Host "== solver: search with save states, frame-exact replay, practice save points"
& $Py (Join-Path $PSScriptRoot "solver_test.py")
if ($LASTEXITCODE -ne 0) { exit 1 }

Write-Host "== go live (to a local file instead of YouTube): video + game audio"
& $Py (Join-Path $PSScriptRoot "stream_test.py")
if ($LASTEXITCODE -ne 0) { exit 1 }

Write-Host "== start the app the way the Desktop shortcut does (pythonw + launcher.pyw)"
$lnk = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath("Desktop")) "Game Learner.lnk"))
Write-Host "shortcut: $($lnk.TargetPath) $($lnk.Arguments)"
$p = Start-Process $lnk.TargetPath -ArgumentList "$($lnk.Arguments) --no-window" -WorkingDirectory $lnk.WorkingDirectory -PassThru
$p.WaitForExit()
Get-Content (Join-Path $App "server.log") -ErrorAction SilentlyContinue
if ($p.ExitCode -ne 0) { Write-Host "launcher exited with $($p.ExitCode)"; exit 1 }
$sys = Invoke-RestMethod -TimeoutSec 10 "http://127.0.0.1:8765/api/system"
$sys | ConvertTo-Json -Depth 3
$runs = Invoke-RestMethod "http://127.0.0.1:8765/api/runs"
$runs | ConvertTo-Json -Depth 3
if (-not ($runs | ConvertTo-Json -Depth 5 | Select-String "ci-test")) { Write-Host "the run isn't listed"; exit 1 }
Write-Host "== Saved AIs list"
$manage = Invoke-RestMethod "http://127.0.0.1:8765/api/manage"
$ci = $manage | Where-Object { $_.name -like "ci-test*" } | Select-Object -First 1
Write-Host "runs: $($manage.Count); ci-test size $($ci.size) bytes, brains: $(($ci.models | ForEach-Object { $_.name }) -join ', ')"
if (-not $ci -or -not $ci.models) { Write-Host "Saved AIs list is missing the test run or its brains"; exit 1 }

Write-Host "== stream rotation: the trained test run takes its turn on the Watch screen"
$ciRun = (Get-ChildItem (Join-Path $App "runs") -Directory -Filter "ci-test*" | Select-Object -First 1).Name
$rot = Invoke-RestMethod -Method Post -ContentType "application/json" -Body (@{ runs = @($ciRun); minutes = 1 } | ConvertTo-Json) "http://127.0.0.1:8765/api/stream/rotation"
Start-Sleep -Seconds 8
$sess = Invoke-RestMethod "http://127.0.0.1:8765/api/session"
$st = Invoke-RestMethod "http://127.0.0.1:8765/api/stream"
Write-Host "rotation: now=$($st.rotation.now) session=$($sess.kind) running=$($sess.running) error=$($sess.error)"
Invoke-RestMethod -Method Post -ContentType "application/json" -Body '{"stop": true}' "http://127.0.0.1:8765/api/stream/rotation" | Out-Null
if (-not $st.rotation.running -or $sess.kind -ne "watch" -or $sess.error) { Write-Host "rotation didn't start the AI"; exit 1 }

Write-Host "== stop it the way the Start menu shortcut does"
$p = Start-Process $lnk.TargetPath -ArgumentList "`"$App\windows\launcher.pyw`" stop --yes" -PassThru
$p.WaitForExit()
Start-Sleep -Seconds 2
try { Invoke-RestMethod -TimeoutSec 3 "http://127.0.0.1:8765/api/system" | Out-Null; Write-Host "engine still running after stop"; exit 1 } catch { }
Write-Host "APP OK"
