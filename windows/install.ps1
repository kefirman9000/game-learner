<#
  Game Learner installer for Windows 10 (2004+) and Windows 11.

  What it does:
    1. Turns on WSL2 (Windows' built-in Linux support) if it isn't already. May need one restart.
    2. Creates a private Linux environment called "GameLearner" from the official Ubuntu 24.04 image
       (it does not touch any other Linux you may have installed).
    3. Installs the emulator engine, the AI library and the app inside it.
    4. Adds "Game Learner" to the Desktop and Start menu.

  Run it with "Install Game Learner.bat". Running it again updates the app and keeps your games and runs.
#>
param([switch]$Resume)

# "Continue": in Windows PowerShell 5.1, "Stop" turns any text a native program (wsl.exe) writes
# to stderr into a fatal error. We check exit codes ourselves instead.
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
$Distro = "GameLearner"
$Home_ = Join-Path $env:LOCALAPPDATA "GameLearner"
$AppDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
New-Item -ItemType Directory -Force -Path $Home_ | Out-Null
Start-Transcript -Path (Join-Path $Home_ "install.log") -Append | Out-Null

function Say($text, $color = "White") { Write-Host ""; Write-Host "  $text" -ForegroundColor $color }
function Step($n, $text) { Write-Host ""; Write-Host "  [$n/5] $text" -ForegroundColor Cyan }
function Fail($text) {
    Say $text "Red"
    Say "A log was saved to $Home_\install.log" "DarkGray"
    Read-Host "  Press Enter to close"
    Stop-Transcript | Out-Null
    exit 1
}
function Distros {
    $old = [Console]::OutputEncoding
    [Console]::OutputEncoding = [System.Text.Encoding]::Unicode   # wsl.exe prints UTF-16
    try { $out = & wsl.exe --list --quiet 2>$null } finally { [Console]::OutputEncoding = $old }
    return @($out | ForEach-Object { ($_ -replace "`0", "").Trim() } | Where-Object { $_ })
}
function InDistro([string]$cmd) {
    & wsl.exe -d $Distro -u root --exec bash -lc $cmd | Out-Host   # show progress on screen
    return $LASTEXITCODE
}

Clear-Host
Write-Host ""
Write-Host "   ==========================================" -ForegroundColor Blue
Write-Host "     Game Learner setup" -ForegroundColor White
Write-Host "     An AI that teaches itself to play games" -ForegroundColor Gray
Write-Host "   ==========================================" -ForegroundColor Blue

# ------------------------------------------------------------------ admin
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
    Say "Asking Windows for permission to install (click Yes)..." "Yellow"
    $args_ = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    if ($Resume) { $args_ += " -Resume" }
    Start-Process powershell.exe -Verb RunAs -ArgumentList $args_
    Stop-Transcript | Out-Null
    exit 0
}

# ------------------------------------------------------------------ 1. WSL
Step 1 "Checking Windows' Linux support (WSL2)"
$build = [int](Get-CimInstance Win32_OperatingSystem).BuildNumber
if ($build -lt 19041) { Fail "Windows 10 version 2004 or newer (or Windows 11) is required. Please run Windows Update first." }

function WslWorks { & wsl.exe --status *> $null; return ($LASTEXITCODE -eq 0) }
$wslOk = WslWorks
if (-not $wslOk) {
    # older Windows 10 has a built-in wsl.exe that needs updating to the current version first
    & wsl.exe --update *> $null
    $wslOk = WslWorks
}
if (-not $wslOk -and $Resume) {
    Fail "WSL still isn't working after the restart. Make sure virtualization is enabled in your BIOS/UEFI (Intel VT-x, AMD-V or SVM) and Windows is up to date, then run setup again."
}
if (-not $wslOk) {
    Say "Turning on WSL2. This downloads a few components from Microsoft..."
    & wsl.exe --install --no-distribution
    if ($LASTEXITCODE -ne 0) {
        # fallback for builds whose wsl.exe doesn't know --install: switch the Windows features on directly
        & dism.exe /online /enable-feature /featurename:Microsoft-Windows-Subsystem-Linux /all /norestart | Out-Host
        & dism.exe /online /enable-feature /featurename:VirtualMachinePlatform /all /norestart | Out-Host
        if ($LASTEXITCODE -ne 0 -and $LASTEXITCODE -ne 3010) {
            Fail "Windows couldn't turn on WSL. Make sure virtualization is enabled in your BIOS/UEFI (often called Intel VT-x, AMD-V or SVM), then run setup again."
        }
    }
    # continue automatically after the restart
    $cont = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Resume"
    New-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce" -Name "GameLearnerSetup" -Value $cont -PropertyType String -Force | Out-Null
    Say "WSL is installed. Windows needs to restart once; setup continues by itself after you sign back in." "Yellow"
    $r = Read-Host "  Restart now? (Y/N)"
    Stop-Transcript | Out-Null
    if ($r -match "^[Yy]") { Restart-Computer -Force }
    exit 0
}
& wsl.exe --update *> $null
& wsl.exe --set-default-version 2 *> $null

# WSL can answer --status while the virtual machine side is still off, which makes creating the
# Linux environment fail later with HCS_E_SERVICE_NOT_AVAILABLE. Check and fix that part here.
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
$hypervisorOn = [bool](Get-CimInstance Win32_ComputerSystem).HypervisorPresent
if (-not $hypervisorOn -and $cpu.VirtualizationFirmwareEnabled -eq $false) {
    Fail "Virtualization is turned off in your PC's BIOS/UEFI. Restart into the BIOS (usually F2, F10, Del or Esc at startup), turn on 'Intel VT-x' / 'Intel Virtualization Technology' or 'AMD SVM' / 'AMD-V', save, then run setup again."
}
$changed = $false
$vmp = Get-WindowsOptionalFeature -Online -FeatureName VirtualMachinePlatform -ErrorAction SilentlyContinue
if ($vmp -and $vmp.State -eq "Disabled") {
    Say "Turning on Windows' Virtual Machine Platform..."
    & dism.exe /online /enable-feature /featurename:VirtualMachinePlatform /all /norestart | Out-Host
    if ($LASTEXITCODE -ne 0 -and $LASTEXITCODE -ne 3010) { Fail "Windows couldn't turn on Virtual Machine Platform. Run Windows Update, then run setup again." }
    $changed = $true
}
$launch = (& bcdedit.exe /enum "{current}" 2>$null | Select-String -Pattern "hypervisorlaunchtype\s+(\S+)").Matches.Groups[1].Value
if ($launch -and $launch -ne "Auto") {
    Say "Switching on the Windows hypervisor (it was set to '$launch')..."
    & bcdedit.exe /set "{current}" hypervisorlaunchtype auto | Out-Null
    $changed = $true
}
if (-not $changed -and -not $hypervisorOn -and $Resume) {
    Fail "Windows' virtual machine support still isn't running after the restart. Make sure virtualization is enabled in your BIOS/UEFI (Intel VT-x, AMD-V or SVM), then run setup again."
}
if ($changed -or -not $hypervisorOn) {
    # something was just switched on, or is waiting for a restart to take effect
    $cont = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Resume"
    New-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce" -Name "GameLearnerSetup" -Value $cont -PropertyType String -Force | Out-Null
    Say "Virtual machine support is switched on. Windows needs to restart once; setup continues by itself after you sign back in." "Yellow"
    $r = Read-Host "  Restart now? (Y/N)"
    Stop-Transcript | Out-Null
    if ($r -match "^[Yy]") { Restart-Computer -Force }
    exit 0
}
Say "WSL2 is ready." "Green"

# ------------------------------------------------------------------ 2. Linux environment
Step 2 "Setting up Game Learner's private Linux environment"
if ((Distros) -notcontains $Distro) {
    Say "Finding the latest Ubuntu 24.04 image..."
    $base = "https://releases.ubuntu.com/noble/"
    try { $page = (Invoke-WebRequest -UseBasicParsing -ErrorAction Stop $base).Content } catch { Fail "Couldn't reach releases.ubuntu.com. Check your internet connection and try again." }
    # newest point release, e.g. ubuntu-24.04.5-wsl-amd64.wsl
    $best = -1; $file = $null
    foreach ($m in [regex]::Matches($page, 'ubuntu-24\.04(?:\.(\d+))?-wsl-amd64\.wsl')) {
        $point = if ($m.Groups[1].Success) { [int]$m.Groups[1].Value } else { 0 }
        if ($point -gt $best) { $best = $point; $file = $m.Value }
    }
    if (-not $file) { Fail "Couldn't find the Ubuntu WSL image on releases.ubuntu.com." }
    $img = Join-Path $Home_ $file
    if (-not (Test-Path $img)) {
        Say "Downloading $file (about 350 MB)..."
        & curl.exe -L --fail --progress-bar -o "$img.part" "$base$file"
        if ($LASTEXITCODE -ne 0) { Fail "The download failed. Check your internet connection and run setup again." }
        Move-Item -Force "$img.part" $img
    }
    Say "Checking the download is genuine..."
    $sums = ""
    try { $sums = (Invoke-WebRequest -UseBasicParsing -ErrorAction Stop "${base}SHA256SUMS").Content } catch { }
    $expected = ([regex]::Match($sums, "([0-9a-f]{64})\s+\*?$([regex]::Escape($file))")).Groups[1].Value
    $actual = (Get-FileHash -Algorithm SHA256 $img).Hash.ToLower()
    if ($expected -and $expected -ne $actual) {
        Remove-Item $img -Force
        Fail "The downloaded image didn't match Ubuntu's checksum (it was probably cut off). Run setup again to re-download."
    }
    $target = Join-Path $Home_ "linux"
    New-Item -ItemType Directory -Force -Path $target | Out-Null
    Say "Creating the environment (a minute or two)..."
    & wsl.exe --import $Distro $target $img --version 2
    if ($LASTEXITCODE -ne 0) {
        & wsl.exe --install --from-file $img --name $Distro --location $target --no-launch
        if ($LASTEXITCODE -ne 0) { Fail "Windows couldn't create the Linux environment. If you saw HCS_E_SERVICE_NOT_AVAILABLE above, virtualization isn't running: turn on Intel VT-x / AMD SVM in your BIOS/UEFI, restart, and run setup again. Otherwise try 'wsl --update' in a terminal, then run setup again." }
    }
    # run as root without the first-run user prompt; keep Windows interop for opening folders
    InDistro "printf '[user]\ndefault=root\n[interop]\nenabled=true\nappendWindowsPath=true\n' > /etc/wsl.conf; [ -f /etc/wsl-distribution.conf ] && sed -i '/^\[oobe\]/,/^\[/{/^command/d}' /etc/wsl-distribution.conf; true" | Out-Null
    & wsl.exe --terminate $Distro *> $null
    Remove-Item $img -Force -ErrorAction SilentlyContinue
}
Say "Linux environment ready." "Green"

# ------------------------------------------------------------------ 3. app + engine
Step 3 "Installing the emulator engine, AI library and app (5-15 minutes the first time)"
$gpu = (Get-CimInstance Win32_VideoController | Where-Object { $_.Name -match "NVIDIA" } | Select-Object -First 1).Name
if ($gpu) { Say "Found ${gpu}: installing the GPU version of the AI library." "Green" }
else { Say "No NVIDIA graphics card found: installing the CPU version (smaller, works on any PC)." }
$src = (& wsl.exe -d $Distro -u root --exec wslpath -a "$AppDir").Trim()
$flag = if ($gpu) { "gpu" } else { "cpu" }
$code = InDistro "mkdir -p /opt/game-learner && cp -r '$src/learner.py' '$src/gamelearner' '$src/requirements.txt' '$src/README.md' '$src/windows' /opt/game-learner/ && bash /opt/game-learner/windows/setup_engine.sh $flag"
if ($code -ne 0) { Fail "Installing the engine failed (see the messages above)." }
Say "Engine installed." "Green"

# ------------------------------------------------------------------ 4. shortcuts
Step 4 "Adding shortcuts"
foreach ($f in "launch.ps1", "stop.ps1", "uninstall.ps1", "icon.ico") {
    Copy-Item -Force (Join-Path $PSScriptRoot $f) $Home_
    Unblock-File -Path (Join-Path $Home_ $f) -ErrorAction SilentlyContinue   # downloaded files are marked; clear it
}
$shell = New-Object -ComObject WScript.Shell
function Shortcut($path, $script, $desc) {
    $s = $shell.CreateShortcut($path)
    $s.TargetPath = "$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe"
    $s.Arguments = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Home_\$script`""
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
$u = $shell.CreateShortcut((Join-Path $startMenu "Uninstall Game Learner.lnk"))
$u.TargetPath = "$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe"
$u.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$Home_\uninstall.ps1`""
$u.IconLocation = "$Home_\icon.ico"
$u.Save()
New-Item -ItemType Directory -Force -Path (Join-Path ([Environment]::GetFolderPath("MyVideos")) "Game Learner") | Out-Null
Say "Shortcuts added to your Desktop and Start menu." "Green"

# ------------------------------------------------------------------ 5. done
Step 5 "All done"
Say "Game Learner is installed. Open it any time from the Desktop or Start menu." "Green"
Say "Exports are saved to your Videos\Game Learner folder." "Gray"
Stop-Transcript | Out-Null
$r = Read-Host "  Open Game Learner now? (Y/N)"
if ($r -match "^[Yy]") {
    Start-Process powershell.exe -WindowStyle Hidden -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$Home_\launch.ps1`""
}
