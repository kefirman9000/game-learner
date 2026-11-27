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

Write-Host "== start the app like the Desktop shortcut"
$Log = Join-Path $App "server.log"
Start-Process cmd.exe -WindowStyle Hidden -WorkingDirectory $App `
    -ArgumentList "/c `"`"$Py`" `"$App\learner.py`" gui --no-browser >> `"$Log`" 2>&1`""
$ok = $false
for ($i = 0; $i -lt 90; $i++) {
    Start-Sleep -Seconds 1
    try { $sys = Invoke-RestMethod -TimeoutSec 2 "http://127.0.0.1:8765/api/system"; $ok = $true; break } catch { }
}
Get-Content $Log -ErrorAction SilentlyContinue
if (-not $ok) { Write-Host "app didn't start"; exit 1 }
$sys | ConvertTo-Json -Depth 3
$runs = Invoke-RestMethod "http://127.0.0.1:8765/api/runs"
$runs | ConvertTo-Json -Depth 3
if (-not ($runs | ConvertTo-Json -Depth 5 | Select-String "ci-test")) { Write-Host "the run isn't listed"; exit 1 }
Write-Host "APP OK"
