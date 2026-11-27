"""One-click updates from GitHub.

Checks the repo's main branch for new commits, downloads it, copies the new
code over the installed app (your runs, games, save states and settings are
never touched), installs any new requirements, then restarts the app server.
Training that's already running keeps going on the code it started with.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

from . import games

REPO = "kefirman9000/game-learner"
BRANCH = "main"
APP = games.PROJECT_DIR
VERSION_FILE = APP / "VERSION.json"
# code that an update replaces; everything else (runs/, games/, states/, settings.json...) is left alone
CODE = ["learner.py", "gamelearner", "requirements.txt", "README.md", "windows",
        "Install Game Learner.bat", ".gitattributes", ".gitignore"]

_cache: dict = {}


def _get(url: str, timeout=20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "GameLearner-updater",
                                               "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def installed() -> dict:
    try:
        return json.loads(VERSION_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def check(force=False) -> dict:
    """Compare the installed commit with the newest commit on GitHub."""
    if not force and _cache.get("at", 0) > time.time() - 600:
        return _cache["result"]
    cur = installed()
    out = {"repo": REPO, "current": cur.get("sha"), "current_date": cur.get("date"),
           "current_message": cur.get("message")}
    try:
        data = json.loads(_get(f"https://api.github.com/repos/{REPO}/commits/{BRANCH}"))
        out.update(latest=data["sha"], latest_date=data["commit"]["committer"]["date"],
                   latest_message=data["commit"]["message"].split("\n")[0])
        out["available"] = out["latest"] != out["current"]
        if cur.get("sha") and out["available"]:
            try:
                cmp = json.loads(_get(f"https://api.github.com/repos/{REPO}/compare/{cur['sha']}...{data['sha']}"))
                out["behind"] = cmp.get("ahead_by")
                out["changes"] = [c["commit"]["message"].split("\n")[0] for c in cmp.get("commits", [])][-15:]
            except Exception:
                pass
    except Exception as e:
        out["error"] = ("Couldn't reach GitHub to check for updates. "
                        "Check your internet connection (or that the repo is public).")
        out["detail"] = str(e)
    _cache.update(at=time.time(), result=out)
    return out


def apply(log=print) -> dict:
    """Download and install the newest version. Returns the new version info."""
    info = check(force=True)
    if info.get("error"):
        raise RuntimeError(info["error"])
    sha = info["latest"]
    log(f"Downloading {REPO} ({sha[:7]})...")
    blob = _get(f"https://codeload.github.com/{REPO}/tar.gz/{sha}", timeout=120)
    tmp = Path(tempfile.mkdtemp(prefix="gl_update_"))
    try:
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
            safe = [m for m in tf.getmembers()
                    if not (m.name.startswith("/") or ".." in Path(m.name).parts or m.issym() or m.islnk())]
            tf.extractall(tmp, members=safe)
        roots = [p for p in tmp.iterdir() if p.is_dir()]
        if len(roots) != 1 or not (roots[0] / "learner.py").exists():
            raise RuntimeError("The download doesn't look like Game Learner.")
        new = roots[0]
        old_reqs = (APP / "requirements.txt").read_text() if (APP / "requirements.txt").exists() else ""
        log("Installing the new version...")
        backup = APP / ".update_backup"
        shutil.rmtree(backup, ignore_errors=True)
        backup.mkdir()
        for name in CODE:
            src, dst = new / name, APP / name
            if dst.exists():
                shutil.move(str(dst), str(backup / name))
            if src.exists():
                if src.is_dir():
                    shutil.copytree(src, dst)
                else:
                    shutil.copy2(src, dst)
        # files the release zip adds that aren't in the repo (Windows: uv and the engine build)
        for kept in [backup / "windows" / "uv.exe", *(backup / "windows" / "engine").glob("*.whl")]:
            if kept.exists():
                (APP / kept.relative_to(backup)).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(kept, APP / kept.relative_to(backup))
        try:
            new_reqs = (APP / "requirements.txt").read_text()
            if new_reqs != old_reqs:
                log("Installing new requirements (this can take a few minutes)...")
                r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r",
                                    str(APP / "requirements.txt")], capture_output=True, text=True)
                if r.returncode != 0:
                    raise RuntimeError("Installing requirements failed: " + r.stderr[-800:])
            # sanity check: the new code must at least import
            r = subprocess.run([sys.executable, "-c", "import gamelearner.server"], cwd=str(APP),
                               capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError("The new version failed to start: " + r.stderr[-800:])
        except Exception:
            log("Something went wrong - putting the previous version back.")
            for name in CODE:
                dst = APP / name
                if (backup / name).exists():
                    if dst.is_dir():
                        shutil.rmtree(dst)
                    elif dst.exists():
                        dst.unlink()
                    shutil.move(str(backup / name), str(dst))
            raise
        shutil.rmtree(backup, ignore_errors=True)
        _refresh_windows_launcher(log)
        version = {"sha": sha, "date": info.get("latest_date"), "message": info.get("latest_message"),
                   "installed": time.time()}
        VERSION_FILE.write_text(json.dumps(version, indent=2))
        _cache.clear()
        log("Updated.")
        return version
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _refresh_windows_launcher(log):
    """Keep the Desktop shortcut's scripts current too (they live on the Windows side)."""
    try:
        if os.name == "nt":  # native install: the scripts sit one folder above the app
            dest = APP.parent
        else:
            from .server import windows_home
            home = windows_home()
            if not home:
                return
            dest = home / "AppData" / "Local" / "GameLearner"
        if dest.exists() and (dest / "launch.ps1").exists():
            for f in ("launch.ps1", "stop.ps1", "uninstall.ps1", "icon.ico"):
                if (APP / "windows" / f).exists():
                    shutil.copy2(APP / "windows" / f, dest / f)
    except Exception as e:  # never fail an update over this
        log(f"(Couldn't refresh the Windows shortcut scripts: {e})")


def restart_server(delay=1.0):
    """Replace this server process with a fresh one running the new code."""
    def go():
        time.sleep(delay)
        os.chdir(str(APP))
        args = sys.argv[1:] if len(sys.argv) > 1 and sys.argv[1] == "gui" else ["gui", "--no-browser"]
        if os.name == "nt":
            # no real exec on Windows: start the new server (it waits for the port), then leave
            log = open(APP / "server.log", "a")
            subprocess.Popen([sys.executable, str(APP / "learner.py"), *args], cwd=str(APP),
                             stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW)
            os._exit(0)
        # Flask marks its listening socket inheritable; close everything but stdio so the
        # new process can bind the port again.
        os.closerange(3, 65536)
        os.execv(sys.executable, [sys.executable, str(APP / "learner.py"), *args])
    import threading
    threading.Thread(target=go, daemon=True).start()
