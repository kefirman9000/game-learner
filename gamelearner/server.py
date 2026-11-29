"""The Game Learner app server. Serves the GUI and its API on http://127.0.0.1:8765."""

from __future__ import annotations

import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
from pathlib import Path

import numpy as np

from flask import Flask, Response, abort, jsonify, request, send_file, send_from_directory

from . import broadcast, campaign, demos, exporter, games, media, radar, recipes, updater
from .play import _resolve_button
from .sessions import PlaySession, SessionManager, WatchSession
from .train import RUNS_DIR, list_runs, make_config, new_run

WEB = Path(__file__).parent / "web"
SETTINGS_PATH = games.PROJECT_DIR / "settings.json"
LEARNER = games.PROJECT_DIR / "learner.py"
VERSION = "2.0"

app = Flask(__name__, static_folder=None)
sessions = SessionManager()
broadcaster = broadcast.Broadcaster()
jobs: dict[str, dict] = {}
_system_cache: dict = {}


# ------------------------------------------------------------------ helpers

def is_wsl() -> bool:
    return "microsoft" in platform.uname().release.lower()


def windows_home() -> Path | None:
    if not is_wsl():
        return None
    try:
        win = subprocess.run(["cmd.exe", "/c", "echo %USERPROFILE%"], capture_output=True,
                             text=True, timeout=5, cwd="/mnt/c").stdout.strip()
        unix = subprocess.run(["wslpath", "-u", win], capture_output=True, text=True, timeout=5).stdout.strip()
        return Path(unix) if unix else None
    except (OSError, subprocess.SubprocessError):
        return None


def to_local_path(p: str) -> Path:
    """Accept Windows paths like C:\\Users\\me\\roms when running inside WSL."""
    p = p.strip().strip('"')
    if is_wsl() and len(p) > 2 and p[1] == ":":
        try:
            out = subprocess.run(["wslpath", "-u", p], capture_output=True, text=True, timeout=5).stdout.strip()
            if out:
                return Path(out)
        except (OSError, subprocess.SubprocessError):
            pass
    return Path(p).expanduser()


def to_display_path(p: Path) -> str:
    if is_wsl():
        try:
            out = subprocess.run(["wslpath", "-w", str(p)], capture_output=True, text=True, timeout=5).stdout.strip()
            if out:
                return out
        except (OSError, subprocess.SubprocessError):
            pass
    return str(p)


def load_settings() -> dict:
    s = {"exports_dir": None, "copy_exports": True, "theme": "system", "default_envs": None,
         "stream": {"platform": "youtube", "url": broadcast.PLATFORMS["youtube"][1], "key": "",
                    "quality": "720p", "fps": 30, "panel": True, "chart": True, "thinking": True,
                    "badge": True, "title": "", "subtitle": ""}}
    if SETTINGS_PATH.exists():
        try:
            s.update(json.loads(SETTINGS_PATH.read_text()))
        except (OSError, json.JSONDecodeError):
            pass
    if not s["exports_dir"]:
        home = windows_home() or Path.home()
        s["exports_dir"] = str(home / "Videos" / "Game Learner")
    return s


def save_settings(s: dict):
    SETTINGS_PATH.write_text(json.dumps(s, indent=2))


def run_path(name: str) -> Path:
    p = (RUNS_DIR / name).resolve()
    if p.parent != RUNS_DIR.resolve() or not (p / "config.json").exists():
        abort(404, "run not found")
    return p


def read_json(p: Path, default=None):
    try:
        return json.loads(p.read_text())
    except (OSError, json.JSONDecodeError):
        return default


def pid_alive(pid) -> bool:
    if not pid:
        return False
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if os.name == "nt":
        # os.kill(pid, 0) on Windows sends Ctrl+C (CTRL_C_EVENT is 0), so ask the OS instead
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def run_summary(run: Path) -> dict:
    cfg = read_json(run / "config.json", {})
    st = read_json(run / "status.json", {}) or {}
    state = st.get("state", "new")
    if state in ("starting", "solving", "studying", "running", "recording", "stopping", "saving") and not pid_alive(st.get("pid")):
        state = "crashed" if state not in ("stopping", "saving") else "stopped"
    rows = media.read_episodes(str(run))
    recent = rows[-50:]
    avg = sum(r["game_score"] for r in recent) / len(recent) if recent else None
    return {
        "name": run.name, "game": cfg.get("game"), "human": bool(cfg.get("human")),
        "reward": cfg.get("reward"), "state": state, "status": st,
        "steps": max(st.get("steps") or 0, cfg.get("trained_steps", 0)),
        "target": st.get("target") or cfg.get("target_steps"),
        "best": cfg.get("best_score", st.get("best")), "avg50": avg, "episodes": len(rows),
        "n_envs": cfg.get("n_envs"), "created": (run / "config.json").stat().st_ctime,
        "modified": run.stat().st_mtime,
        "has_live": (run / "live.jpg").exists(), "has_reel": (run / "highlights.mp4").exists(),
        "clips": len(list((run / "clips").glob("*.json"))) if (run / "clips").exists() else 0,
        "config": cfg, "whole_game": campaign.summary(run, cfg),
    }


def system_info() -> dict:
    if _system_cache:
        return _system_cache
    info = {"version": VERSION, "wsl": is_wsl(), "cpus": os.cpu_count() or 4, "python": sys.version.split()[0]}
    problems = []
    for mod in ("stable_retro", "stable_baselines3", "torch"):
        try:
            __import__(mod)
        except ImportError:
            if mod == "stable_retro":
                try:
                    __import__("retro")
                    continue
                except ImportError:
                    pass
            problems.append(mod)
    info["missing"] = problems
    try:
        import torch
        info["gpu"] = torch.cuda.get_device_name(0) if torch.cuda.is_available() else None
    except Exception:
        info["gpu"] = None
    info["suggested_envs"] = max(2, min(16, (os.cpu_count() or 4) - 2))
    _system_cache.update(info)
    return info


def start_training_process(run: Path, extra_steps: int | None = None):
    log = open(run / "train.log", "a")
    cmd = [sys.executable, str(LEARNER), "train-run", str(run)]
    if extra_steps:
        cmd += ["--steps", str(extra_steps)]
    kw = {"start_new_session": True} if os.name != "nt" else {
        "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    p = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=str(games.PROJECT_DIR), **kw)
    (run / "status.json").write_text(json.dumps({"state": "starting", "pid": p.pid, "updated": time.time()}))
    return p.pid


def any_training() -> str | None:
    for run in list_runs():
        s = run_summary(run)
        if s["state"] in ("starting", "solving", "studying", "running", "recording", "stopping", "saving"):
            return run.name
    return None


def _part(jpeg: bytes) -> bytes:
    return (b"Content-Type: image/jpeg\r\nContent-Length: " + str(len(jpeg)).encode() +
            b"\r\n\r\n" + jpeg + b"\r\n--frame\r\n")


# ------------------------------------------------------------------ pages

@app.get("/")
def index():
    return send_from_directory(WEB, "index.html")


@app.get("/static/<path:p>")
def static_file(p):
    resp = send_from_directory(WEB, p)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.errorhandler(Exception)
def on_error(e):
    code = getattr(e, "code", 500)
    if code == 500:
        traceback.print_exc()
    msg = getattr(e, "description", None) or str(e)
    return jsonify(error=msg), code


@app.errorhandler(games.UserError)
def on_user_error(e):  # friendly messages from our helpers
    return jsonify(error=str(e)), 400


# ------------------------------------------------------------------ system & settings

@app.get("/api/system")
def api_system():
    info = dict(system_info())
    info["settings"] = load_settings()
    info["installed_version"] = updater.installed()
    info["training"] = any_training()
    return jsonify(info)


@app.post("/api/settings")
def api_settings():
    s = load_settings()
    s.update({k: v for k, v in (request.json or {}).items() if k in s})
    save_settings(s)
    return jsonify(s)


@app.post("/api/open")
def api_open():
    """Open a folder or file in Windows Explorer / Finder / the file manager."""
    body = request.json or {}
    target = body.get("path")
    if body.get("exports"):
        target = load_settings()["exports_dir"]
        to_local_path(target).mkdir(parents=True, exist_ok=True)
    elif body.get("run"):
        target = str(run_path(body["run"]) / body.get("sub", ""))
    p = to_local_path(target)
    if not p.exists():
        abort(404, "That folder doesn't exist yet.")
    if is_wsl():
        subprocess.Popen(["explorer.exe", to_display_path(p)], cwd="/mnt/c")
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(p)])
    elif os.name == "nt":
        os.startfile(str(p))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(p)])
    return jsonify(ok=True)


# ------------------------------------------------------------------ games

@app.get("/api/games")
def api_games():
    out = []
    runs = list_runs()
    for g in games.installed_games():
        thumb = None
        for r in reversed(runs):
            if r.name.startswith(g) and (r / "live.jpg").exists():
                thumb = f"/api/runs/{r.name}/file/live.jpg"
                break
        tp = games.PROJECT_DIR / "games" / "_thumbs" / f"{g}.jpg"
        if tp.exists():
            thumb = f"/api/thumb/{g}"
        out.append({
            "game": g, "system": games.system_of(g), "custom": games.is_custom(g),
            "learns_from": "score" if games.has_score_reward(g) else "exploring",
            "builtin_states": games.builtin_states(g), "user_states": games.user_states(g),
            "runs": [r.name for r in runs if r.name.startswith(g + "_")], "thumb": thumb,
            "title": pretty_title(g), "demo_seconds": demos.summary(g)["seconds"],
            "whole_game_levels": len(campaign.levels_for(g)) if recipes.campaign_for(g, games.CUSTOM_DIR / g if games.is_custom(g) else None) else 0,
            "has_recipe": bool(recipes.recipe_for(g, games.CUSTOM_DIR / g if games.is_custom(g) else None)),
            "races_ghost": bool(recipes.pace_unit(g, games.CUSTOM_DIR / g if games.is_custom(g) else None)),
            "has_radar": radar.supported(g),
            "solvable": _solvable(g),
        })
    return jsonify(out)


@app.delete("/api/games/<game>/demos")
def api_delete_demos(game):
    demos.delete(game)
    return jsonify(ok=True)


def pretty_title(game: str) -> str:
    import re
    base = re.sub(r"-v\d+$", "", game)
    base = re.sub(r"-Custom$", "", base)
    name = base.rsplit("-", 1)[0]
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name)


@app.get("/api/thumb/<game>")
def api_thumb(game):
    tp = games.PROJECT_DIR / "games" / "_thumbs" / f"{game}.jpg"
    if not tp.exists():
        abort(404)
    return send_file(tp)


@app.post("/api/games/upload")
def api_upload():
    files = request.files.getlist("files")
    if not files:
        abort(400, "No files received.")
    tmp = Path(tempfile.mkdtemp(prefix="gl_upload_"))
    try:
        for f in files:
            name = Path(f.filename or "rom.bin").name
            f.save(tmp / name)
        added = _capture_add(str(tmp), request.form.get("system") or None)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return jsonify(added)


@app.post("/api/games/import_path")
def api_import_path():
    body = request.json or {}
    p = to_local_path(body.get("path", ""))
    if not p.exists():
        abort(400, f"Can't find {body.get('path')}")
    return jsonify(_capture_add(str(p), body.get("system") or None))


def _capture_add(path, system):
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        added = games.add_roms(path, system)
    return {"added": added, "log": buf.getvalue().strip().splitlines()}


@app.delete("/api/games/<game>")
def api_remove_game(game):
    d = games.CUSTOM_DIR / game
    if not d.is_dir():
        abort(400, "Only custom games can be removed here.")
    shutil.rmtree(d)
    return jsonify(ok=True)


@app.delete("/api/games/<game>/states/<name>")
def api_remove_state(game, name):
    p = games.state_path(game, name)
    if p.exists():
        p.unlink()
    return jsonify(ok=True)


# ------------------------------------------------------------------ runs

@app.get("/api/runs")
def api_runs():
    return jsonify([run_summary(r) for r in reversed(list_runs())])


@app.get("/api/runs/<name>")
def api_run(name):
    run = run_path(name)
    s = run_summary(run)
    s["journal"] = (run / "journal.md").read_text().splitlines() if (run / "journal.md").exists() else []
    if s["state"] in ("crashed", "error") and (run / "train.log").exists():
        s["log_tail"] = (run / "train.log").read_text(errors="replace")[-4000:]
    return jsonify(s)


@app.get("/api/runs/<name>/episodes")
def api_episodes(name):
    run = run_path(name)
    cfg = read_json(run / "config.json", {})
    n_envs = cfg.get("n_envs", 1) or 1
    rows = media.read_episodes(str(run))
    stride = max(1, len(rows) // 4000)
    rows = rows[::stride]
    return jsonify({
        "steps": [int(r["steps"] * n_envs) for r in rows],
        "score": [r["game_score"] for r in rows],
        "screens": [r["unique_screens"] for r in rows],
        "length": [r["length"] for r in rows],
        "total": len(rows) * stride,
    })


@app.get("/api/runs/<name>/stats")
def api_stats(name):
    rows = exporter.read_stats(run_path(name))
    keys = ["steps", "steps_per_sec", "entropy_loss", "value_loss", "explained_variance",
            "approx_kl", "clip_fraction", "policy_gradient_loss"]
    return jsonify({k: [r.get(k) for r in rows] for k in keys})


@app.get("/api/runs/<name>/clips")
def api_clips(name):
    return jsonify(exporter.list_clips(run_path(name)))


@app.get("/api/runs/<name>/models")
def api_models(name):
    d = run_path(name) / "models"
    names = sorted(p.stem for p in d.glob("*.zip") if ".saving" not in p.name) if d.exists() else []
    return jsonify(names)


@app.get("/api/runs/<name>/file/<path:p>")
def api_file(name, p):
    run = run_path(name)
    f = (run / p).resolve()
    if run.resolve() not in f.parents or not f.is_file():
        abort(404)
    resp = send_file(f, conditional=True, as_attachment=request.args.get("download") == "1")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/api/runs/<name>/live.mjpg")
def api_live(name):
    run = run_path(name)
    live = run / "live.jpg"

    def gen():
        # Each part ends with the next boundary so browsers show it immediately,
        # and the current frame is re-sent every second even if unchanged.
        yield b"--frame\r\n"
        last, sent_at, idle = 0.0, 0.0, 0
        while idle < 600:
            try:
                m = live.stat().st_mtime
                if m != last or time.time() - sent_at > 1:
                    idle = 0 if m != last else idle + 10
                    last, sent_at = m, time.time()
                    yield _part(live.read_bytes())
            except OSError:
                idle += 1
            time.sleep(0.1)
    return Response(gen(), mimetype="multipart/x-mixed-replace; boundary=frame")


@app.get("/api/runs/<name>/live.json")
def api_live_json(name):
    return jsonify(read_json(run_path(name) / "live.json", {}))


def _solvable(g):
    from . import solver
    return solver.supported(g)


@app.post("/api/train")
def api_train():
    body = request.json or {}
    busy = any_training()
    if busy:
        abort(409, f"Already training ({busy}). Stop it first - training uses every CPU core.")
    rec = body.get("rec") or {}
    whole_game = body.get("state") == "__campaign__"
    if whole_game:
        from .campaign import levels_for
        levels = levels_for(games.resolve_game(body["game"]))
        if len(levels) < 2:
            abort(400, "This game doesn't have enough level starting points for whole-game mode.")
        body["state"] = levels[0]
    cfg = make_config(body["game"], body.get("state"), body.get("reward", "auto"),
                      int(body.get("n_envs", 8)), int(body.get("max_steps", 4500)),
                      int(body.get("steps", 5_000_000)), rec)
    if whole_game:
        cfg["campaign"] = levels
    cfg["learn_from_demos"] = bool(body.get("learn_from_demos")) and demos.summary(cfg["game"])["seconds"] > 0
    cfg["practice_hard_parts"] = bool(body.get("practice_hard_parts", True))
    cfg["race_ghost"] = bool(body.get("race_ghost", True))
    cfg["radar"] = bool(body.get("radar")) and radar.supported(cfg["game"])
    cfg["vision"] = body.get("vision") if body.get("vision") in ("gray84", "color112") else "gray84"
    cfg["brain"] = body.get("brain") or ("large" if whole_game else "standard")
    from . import solver
    cfg["solver"] = bool(body.get("solver")) and solver.supported(cfg["game"])
    cfg["solver_minutes"] = min(120.0, max(1.0, float(body.get("solver_minutes") or 10)))
    if whole_game:
        cfg["campaign_forward"] = bool(body.get("campaign_forward", True))
    run = new_run(cfg["game"], cfg, body.get("name") or None)
    start_training_process(run)
    return jsonify(run_summary(run))


@app.post("/api/runs/<name>/stop")
def api_stop(name):
    run = run_path(name)
    (run / "STOP").write_text("stop")
    return jsonify(ok=True)


@app.post("/api/runs/<name>/kill")
def api_kill(name):
    run = run_path(name)
    st = read_json(run / "status.json", {}) or {}
    pid = st.get("pid")
    if pid_alive(pid):
        try:
            if os.name == "nt":  # the training process and its game-copy processes
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(int(pid))], capture_output=True, timeout=20)
            else:
                os.killpg(int(pid), signal.SIGTERM)
        except (OSError, subprocess.SubprocessError):
            pass
    (run / "status.json").write_text(json.dumps({**st, "state": "stopped", "updated": time.time()}))
    return jsonify(ok=True)


@app.post("/api/runs/<name>/resume")
def api_resume(name):
    run = run_path(name)
    busy = any_training()
    if busy:
        abort(409, f"Already training ({busy}).")
    steps = int((request.json or {}).get("steps", 2_000_000))
    start_training_process(run, steps)
    return jsonify(ok=True)


@app.delete("/api/runs/<name>")
def api_delete_run(name):
    run = run_path(name)
    if run_summary(run)["state"] in ("starting", "solving", "studying", "running", "recording"):
        abort(409, "Stop training before deleting.")
    shutil.rmtree(run)
    return jsonify(ok=True)


def _dir_size(p: Path) -> int:
    total = 0
    for f in p.rglob("*"):
        try:
            if f.is_file():
                total += f.stat().st_size
        except OSError:
            pass
    return total


@app.get("/api/manage")
def api_manage():
    """Every run with what's taking space, for the Saved AIs page."""
    out = []
    for run in reversed(list_runs()):
        s = run_summary(run)
        models = []
        for m in sorted((run / "models").glob("*.zip")) if (run / "models").exists() else []:
            if ".saving" in m.name:
                continue
            models.append({"name": m.stem, "size": m.stat().st_size, "modified": m.stat().st_mtime})
        out.append({"name": run.name, "label": s["config"].get("label"), "game": s["game"], "human": s["human"],
                    "created": s["created"], "steps": s["steps"], "best": s["best"], "state": s["state"],
                    "size": _dir_size(run), "models": models, "clips": s["clips"],
                    "whole_game": bool(s["config"].get("campaign"))})
    return jsonify(out)


@app.post("/api/runs/delete")
def api_delete_runs():
    names = (request.json or {}).get("names") or []
    deleted, skipped = [], []
    for name in names:
        run = run_path(name)
        if run_summary(run)["state"] in ("starting", "solving", "studying", "running", "recording", "stopping", "saving"):
            skipped.append(name)  # still training
            continue
        if rotation.running and name in rotation.runs:
            rotation.stop()
        cur = sessions.current
        if cur is not None and getattr(cur, "run_dir", None) == run:
            sessions.stop()
        shutil.rmtree(run, ignore_errors=True)
        deleted.append(name)
    return jsonify(deleted=deleted, skipped=skipped)


@app.post("/api/runs/<name>/models/delete")
def api_delete_models(name):
    run = run_path(name)
    training = run_summary(run)["state"] in ("starting", "solving", "studying", "running", "recording", "stopping", "saving")
    deleted = []
    for m in (request.json or {}).get("models") or []:
        if training and m == "latest":
            continue  # the running training keeps writing this one
        p = run / "models" / f"{Path(m).name}.zip"
        if p.exists():
            p.unlink()
            deleted.append(m)
    return jsonify(deleted=deleted)


@app.post("/api/runs/<name>/rename")
def api_rename(name):
    run = run_path(name)
    cfg = read_json(run / "config.json", {})
    cfg["label"] = (request.json or {}).get("label", "")[:80]
    (run / "config.json").write_text(json.dumps(cfg, indent=2))
    return jsonify(ok=True)


@app.delete("/api/runs/<name>/clips/<clip>")
def api_delete_clip(name, clip):
    run = run_path(name)
    for p in list((run / "clips").glob(clip + ".*")) + list((run / "videos").glob(clip + ".*")):
        p.unlink()
    return jsonify(ok=True)


# ------------------------------------------------------------------ exports

def _job(kind, fn, *a, **kw):
    jid = uuid.uuid4().hex[:10]
    jobs[jid] = {"id": jid, "kind": kind, "state": "working", "started": time.time()}

    def work():
        try:
            out = fn(*a, **kw)
            info = {"state": "done", "file": Path(out).name, "path": out}
            s = load_settings()
            if s.get("copy_exports"):
                dest = to_local_path(s["exports_dir"])
                dest.mkdir(parents=True, exist_ok=True)
                shutil.copy2(out, dest / Path(out).name)
                info["copied_to"] = to_display_path(dest / Path(out).name)
            jobs[jid].update(info)
        except Exception as e:
            traceback.print_exc()
            jobs[jid].update(state="error", error=str(e))
    threading.Thread(target=work, daemon=True).start()
    return jobs[jid]


@app.post("/api/runs/<name>/export")
def api_export(name):
    run = run_path(name)
    b = request.json or {}
    t = b.get("type")
    fmt = b.get("format", "mp4")
    if t == "clip":
        job = _job(t, exporter.export_clip, run, b["clip"], fmt, int(b.get("scale", 3)),
                   float(b.get("speed", 1)), b.get("overlay"), float(b.get("start", 0)),
                   (float(b["end"]) if b.get("end") not in (None, "") else None), bool(b.get("slowmo")),
                   bool(b.get("audio", True)))
    elif t == "reel":
        job = _job(t, exporter.export_reel, run, fmt, int(b.get("scale", 2)),
                   int(b.get("seconds", 15)), bool(b.get("catches")), b.get("overlay"), bool(b.get("titles", True)),
                   bool(b.get("audio", True)))
    elif t == "timelapse":
        job = _job(t, exporter.export_timelapse, run, fmt, int(b.get("scale", 2)), int(b.get("fps", 30)),
                   bool(b.get("label", True)))
    elif t == "chart":
        job = _job(t, exporter.export_chart, run, b.get("chart", "score"), b.get("format", "png"),
                   bool(b.get("dark")))
    elif t == "data":
        job = _job(t, exporter.export_data, run)
    elif t == "report":
        job = _job(t, exporter.export_report, run)
    elif t == "model":
        job = _job(t, exporter.export_model, run, b.get("model", "best"))
    elif t == "run":
        job = _job(t, exporter.export_run, run, bool(b.get("models", True)), bool(b.get("timelapse")))
    else:
        abort(400, "unknown export type")
    job["run"] = name
    return jsonify(job)


@app.get("/api/jobs/<jid>")
def api_job(jid):
    j = jobs.get(jid)
    if not j:
        abort(404)
    out = {k: v for k, v in j.items() if k != "path"}
    if j.get("state") == "done" and j.get("file") and j.get("run"):
        out["url"] = f"/api/runs/{j['run']}/file/exports/{j['file']}"
    return jsonify(out)


@app.get("/api/runs/<name>/exports")
def api_exports(name):
    return jsonify(exporter.list_exports(run_path(name)))


# ------------------------------------------------------------------ sessions

@app.post("/api/session/watch")
def api_watch():
    b = request.json or {}
    run = run_path(b["run"])
    rotation.stop()  # you took over the Watch screen
    det = b.get("deterministic")
    s = sessions.replace(WatchSession(run, b.get("model", "best"), det if det == "mostly" else bool(det),
                                      float(b.get("speed", 1))))
    return jsonify(s.status())


@app.post("/api/session/play")
def api_play():
    b = request.json or {}
    game = games.resolve_game(b["game"])
    rotation.stop()
    s = sessions.replace(PlaySession(game, b.get("state") or None))
    return jsonify(s.status())


@app.post("/api/session/stop")
def api_session_stop():
    s = sessions.current
    saved = s.stop_recording() if s else ""
    run = s.last_saved_run if s else None
    sessions.stop()
    return jsonify(ok=True, saved=saved, run=run)


@app.get("/api/session")
def api_session():
    st = sessions.status()
    s = sessions.current
    if isinstance(s, PlaySession):
        st["buttons"] = [b for b in s.buttons if b]
        st["game"] = s.game
    if isinstance(s, WatchSession):
        st["run"] = s.run_dir.name
        st["game"] = s.cfg.get("game")
    return jsonify(st)


@app.post("/api/session/input")
def api_input():
    s = sessions.current
    if isinstance(s, PlaySession):
        held = [_resolve_button(b, s.buttons) for b in (request.json or {}).get("held", [])]
        s.set_input([b for b in held if b])
    return jsonify(ok=True)


@app.post("/api/session/control")
def api_control():
    s = sessions.current
    if not s:
        abort(400, "Nothing is running.")
    b = request.json or {}
    out = {}
    if "record" in b:
        if b["record"]:
            s.start_recording()
        else:
            out["saved"] = s.stop_recording()
            out["run"] = s.last_saved_run
    if "paused" in b:
        s.paused = bool(b["paused"])
    if "speed" in b:
        s.speed = float(b["speed"])
    if b.get("reset") and isinstance(s, PlaySession):
        s.reset_flag = True
    if "demo" in b and isinstance(s, PlaySession):
        s.set_demo(b["demo"])
    if b.get("save_state") and isinstance(s, PlaySession):
        s.request_save(str(b["save_state"]).strip() or "start")
    if b.get("thumbnail") and s.jpeg:
        game = getattr(s, "game", None) or s.cfg.get("game")
        tp = games.PROJECT_DIR / "games" / "_thumbs" / f"{game}.jpg"
        tp.parent.mkdir(parents=True, exist_ok=True)
        tp.write_bytes(s.jpeg)
    out.update(s.status())
    return jsonify(out)


@app.get("/api/session/stream.mjpg")
def api_stream():
    def gen():
        yield b"--frame\r\n"
        last = -1
        idle = 0
        while idle < 300:
            s = sessions.current
            if s and s.jpeg and s.frame_id != last:
                with s.lock:
                    data, last = s.jpeg, s.frame_id
                yield _part(data)
                idle = 0
            else:
                idle += 1 if not (s and s.running) else 0
            time.sleep(1 / 40)
    return Response(gen(), mimetype="multipart/x-mixed-replace; boundary=frame")


# ------------------------------------------------------------------ updates

@app.get("/api/update")
def api_update_check():
    return jsonify(updater.check(force=request.args.get("force") == "1"))


@app.post("/api/update")
def api_update_apply():
    if any(j.get("kind") == "update" and j.get("state") == "working" for j in jobs.values()):
        abort(409, "An update is already running.")
    jid = uuid.uuid4().hex[:10]
    job = jobs[jid] = {"id": jid, "kind": "update", "state": "working", "log": [], "started": time.time()}

    def work():
        try:
            job["version"] = updater.apply(log=job["log"].append)
            job["state"] = "done"
            job["log"].append("Restarting the app...")
            sessions.stop()
            broadcaster.stop()
            updater.restart_server(1.5)
        except Exception as e:
            traceback.print_exc()
            job.update(state="error", error=str(e))
    threading.Thread(target=work, daemon=True).start()
    return jsonify(job)


# ------------------------------------------------------------------ game audio in the app

@app.get("/api/session/audio")
def api_session_audio():
    """Raw 48 kHz 16-bit stereo PCM of the current Watch/Play session, for the app's speakers."""
    def gen():
        cur, q = None, None
        idle = 0
        try:
            while idle < 600:
                s = sessions.current
                if s is not cur:
                    if cur is not None and q is not None:
                        cur.audio.unsubscribe(q)
                    cur, q = s, (s.audio.subscribe(0.5) if s else None)
                out = []
                while q:
                    out.append(q.popleft())
                if out:
                    idle = 0
                    yield np.concatenate(out).tobytes()
                else:
                    idle += 1 if not (s and s.running) else 0
                time.sleep(0.02)
        finally:
            if cur is not None and q is not None:
                cur.audio.unsubscribe(q)
    return Response(gen(), mimetype="application/octet-stream",
                    headers={"X-Sample-Rate": "48000", "Cache-Control": "no-store"})


# ------------------------------------------------------------------ live streaming

@app.get("/api/stream")
def api_stream_status():
    st = broadcaster.status()
    cfg = load_settings()["stream"]
    st["settings"] = {**cfg, "key": ("•" * 8 + cfg["key"][-4:]) if cfg.get("key") else "",
                      "has_key": bool(cfg.get("key"))}
    st["platforms"] = {k: {"name": v[0], "url": v[1]} for k, v in broadcast.PLATFORMS.items()}
    st["active_training"] = any_training()
    st["session"] = sessions.status().get("kind")
    st["rotation"] = rotation.status()
    st["rotatable"] = []
    for r in list_runs():
        if (r / "models").is_dir() and any((r / "models").glob("*.zip")):
            cfg = read_json(r / "config.json", {}) or {}
            st["rotatable"].append({"name": r.name, "game": cfg.get("game"),
                                    "label": cfg.get("label") or pretty_title(cfg.get("game") or "")})
    return jsonify(st)


@app.post("/api/stream/start")
def api_stream_start():
    b = request.json or {}
    s = load_settings()
    cfg = dict(s["stream"])
    for k in ("platform", "url", "quality", "fps", "panel", "chart", "thinking", "badge", "title", "subtitle"):
        if k in b:
            cfg[k] = b[k]
    if b.get("key"):  # only replace the saved key when a new one is typed
        cfg["key"] = b["key"].strip()
    s["stream"] = cfg
    save_settings(s)
    mode = b.get("mode", "server")  # "server" = push to YouTube/Twitch/...; "obs" = local only
    source = b.get("source", "training")
    run_dir = None
    if source == "training":
        name = b.get("run") or any_training()
        if not name:
            abort(400, "Nothing is training right now. Start training, or stream the Watch / Play screen instead.")
        run_dir = run_path(name)
    if mode == "server":
        if not cfg.get("url"):
            abort(400, "Enter the server address (RTMP URL) for your streaming site.")
        if not cfg.get("key") and cfg.get("platform") != "custom":
            abort(400, "Paste your stream key first. You'll find it in your site's live-streaming dashboard.")
    broadcaster.start({**cfg, "source": source}, sessions, run_dir, to_server=(mode == "server"))
    return jsonify(broadcaster.status())


class Rotation:
    """Takes turns: each chosen AI plays its game on the Watch screen for a few minutes.

    The stream (source "Watch / Play screen") just follows whatever is on that screen, so it
    stays connected through every switch.
    """

    def __init__(self):
        self.runs: list[str] = []
        self.minutes = 10.0
        self.index = -1
        self.next_at = 0.0
        self.running = False
        self.error: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self, runs: list[str], minutes: float):
        self.stop()
        self.runs = [r for r in runs if (RUNS_DIR / r / "models").is_dir()
                     and any((RUNS_DIR / r / "models").glob("*.zip"))]
        if not self.runs:
            abort(400, "Pick at least one trained AI (a run that has saved a brain).")
        self.minutes = max(1.0, float(minutes))
        self.index, self.error, self.running = -1, None, True
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def skip(self):
        self.next_at = 0

    def stop(self):
        self.running = False
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
        self._thread = None

    def _loop(self):
        while not self._stop.is_set():
            if time.time() >= self.next_at:
                self.index = (self.index + 1) % len(self.runs)
                name = self.runs[self.index]
                try:
                    sessions.replace(WatchSession(run_path(name), "smartest"))
                    self.error = None
                except Exception as e:  # skip a broken run instead of stopping the show
                    self.error = f"Couldn't start {name}: {e}"
                self.next_at = time.time() + self.minutes * 60
            self._stop.wait(0.5)

    def status(self):
        if not self.running:
            return {"running": False}
        now = self.runs[self.index] if self.index >= 0 else None
        nxt = self.runs[(self.index + 1) % len(self.runs)] if self.runs else None
        return {"running": True, "runs": self.runs, "minutes": self.minutes, "now": now, "next": nxt,
                "next_in": max(0, int(self.next_at - time.time())), "error": self.error}


rotation = Rotation()


@app.post("/api/stream/rotation")
def api_stream_rotation():
    b = request.json or {}
    if b.get("stop"):
        rotation.stop()
    elif b.get("skip"):
        rotation.skip()
    else:
        rotation.start(b.get("runs") or [], b.get("minutes", 10))
    return jsonify(rotation.status())


@app.post("/api/stream/look")
def api_stream_look():
    """Overlay changes (title, panels...) apply to a running stream right away."""
    b = request.json or {}
    s = load_settings()
    for k in ("panel", "chart", "thinking", "badge", "title", "subtitle"):
        if k in b:
            s["stream"][k] = b[k]
            broadcaster.cfg[k] = b[k]
    save_settings(s)
    return jsonify(ok=True)


@app.post("/api/stream/source")
def api_stream_source():
    """Switch what's on stream without restarting it (viewers stay connected)."""
    source = (request.json or {}).get("source", "training")
    run_dir = None
    if source == "training":
        name = any_training()
        if not name:
            abort(400, "Nothing is training right now.")
        run_dir = run_path(name)
    if not broadcaster.running:
        abort(400, "The stream isn't running.")
    broadcaster.switch(source, run_dir)
    return jsonify(broadcaster.status())


@app.post("/api/stream/stop")
def api_stream_stop():
    broadcaster.stop()
    return jsonify(broadcaster.status())


@app.post("/api/stream/forget_key")
def api_forget_key():
    s = load_settings()
    s["stream"]["key"] = ""
    save_settings(s)
    return jsonify(ok=True)


@app.get("/api/stream/preview.mjpg")
def api_stream_preview():
    def gen():
        yield b"--frame\r\n"
        last, idle = -1, 0
        while idle < 300:
            if broadcaster.preview and broadcaster.preview_id != last:
                last = broadcaster.preview_id
                yield _part(broadcaster.preview)
                idle = 0
            else:
                idle += 0 if broadcaster.running else 1
            time.sleep(1 / 30)
    return Response(gen(), mimetype="multipart/x-mixed-replace; boundary=frame")


@app.get("/broadcast")
def obs_page():
    """Add this URL in OBS as a Browser Source (1280x720)."""
    return """<!doctype html><html><body style="margin:0;background:#000;overflow:hidden">
<img src="/api/stream/preview.mjpg" style="width:100vw;height:100vh;object-fit:contain;display:block">
</body></html>"""


# ------------------------------------------------------------------ entry

def serve(port=8765, open_browser=True):
    RUNS_DIR.mkdir(exist_ok=True)
    games.CUSTOM_DIR.mkdir(exist_ok=True)
    threading.Thread(target=system_info, daemon=True).start()
    url = f"http://127.0.0.1:{port}"
    print(f"Game Learner is running at {url}  (Ctrl+C to quit)", flush=True)
    if open_browser and not is_wsl():
        import webbrowser
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    import logging
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    import socket
    for _ in range(40):  # after an update-restart the old socket can take a moment to let go
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("127.0.0.1", port))
                break
            except OSError:
                time.sleep(0.25)
    app.run(host="127.0.0.1", port=port, threaded=True, debug=False, use_reloader=False)
