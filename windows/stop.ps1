# Stops the Game Learner engine (and any training in progress) to free up the PC.
Add-Type -AssemblyName System.Windows.Forms
$training = $false
try {
    $sys = Invoke-RestMethod -TimeoutSec 3 "http://localhost:8765/api/system"
    $training = [bool]$sys.training
} catch { }
$msg = if ($training) {
    "The AI is still training.`n`nStop the engine anyway? Progress since the last milestone will be lost. (To stop cleanly, use 'Stop & save' on the Dashboard first.)"
} else { "Stop the Game Learner engine?" }
$r = [Windows.Forms.MessageBox]::Show($msg, "Game Learner", "YesNo", $(if ($training) { "Warning" } else { "Question" }))
if ($r -eq "Yes") {
    & wsl.exe --terminate GameLearner | Out-Null
    [Windows.Forms.MessageBox]::Show("Game Learner's engine is stopped.", "Game Learner") | Out-Null
}
