"""Creates Game Learner's Desktop and Start menu shortcuts (run with the app's own Python).

Each shortcut runs the app's pythonw.exe with windows\\launcher.pyw: no console window, no scripts.
Used by setup and by in-app updates.
"""

import ctypes
import os
import sys
from pathlib import Path

import win32com.client

APP = Path(__file__).resolve().parent.parent
HOME = APP.parent
LAUNCHER = APP / "windows" / "launcher.pyw"
ICON = APP / "windows" / "icon.ico"
PYW = Path(sys.executable).with_name("pythonw.exe")


def shell_folder(csidl: int) -> Path:
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf)
    return Path(buf.value)


def make(shell, path: Path, verb: str, desc: str):
    s = shell.CreateShortcut(str(path))
    s.TargetPath = str(PYW)
    s.Arguments = f'"{LAUNCHER}" {verb}'.strip()
    s.IconLocation = str(ICON)
    s.Description = desc
    s.WorkingDirectory = str(APP)
    s.Save()


def main():
    shell = win32com.client.Dispatch("WScript.Shell")
    desktop, programs = shell_folder(0x10), shell_folder(0x02) / "Game Learner"
    programs.mkdir(parents=True, exist_ok=True)
    make(shell, desktop / "Game Learner.lnk", "", "An AI that teaches itself to play games")
    make(shell, programs / "Game Learner.lnk", "", "An AI that teaches itself to play games")
    make(shell, programs / "Stop Game Learner engine.lnk", "stop", "Stops training and the background engine")
    make(shell, programs / "Uninstall Game Learner.lnk", "uninstall", "Removes Game Learner")
    (shell_folder(0x0E) / "Game Learner").mkdir(parents=True, exist_ok=True)  # Videos\Game Learner
    # launchers from older versions (PowerShell scripts) aren't used any more
    for old in ("launch.ps1", "stop.ps1", "uninstall.ps1", "icon.ico"):
        (HOME / old).unlink(missing_ok=True)


if __name__ == "__main__":
    main()
