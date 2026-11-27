# Removes Game Learner. Exported videos in Videos\Game Learner are kept.
Add-Type -AssemblyName System.Windows.Forms
$Home_ = Join-Path $env:LOCALAPPDATA "GameLearner"
$App = Join-Path $Home_ "app"
$r = [Windows.Forms.MessageBox]::Show(
    "Uninstall Game Learner?`n`nThis deletes the app, your added games, save states and ALL training runs and recordings inside it.`n`nFiles you exported to Videos\Game Learner are kept.",
    "Uninstall Game Learner", "YesNo", "Warning")
if ($r -ne "Yes") { exit 0 }
Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($Home_, "OrdinalIgnoreCase")) -or
                   ($_.CommandLine -and $_.CommandLine.IndexOf($App, [StringComparison]::OrdinalIgnoreCase) -ge 0) } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
# older versions ran inside a WSL Linux environment; remove it too if it exists
if (Get-Command wsl.exe -ErrorAction SilentlyContinue) {
    & wsl.exe --terminate GameLearner *> $null
    & wsl.exe --unregister GameLearner *> $null
}
Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path ([Environment]::GetFolderPath("Desktop")) "Game Learner.lnk")
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue (Join-Path ([Environment]::GetFolderPath("Programs")) "Game Learner")
# this script lives in the folder being deleted, so finish the job from a separate process
Start-Process cmd.exe -WindowStyle Hidden -ArgumentList "/c timeout /t 2 >nul & rmdir /s /q `"$Home_`""
[Windows.Forms.MessageBox]::Show("Game Learner has been removed.", "Game Learner") | Out-Null
