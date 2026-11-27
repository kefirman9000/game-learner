# Removes Game Learner. Exported videos in Videos\Game Learner are kept.
Add-Type -AssemblyName System.Windows.Forms
$r = [Windows.Forms.MessageBox]::Show(
    "Uninstall Game Learner?`n`nThis deletes the app, your added games, save states and ALL training runs and recordings inside it.`n`nFiles you exported to Videos\Game Learner are kept.",
    "Uninstall Game Learner", "YesNo", "Warning")
if ($r -ne "Yes") { exit 0 }
& wsl.exe --terminate GameLearner | Out-Null
& wsl.exe --unregister GameLearner | Out-Null
Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path ([Environment]::GetFolderPath("Desktop")) "Game Learner.lnk")
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue (Join-Path ([Environment]::GetFolderPath("Programs")) "Game Learner")
$home_ = Join-Path $env:LOCALAPPDATA "GameLearner"
Start-Process cmd.exe -WindowStyle Hidden -ArgumentList "/c timeout /t 2 >nul & rmdir /s /q `"$home_`""
[Windows.Forms.MessageBox]::Show("Game Learner has been removed.", "Game Learner") | Out-Null
