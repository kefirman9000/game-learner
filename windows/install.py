"""Game Learner installer for Windows 10 and 11 (started by "Install Game Learner.bat").

Everything runs natively on Windows: no Linux, no WSL, no PowerShell, no restarts and no
administrator rights.
  1. Copies the app to %LOCALAPPDATA%\\GameLearner\\app (your games, runs and settings are kept).
  2. Creates a private Python environment just for Game Learner.
  3. Installs the AI library (with NVIDIA GPU support if you have one), the emulator engine and the app.
  4. Adds "Game Learner" to the Desktop and Start menu.
Running it again updates or repairs the app.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import winreg
from pathlib import Path

REPO = "kefirman9000/game-learner"
PY_VERSION = "3.12"
SRC = Path(__file__).resolve().parent.parent
HOME = Path(os.environ["LOCALAPPDATA"]) / "GameLearner"
APP = HOME / "app"
PY = APP / ".venv" / "Scripts" / "python.exe"
PYW = APP / ".venv" / "Scripts" / "pythonw.exe"
CODE = ["learner.py", "gamelearner", "requirements.txt", "README.md", "windows", "Install Game Learner.bat", "VERSION.json"]
UNATTENDED = "--unattended" in sys.argv
HOME.mkdir(parents=True, exist_ok=True)
LOG = open(HOME / "install.log", "a", encoding="utf-8")
os.system("")  # turn on colour codes in the console

COLORS = {"green": "92", "red": "91", "yellow": "93", "cyan": "96", "gray": "90", "white": "97"}


def say(text, color="white"):
    print(f"\n  \033[{COLORS[color]}m{text}\033[0m", flush=True)
    LOG.write(f"\n  {text}\n")
    LOG.flush()


def step(n, text):
    say(f"[{n}/4] {text}", "cyan")


def fail(text):
    say(text, "red")
    say(f"A log was saved to {HOME / 'install.log'}", "gray")
    if not UNATTENDED:
        input("\n  Press Enter to close ")
    sys.exit(1)


def run(cmd, quiet=False) -> int:
    """Run a program, showing (and logging) what it prints."""
    env = dict(os.environ, PYTHONUTF8="1")
    p = subprocess.Popen([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                         text=True, encoding="utf-8", errors="replace")
    for line in p.stdout:
        LOG.write(line)
        if not quiet:
            print("    " + line.rstrip(), flush=True)
    LOG.flush()
    return p.wait()


def retry(fn, *args, tries=60):
    """Antivirus scanners briefly hold new or deleted files open; wait for them instead of failing."""
    for i in range(tries):
        try:
            return fn(*args)
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.25)


def sync(src: Path, dst: Path):
    """Make dst a copy of src by overwriting files in place, then removing ones that no longer exist.

    (Deleting a folder and immediately recreating the same file names fails on Windows while an
    antivirus still has the deleted files open.)"""
    if src.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        retry(shutil.copyfile, src, dst)
        return
    wanted = set()
    for f in src.rglob("*"):
        rel = f.relative_to(src)
        wanted.add(rel)
        if f.is_dir():
            (dst / rel).mkdir(parents=True, exist_ok=True)
        else:
            (dst / rel).parent.mkdir(parents=True, exist_ok=True)
            retry(shutil.copyfile, f, dst / rel)
    keep = ("uv.exe", ".whl")  # added by the release zip; setup reuses them on repair
    for f in sorted(dst.rglob("*"), reverse=True):
        rel = f.relative_to(dst)
        if rel in wanted or f.name.endswith(keep) or "__pycache__" in rel.parts:
            continue
        try:
            retry(f.rmdir if f.is_dir() else f.unlink, tries=8)
        except OSError:
            pass  # a leftover file is harmless


def uv() -> Path:
    exe = APP / "windows" / "uv.exe"
    if not exe.exists():
        found = shutil.which("uv") or os.environ.get("UV")
        if not found:
            fail("uv.exe is missing. Download the latest release zip from "
                 f"github.com/{REPO}/releases and run its Install Game Learner.bat.")
        return Path(found)
    return exe


def nvidia_gpu() -> str | None:
    """Name of an NVIDIA graphics card, read from the display-adapter entries in the registry."""
    key = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
            for i in range(64):
                try:
                    with winreg.OpenKey(k, winreg.EnumKey(k, i)) as sub:
                        name = str(winreg.QueryValueEx(sub, "DriverDesc")[0])
                        if "nvidia" in name.lower():
                            return name
                except OSError:
                    continue
    except OSError:
        pass
    return None


def stop_engine():
    import psutil  # supplied by the .bat ("uv run --with psutil")
    home = str(HOME).lower()
    me = psutil.Process()
    spare = {me.pid, *(p.pid for p in me.parents())}  # this setup and the uv/cmd that started it
    procs = []
    for p in psutil.process_iter(["pid", "exe"]):
        try:
            if p.info["pid"] not in spare and (p.info["exe"] or "").lower().startswith(home):
                p.kill()
                procs.append(p)
        except Exception:
            continue
    psutil.wait_procs(procs, timeout=10)


def py_check(code: str) -> int:
    """Exit code of a snippet run by the app's Python, or -1 if that Python doesn't exist yet."""
    if not PY.exists():
        return -1
    return subprocess.run([str(PY), "-c", code], capture_output=True).returncode


def latest_engine_wheel(dest: Path) -> Path:
    with urllib.request.urlopen(f"https://api.github.com/repos/{REPO}/releases/latest", timeout=30) as r:
        rel = json.loads(r.read())
    asset = next((a for a in rel.get("assets", []) if a["name"].startswith("stable_retro-")
                  and a["name"].endswith("win_amd64.whl")), None)
    if not asset:
        raise RuntimeError("no engine download in the latest release")
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / asset["name"]
    urllib.request.urlretrieve(asset["browser_download_url"], out)
    return out


def main():
    LOG.write(f"\n===== setup {time.strftime('%Y-%m-%d %H:%M:%S')} from {SRC}\n")
    if not UNATTENDED:
        os.system("cls")
    print("\n   \033[94m==========================================\033[0m")
    print("     \033[97mGame Learner setup\033[0m")
    print("     \033[90mAn AI that teaches itself to play games\033[0m")
    print("   \033[94m==========================================\033[0m")
    if sys.getwindowsversion().build < 17763:
        fail("Windows 10 version 1809 or newer (or Windows 11) is required. Please run Windows Update first.")

    # ---------------------------------------------------------------- 1. app files
    step(1, "Copying Game Learner")
    stop_engine()
    APP.mkdir(parents=True, exist_ok=True)
    if SRC != APP:
        # code only; runs\, games\, states\ and settings.json in the app folder are never touched
        for item in CODE:
            if (SRC / item).exists():
                sync(SRC / item, APP / item)
    for d in ("runs", "games", "states"):
        (APP / d).mkdir(exist_ok=True)
    # older versions kept everything in a WSL Linux environment; bring its games and runs over if it's there
    old = Path(r"\\wsl.localhost\GameLearner\opt\game-learner")
    try:
        if not any((APP / "runs").iterdir()) and old.exists():
            say("Bringing over your games and runs from the previous version...")
            for d in ("runs", "games", "states"):
                if (old / d).exists():
                    shutil.copytree(old / d, APP / d, dirs_exist_ok=True)
            if (old / "settings.json").exists():
                shutil.copy2(old / "settings.json", APP / "settings.json")
    except OSError:
        pass
    shutil.rmtree(HOME / "linux", ignore_errors=True)
    for leftover in HOME.glob("*.wsl"):
        leftover.unlink(missing_ok=True)
    say("App files ready.", "green")

    # ---------------------------------------------------------------- 2. Python
    step(2, "Setting up Game Learner's own Python")
    UV = uv()
    # the official python.org build the .bat downloaded (its python.exe is signed by the PSF)
    base = Path(os.environ.get("GL_PY") or HOME / "python312" / "python.exe")
    cfg = APP / ".venv" / "pyvenv.cfg"
    if py_check("import sys") != 0 or not cfg.exists() or str(base.parent).lower() not in cfg.read_text().lower():
        shutil.rmtree(APP / ".venv", ignore_errors=True)
        if run([base, "-m", "venv", APP / ".venv"]) != 0 or not PY.exists():
            fail("Couldn't create Game Learner's Python environment. If your antivirus quarantined a python.exe, "
                 "restore it (it's the official python.org build) and run setup again.")
    say("Python ready.", "green")

    # ---------------------------------------------------------------- 3. libraries
    step(3, "Installing the AI library, emulator engine and app (5-15 minutes the first time)")
    gpu = nvidia_gpu()
    # 0 = GPU build working, 4 = GPU build but the driver can't use it, 3 = CPU build, other = missing
    torch_state = py_check("import torch, sys; sys.exit(0 if torch.cuda.is_available() else (4 if torch.version.cuda else 3))")
    pip = [UV, "pip", "install", "--python", PY]
    if gpu and torch_state == 4:
        say("The GPU version of the AI library is installed, but the NVIDIA driver can't run it. Update your "
            "NVIDIA driver to train on the GPU (it uses the CPU until then).", "yellow")
    elif gpu and torch_state != 0:
        say(f"Found {gpu}: installing the GPU version of the AI library (about 2.5 GB, be patient)...", "green")
        if run([*pip, "--reinstall-package", "torch", "torch", "--index-url", "https://download.pytorch.org/whl/cu128"]) != 0:
            fail("Installing the AI library failed (see above). Check your internet connection and run setup again.")
    elif not gpu and torch_state not in (0, 3, 4):
        say("No NVIDIA graphics card found: installing the CPU version of the AI library (about 200 MB)...")
        if run([*pip, "torch", "--index-url", "https://download.pytorch.org/whl/cpu"]) != 0:
            fail("Installing the AI library failed (see above). Check your internet connection and run setup again.")
    else:
        say("AI library already installed.")

    # the emulator engine: Game Learner's own Windows build of stable-retro (it has no official one)
    engine_dir = APP / "windows" / "engine"
    wheel = next(iter(sorted(engine_dir.glob("stable_retro-*-win_amd64.whl"))), None) if engine_dir.exists() else None
    if not wheel:
        say("Downloading the emulator engine...")
        try:
            wheel = latest_engine_wheel(engine_dir)
        except Exception as e:
            fail(f"Couldn't download the emulator engine ({e}). Check your internet connection and run setup again.")
    say("Installing the emulator engine and app libraries...")
    if run([*pip, "--reinstall-package", "stable-retro", wheel, "pywin32", "-r", APP / "requirements.txt"]) != 0:
        fail("Installing the emulator engine failed (see above).")

    say("Checking everything works...")
    if run([PY, APP / "windows" / "check_install.py"]) != 0 or not PYW.exists():
        fail("Something didn't install correctly (see above). Run setup again; if it keeps failing, send the log below.")
    say("Engine installed.", "green")
    say("Cleaning up the temporary downloads (frees up to a few GB; can take a few minutes)...")
    run([UV, "cache", "clean"], quiet=True)

    # ---------------------------------------------------------------- 4. shortcuts
    step(4, "Adding shortcuts")
    # the shortcuts run the app's own pythonw.exe with launcher.pyw: no console window, no scripts
    if run([PY, APP / "windows" / "shortcuts.py"]) != 0:
        fail("Couldn't create the shortcuts (see above).")
    say("Shortcuts added to your Desktop and Start menu.", "green")

    say("Game Learner is installed. Open it any time from the Desktop or Start menu.", "green")
    say("Exports are saved to your Videos\\Game Learner folder.", "gray")
    if UNATTENDED:
        return
    if input("\n  Open Game Learner now? (Y/N) ").strip().lower().startswith("y"):
        subprocess.Popen([str(PYW), str(APP / "windows" / "launcher.pyw")], cwd=str(APP))


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except BaseException as e:  # noqa: BLE001 - show anything unexpected instead of vanishing
        import traceback
        LOG.write(traceback.format_exc())
        fail(f"Setup hit an unexpected problem: {e}")
