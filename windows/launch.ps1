# Opens Game Learner: starts the engine in the background (if needed) and opens the app window.
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
$Home_ = Join-Path $env:LOCALAPPDATA "GameLearner"
$App = Join-Path $Home_ "app"
$Py = Join-Path $App ".venv\Scripts\python.exe"
$Log = Join-Path $App "server.log"
$Url = "http://localhost:8765"
Add-Type -AssemblyName System.Windows.Forms, System.Drawing

function Ready {
    try { return (Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop "$Url/api/system").StatusCode -eq 200 }
    catch { return $false }
}
function OpenApp {
    $edge = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
              "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($edge) {
        # app mode = its own window, no tabs or address bar, remembers its size
        Start-Process $edge -ArgumentList "--app=$Url", "--window-size=1440,920", "--no-first-run", "--no-default-browser-check", "--user-data-dir=`"$Home_\window`""
    } else {
        Start-Process $Url
    }
}

if (-not (Test-Path $Py)) {
    [Windows.Forms.MessageBox]::Show("Game Learner isn't fully installed. Run 'Install Game Learner.bat' again.", "Game Learner", "OK", "Error") | Out-Null
    exit 1
}

if (-not (Ready)) {
    # small "starting" window so a slow start doesn't look like nothing happened
    $form = New-Object Windows.Forms.Form
    $form.Text = "Game Learner"; $form.Size = New-Object Drawing.Size(380, 140)
    $form.StartPosition = "CenterScreen"; $form.FormBorderStyle = "FixedDialog"; $form.MaximizeBox = $false; $form.TopMost = $true
    $icon = Join-Path $PSScriptRoot "icon.ico"; if (Test-Path $icon) { $form.Icon = New-Object Drawing.Icon($icon) }
    $label = New-Object Windows.Forms.Label
    $label.Text = "Starting Game Learner..."
    $label.AutoSize = $false; $label.Size = New-Object Drawing.Size(340, 60); $label.Location = New-Object Drawing.Point(18, 22)
    $label.Font = New-Object Drawing.Font("Segoe UI", 10)
    $form.Controls.Add($label); $form.Show(); [Windows.Forms.Application]::DoEvents()

    $env:PYTHONUTF8 = "1"; $env:PYTHONUNBUFFERED = "1"
    Start-Process cmd.exe -WindowStyle Hidden -WorkingDirectory $App `
        -ArgumentList "/c `"`"$Py`" `"$App\learner.py`" gui --no-browser >> `"$Log`" 2>&1`""
    $ok = $false
    for ($i = 0; $i -lt 120; $i++) {
        Start-Sleep -Milliseconds 500; [Windows.Forms.Application]::DoEvents()
        if (Ready) { $ok = $true; break }
    }
    $form.Close()
    if (-not $ok) {
        [Windows.Forms.MessageBox]::Show(
            "Game Learner's engine didn't start.`n`nTry 'Stop Game Learner engine' from the Start menu, then open it again. If it still fails, run 'Install Game Learner.bat' again to repair it.`n`nDetails are in $Log",
            "Game Learner", "OK", "Error") | Out-Null
        exit 1
    }
}
OpenApp
