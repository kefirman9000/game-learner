"""Game Learner's Windows launcher: what the Desktop and Start menu shortcuts run.

    pythonw launcher.pyw              start the engine if needed and open the app window
    pythonw launcher.pyw stop         stop the engine and any training
    pythonw launcher.pyw uninstall    remove Game Learner

Runs with the app's own pythonw.exe, so there's no console window and no PowerShell.
"""

import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

APP = Path(__file__).resolve().parent.parent           # %LOCALAPPDATA%\GameLearner\app
HOME = APP.parent                                      # %LOCALAPPDATA%\GameLearner
PY = APP / ".venv" / "Scripts" / "python.exe"
URL = "http://127.0.0.1:8765"
NO_WINDOW = 0x08000000                                 # CREATE_NO_WINDOW
TITLE = "Game Learner"


def message(text, kind="info", question=False) -> bool:
    flags = {"info": 0x40, "warning": 0x30, "error": 0x10, "question": 0x20}[kind] | (0x4 if question else 0)
    return ctypes.windll.user32.MessageBoxW(None, text, TITLE, flags | 0x10000) == 6  # 6 = Yes


def system():
    try:
        with urllib.request.urlopen(URL + "/api/system", timeout=2) as r:
            return json.loads(r.read())
    except Exception:
        return None


def start_engine() -> bool:
    if system():
        return True
    env = dict(os.environ, PYTHONUTF8="1", PYTHONUNBUFFERED="1")
    log = open(APP / "server.log", "a")
    subprocess.Popen([str(PY), str(APP / "learner.py"), "gui", "--no-browser"], cwd=str(APP), env=env,
                     stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    splash = Splash()
    try:
        for _ in range(240):
            if system():
                return True
            splash.wait(0.5)
    finally:
        splash.close()
    return False


class Splash:
    """A small "Starting..." window so a slow start doesn't look like nothing happened."""

    def __init__(self):
        self.root = None
        try:
            import tkinter as tk
            self.root = tk.Tk()
            self.root.title(TITLE)
            self.root.resizable(False, False)
            self.root.attributes("-topmost", True)
            icon = APP / "windows" / "icon.ico"
            if icon.exists():
                self.root.iconbitmap(str(icon))
            tk.Label(self.root, text="Starting Game Learner...", font=("Segoe UI", 11), padx=40, pady=24).pack()
            self.root.update_idletasks()
            w, h = self.root.winfo_width(), self.root.winfo_height()
            self.root.geometry(f"+{(self.root.winfo_screenwidth() - w) // 2}+{(self.root.winfo_screenheight() - h) // 2}")
            self.root.update()
        except Exception:
            self.root = None

    def wait(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            if self.root:
                try:
                    self.root.update()
                except Exception:
                    self.root = None
            time.sleep(0.05)

    def close(self):
        if self.root:
            try:
                self.root.destroy()
            except Exception:
                pass


def open_window():
    edge = next((p for p in (Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
                             Path(os.environ.get("ProgramFiles", r"C:\Program Files")))
                 if (p / "Microsoft" / "Edge" / "Application" / "msedge.exe").exists()), None)
    if edge:
        # app mode = its own window, no tabs or address bar, remembers its size
        subprocess.Popen([str(edge / "Microsoft" / "Edge" / "Application" / "msedge.exe"), f"--app={URL}",
                          "--window-size=1440,920", "--no-first-run", "--no-default-browser-check",
                          f"--user-data-dir={HOME / 'window'}"])
    else:
        os.startfile(URL)


def engine_processes():
    """The app server, training runs and their game-copy processes: all run Game Learner's Python."""
    import psutil
    me = os.getpid()
    home = str(HOME).lower()
    for p in psutil.process_iter(["pid", "exe"]):
        try:
            exe = (p.info["exe"] or "").lower()
            if p.info["pid"] != me and exe.startswith(home) and Path(exe).name == "python.exe":
                yield p
        except Exception:
            continue


def stop_engine():
    procs = list(engine_processes())
    for p in procs:
        try:
            p.kill()
        except Exception:
            pass
    import psutil
    psutil.wait_procs(procs, timeout=10)


def shell_folder(csidl: int) -> Path:
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf)
    return Path(buf.value)


def cmd_open(no_window=False):
    if not PY.exists():
        message("Game Learner isn't fully installed. Run 'Install Game Learner.bat' again.", "error")
        return 1
    if not start_engine():
        message("Game Learner's engine didn't start.\n\nTry 'Stop Game Learner engine' from the Start menu, then "
                "open it again. If it still fails, run 'Install Game Learner.bat' again to repair it.\n\n"
                f"Details are in {APP / 'server.log'}", "error")
        return 1
    if not no_window:
        open_window()
    return 0


def cmd_stop(ask=True):
    info = system() or {}
    if ask:
        text = ("The AI is still training.\n\nStop the engine anyway? Progress since the last milestone will be lost. "
                "(To stop cleanly, use 'Stop & save' on the Dashboard first.)") if info.get("training") \
            else "Stop the Game Learner engine?"
        if not message(text, "warning" if info.get("training") else "question", question=True):
            return 0
    stop_engine()
    if ask:
        message("Game Learner's engine is stopped.")
    return 0


def cmd_uninstall():
    if not message("Uninstall Game Learner?\n\nThis deletes the app, your added games, save states and ALL training "
                   "runs and recordings inside it.\n\nFiles you exported to Videos\\Game Learner are kept.",
                   "warning", question=True):
        return 0
    stop_engine()
    if shutil.which("wsl.exe"):  # older versions ran inside a WSL Linux environment
        for args in (["--terminate", "GameLearner"], ["--unregister", "GameLearner"]):
            subprocess.run(["wsl.exe", *args], capture_output=True, creationflags=NO_WINDOW)
    (shell_folder(0x10) / "Game Learner.lnk").unlink(missing_ok=True)     # Desktop (may be on OneDrive)
    shutil.rmtree(shell_folder(0x02) / TITLE, ignore_errors=True)        # Start menu > Programs
    message("Game Learner has been removed.")
    # this Python lives in the folder being deleted, so finish from a separate process after we exit
    subprocess.Popen(f'cmd.exe /c timeout /t 2 /nobreak >nul & rmdir /s /q "{HOME}"', creationflags=NO_WINDOW,
                     cwd=os.environ.get("TEMP", "C:\\"))
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    cmd = args[0] if args and not args[0].startswith("--") else "open"
    if cmd == "stop":
        sys.exit(cmd_stop(ask="--yes" not in args))
    if cmd == "uninstall":
        sys.exit(cmd_uninstall())
    sys.exit(cmd_open(no_window="--no-window" in args))
