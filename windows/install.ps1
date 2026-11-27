<#
  Game Learner installer for Windows 10 and 11. Everything runs natively on Windows:
  no Linux, no WSL, no restarts, and no administrator rights needed.

  What it does:
    1. Copies the app to %LOCALAPPDATA%\GameLearner\app (your games, runs and settings are kept).
    2. Sets up a private copy of Python just for Game Learner (it doesn't touch any Python you have).
    3. Installs the AI library (with NVIDIA GPU support if you have one), the emulator engine and the app.
    4. Adds "Game Learner" to the Desktop and Start menu.

  Run it with "Install Game Learner.bat". Running it again updates or repairs the app.
#>
param([switch]$Unattended)   # -Unattended: no questions (used by the automated Windows test)

# "Continue": in Windows PowerShell 5.1, "Stop" turns any text a program writes to stderr
# (uv prints its progress there) into a fatal error. We check exit codes ourselves instead.
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Repo = "kefirman9000/game-learner"
$PyVersion = "3.12"
$Home_ = Join-Path $env:LOCALAPPDATA "GameLearner"
$App = Join-Path $Home_ "app"
$Src = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Py = Join-Path $App ".venv\Scripts\python.exe"
New-Item -ItemType Directory -Force -Path $Home_ | Out-Null
Start-Transcript -Path (Join-Path $Home_ "install.log") -Append | Out-Null

# keep uv's Python and download cache inside Game Learner's folder
$env:UV_PYTHON_INSTALL_DIR = Join-Path $Home_ "python"
$env:UV_CACHE_DIR = Join-Path $Home_ "cache"
$env:UV_PYTHON_PREFERENCE = "only-managed"
$env:UV_LINK_MODE = "copy"
$env:UV_PYTHON_INSTALL_BIN = "0"   # don't add python.exe shortcuts to the user's profile
$env:PYTHONUTF8 = "1"

function Say($text, $color = "White") { Write-Host ""; Write-Host "  $text" -ForegroundColor $color }
function Step($n, $text) { Write-Host ""; Write-Host "  [$n/4] $text" -ForegroundColor Cyan }
function Fail($text) {
    Say $text "Red"
    Say "A log was saved to $Home_\install.log" "DarkGray"
    if (-not $Unattended) { Read-Host "  Press Enter to close" }
    Stop-Transcript | Out-Null
    exit 1
}
function Download($url, $dest) {
    & curl.exe -L --fail --silent --show-error -o "$dest.part" $url
    if ($LASTEXITCODE -ne 0) { return $false }
    Move-Item -Force "$dest.part" $dest
    return $true
}
function PyRun([string]$code) {
    # exit code of a snippet run by the app's Python, or -1 if that Python doesn't exist yet
    # (PowerShell leaves $LASTEXITCODE alone when the program is missing)
    if (-not (Test-Path $Py)) { return -1 }
    & $Py -c $code *> $null
    return $LASTEXITCODE
}
function StopEngine {
    # the app server, training runs and their game-copy processes all run from Game Learner's folder
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($Home_, "OrdinalIgnoreCase")) -or
                       ($_.CommandLine -and $_.CommandLine.IndexOf($App, [StringComparison]::OrdinalIgnoreCase) -ge 0) } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

if (-not $Unattended) { Clear-Host }
Write-Host ""
Write-Host "   ==========================================" -ForegroundColor Blue
Write-Host "     Game Learner setup" -ForegroundColor White
Write-Host "     An AI that teaches itself to play games" -ForegroundColor Gray
Write-Host "   ==========================================" -ForegroundColor Blue

if (-not [Environment]::Is64BitOperatingSystem) { Fail "Game Learner needs 64-bit Windows." }
$build = [int](Get-CimInstance Win32_OperatingSystem).BuildNumber
if ($build -lt 17763) { Fail "Windows 10 version 1809 or newer (or Windows 11) is required. Please run Windows Update first." }

# ------------------------------------------------------------------ 1. app files
Step 1 "Copying Game Learner"
StopEngine
New-Item -ItemType Directory -Force -Path $App | Out-Null
if ($Src.TrimEnd("\") -ne $App.TrimEnd("\")) {
    # code only; runs\, games\, states\ and settings.json in the app folder are never touched
    foreach ($item in "learner.py", "gamelearner", "requirements.txt", "README.md", "windows", "Install Game Learner.bat", "VERSION.json") {
        $from = Join-Path $Src $item
        if (-not (Test-Path $from)) { continue }
        $to = Join-Path $App $item
        if (Test-Path $to) { Remove-Item -Recurse -Force $to }
        Copy-Item -Recurse -Force $from $to
    }
}
Get-ChildItem -Recurse -File $App -ErrorAction SilentlyContinue | Unblock-File -ErrorAction SilentlyContinue
foreach ($d in "runs", "games", "states") { New-Item -ItemType Directory -Force -Path (Join-Path $App $d) | Out-Null }

# Older versions kept everything inside a WSL Linux environment. Bring its games and runs over if it's there.
$oldData = "\\wsl.localhost\GameLearner\opt\game-learner"
if (-not (Get-ChildItem (Join-Path $App "runs") -ErrorAction SilentlyContinue) -and (Test-Path $oldData -ErrorAction SilentlyContinue)) {
    Say "Bringing over your games and runs from the previous version..."
    foreach ($d in "runs", "games", "states") {
        if (Test-Path (Join-Path $oldData $d)) { & robocopy.exe (Join-Path $oldData $d) (Join-Path $App $d) /E /NFL /NDL /NJH /NJS /NP | Out-Null }
    }
    if (Test-Path (Join-Path $oldData "settings.json")) { Copy-Item -Force (Join-Path $oldData "settings.json") $App }
}
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue (Join-Path $Home_ "linux"), (Join-Path $Home_ "*.wsl")
Say "App files ready." "Green"

# ------------------------------------------------------------------ 2. Python
Step 2 "Setting up Game Learner's own Python"
$Uv = Join-Path $App "windows\uv.exe"
if (-not (Test-Path $Uv)) {
    Say "Downloading the Python installer tool (uv)..."
    $zip = Join-Path $Home_ "uv.zip"
    if (-not (Download "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip" $zip)) {
        Fail "Couldn't download uv. Check your internet connection and run setup again."
    }
    Expand-Archive -Force $zip (Join-Path $Home_ "uv-tmp")
    Copy-Item -Force (Get-ChildItem -Recurse (Join-Path $Home_ "uv-tmp") -Filter uv.exe | Select-Object -First 1).FullName $Uv
    Remove-Item -Recurse -Force $zip, (Join-Path $Home_ "uv-tmp")
}
& $Uv python install $PyVersion
if ($LASTEXITCODE -ne 0) { Fail "Couldn't set up Python. Check your internet connection and run setup again." }
if ((PyRun "import sys") -ne 0) {
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue (Join-Path $App ".venv")
    & $Uv venv --seed --python $PyVersion (Join-Path $App ".venv")
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $Py)) { Fail "Couldn't create Game Learner's Python environment." }
}
Say "Python ready." "Green"

# ------------------------------------------------------------------ 3. libraries
Step 3 "Installing the AI library, emulator engine and app (5-15 minutes the first time)"
$gpu = (Get-CimInstance Win32_VideoController | Where-Object { $_.Name -match "NVIDIA" } | Select-Object -First 1).Name
# 0 = GPU build working, 4 = GPU build but the driver can't use it, 3 = CPU build, other = missing
$torchState = PyRun "import torch, sys; sys.exit(0 if torch.cuda.is_available() else (4 if torch.version.cuda else 3))"
if ($gpu -and $torchState -eq 4) {
    Say "The GPU version of the AI library is installed, but Windows' NVIDIA driver can't run it. Update your NVIDIA driver to train on the GPU (it will use the CPU until then)." "Yellow"
} elseif ($gpu -and $torchState -ne 0) {
    Say "Found ${gpu}: installing the GPU version of the AI library (about 2.5 GB, be patient)..." "Green"
    & $Uv pip install --python $Py --reinstall-package torch torch --index-url https://download.pytorch.org/whl/cu128
    if ($LASTEXITCODE -ne 0) { Fail "Installing the AI library failed (see the messages above). Check your internet connection and run setup again." }
} elseif (-not $gpu -and $torchState -ne 0 -and $torchState -ne 3) {
    Say "No NVIDIA graphics card found: installing the CPU version of the AI library (about 200 MB)..."
    & $Uv pip install --python $Py torch --index-url https://download.pytorch.org/whl/cpu
    if ($LASTEXITCODE -ne 0) { Fail "Installing the AI library failed (see the messages above). Check your internet connection and run setup again." }
} else {
    Say "AI library already installed."
}

# the emulator engine: Game Learner's own Windows build of stable-retro (it has no official one)
$wheel = Get-ChildItem (Join-Path $App "windows\engine") -Filter "stable_retro-*-win_amd64.whl" -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $wheel) {
    Say "Downloading the emulator engine..."
    try { $rel = Invoke-RestMethod -UseBasicParsing "https://api.github.com/repos/$Repo/releases/latest" } catch { $rel = $null }
    $asset = $rel.assets | Where-Object { $_.name -like "stable_retro-*-win_amd64.whl" } | Select-Object -First 1
    if (-not $asset) { Fail "Couldn't find the emulator engine download. Get the latest release zip from github.com/$Repo/releases and run its setup." }
    $wheelPath = Join-Path (Join-Path $App "windows\engine") $asset.name
    New-Item -ItemType Directory -Force -Path (Split-Path $wheelPath) | Out-Null
    if (-not (Download $asset.browser_download_url $wheelPath)) { Fail "Downloading the emulator engine failed. Check your internet connection and run setup again." }
    $wheel = Get-Item $wheelPath
}
Say "Installing the emulator engine and app libraries..."
& $Uv pip install --python $Py --reinstall-package stable-retro $wheel.FullName -r (Join-Path $App "requirements.txt")
if ($LASTEXITCODE -ne 0) { Fail "Installing the emulator engine failed (see the messages above)." }

Say "Checking everything works..."
& $Py (Join-Path $App "windows\check_install.py")
if ($LASTEXITCODE -ne 0) { Fail "Something didn't install correctly (see above). Run setup again; if it keeps failing, send the log below." }
& $Uv cache clean *> $null   # the downloads aren't needed any more; frees up to a few GB
Say "Engine installed." "Green"

# ------------------------------------------------------------------ 4. shortcuts
Step 4 "Adding shortcuts"
foreach ($f in "launch.ps1", "stop.ps1", "uninstall.ps1", "icon.ico") {
    Copy-Item -Force (Join-Path $App "windows\$f") $Home_
    Unblock-File -Path (Join-Path $Home_ $f) -ErrorAction SilentlyContinue
}
$shell = New-Object -ComObject WScript.Shell
function Shortcut($path, $script, $desc, $hidden = $true) {
    $s = $shell.CreateShortcut($path)
    $s.TargetPath = "$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe"
    $s.Arguments = "-NoProfile $(if ($hidden) { '-WindowStyle Hidden ' })-ExecutionPolicy Bypass -File `"$Home_\$script`""
    $s.IconLocation = "$Home_\icon.ico"
    $s.Description = $desc
    $s.WorkingDirectory = $Home_
    $s.Save()
}
$startMenu = Join-Path ([Environment]::GetFolderPath("Programs")) "Game Learner"
New-Item -ItemType Directory -Force -Path $startMenu | Out-Null
Shortcut (Join-Path ([Environment]::GetFolderPath("Desktop")) "Game Learner.lnk") "launch.ps1" "An AI that teaches itself to play games"
Shortcut (Join-Path $startMenu "Game Learner.lnk") "launch.ps1" "An AI that teaches itself to play games"
Shortcut (Join-Path $startMenu "Stop Game Learner engine.lnk") "stop.ps1" "Stops training and the background engine"
Shortcut (Join-Path $startMenu "Uninstall Game Learner.lnk") "uninstall.ps1" "Removes Game Learner" $false
New-Item -ItemType Directory -Force -Path (Join-Path ([Environment]::GetFolderPath("MyVideos")) "Game Learner") | Out-Null
Say "Shortcuts added to your Desktop and Start menu." "Green"

Say "Game Learner is installed. Open it any time from the Desktop or Start menu." "Green"
Say "Exports are saved to your Videos\Game Learner folder." "Gray"
Stop-Transcript | Out-Null
if ($Unattended) { exit 0 }
$r = Read-Host "  Open Game Learner now? (Y/N)"
if ($r -match "^[Yy]") {
    Start-Process powershell.exe -WindowStyle Hidden -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$Home_\launch.ps1`""
}
