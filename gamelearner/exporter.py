"""Export: clips, highlight reels, timelapses, charts, data, models, whole runs."""

from __future__ import annotations

import csv
import glob
import json
import os
import shutil
import time
import zipfile
from pathlib import Path

import cv2
import numpy as np

from . import media
from .recorder import DEFAULT_REC, render

FORMATS = ("mp4", "webm", "gif")


def _exports(run: Path) -> Path:
    d = Path(run) / "exports"
    d.mkdir(exist_ok=True)
    return d


def _stamp():
    return time.strftime("%Y%m%d-%H%M%S")


def list_clips(run: Path) -> list[dict]:
    out = []
    for js in sorted(glob.glob(str(Path(run) / "clips" / "*.json"))):
        name = Path(js).stem
        try:
            meta = json.loads(Path(js).read_text())["meta"]
        except (OSError, json.JSONDecodeError, KeyError):
            continue
        meta["name"] = name
        meta["preview"] = f"videos/{name}.mp4"
        meta["seconds"] = round(meta.get("frames", 0) / max(1, meta.get("fps", 30)), 1)
        out.append(meta)
    out.sort(key=lambda m: (m.get("steps", 0), m.get("kind", "")))
    return out


def load_clip(run: Path, name: str):
    base = Path(run) / "clips" / name
    data = json.loads(base.with_suffix(".json").read_text())
    frames = media.read_video(str(base.with_suffix(".mp4")))
    vis = None
    vpath = Path(str(base) + ".vision.npz")
    if vpath.exists():
        vis = np.load(vpath)["v"]
    infos = data["frames"]
    n = min(len(frames), len(infos))
    meta = data["meta"]
    wav = base.with_suffix(".wav")
    if wav.exists():
        meta["_audio"], meta["_rate"] = media.read_wav(str(wav))
    return frames[:n], infos[:n], (vis[:n] if vis is not None else None), meta


def _audio_slice(meta, start_s, end_s):
    a = meta.get("_audio")
    if a is None:
        return None
    r = meta["_rate"]
    return a[int(start_s * r): (int(end_s * r) if end_s is not None else None)]


def save_video(path: Path, frames: list[np.ndarray], fps: float, fmt: str,
               audio=None, rate=None, tempo=1.0) -> str:
    """Write frames as mp4 / webm / gif (+ optional game audio). Returns the path written."""
    path = Path(path).with_suffix("." + fmt)
    frames = [f[: f.shape[0] - f.shape[0] % 2, : f.shape[1] - f.shape[1] % 2] for f in frames]
    if not frames:
        raise ValueError("nothing to export (empty clip or range)")
    if fmt == "gif":
        from PIL import Image
        step = max(1, round(fps / 15))  # GIFs above ~15fps get huge
        imgs = [Image.fromarray(f).convert("P", palette=Image.ADAPTIVE, colors=128) for f in frames[::step]]
        imgs[0].save(path, save_all=True, append_images=imgs[1:],
                     duration=int(1000 * step / fps), loop=0, optimize=True)
        return str(path)
    import imageio.v2 as imageio
    codec = {"mp4": "libx264", "webm": "libvpx-vp9"}[fmt]
    kw = {"pixelformat": "yuv420p"} if fmt == "mp4" else {}
    with imageio.get_writer(str(path), fps=fps, codec=codec, quality=8, macro_block_size=1, **kw) as w:
        for f in frames:
            w.append_data(f)
    if audio is not None and rate:
        media.mux_audio(str(path), audio, rate, tempo)
    return str(path)


def _speed(frames, infos, vis, speed):
    if speed <= 1:
        return frames, infos, vis
    k = int(round(speed))
    return frames[::k], infos[::k], (vis[::k] if vis is not None else None)


def export_clip(run: Path, name: str, fmt="mp4", scale=3, speed=1.0, overlay=None,
                start=0.0, end=None, slowmo=False, audio=True) -> str:
    """Re-render one recorded clip with the chosen options."""
    frames, infos, vis, meta = load_clip(run, name)
    fps = meta.get("fps", 30)
    a = int(max(0, start) * fps)
    b = int(end * fps) if end else len(frames)
    frames, infos = frames[a:b], infos[a:b]
    vis = vis[a:b] if vis is not None else None
    sound = _audio_slice(meta, a / fps, b / fps) if audio else None
    frames, infos, vis = _speed(frames, infos, vis, speed)
    out_fps = fps / 2 if slowmo else fps
    tempo = 0.5 if slowmo else (int(round(speed)) if speed > 1 else 1.0)
    ov = overlay if overlay is not None else DEFAULT_REC["overlay"]
    rendered = [render(f, i, ov, int(scale), vis[j] if vis is not None else None)
                for j, (f, i) in enumerate(zip(frames, infos))]
    suffix = f"{'x' + str(speed).rstrip('0').rstrip('.') + '_' if speed > 1 else ''}"
    return save_video(_exports(run) / f"{name}_{suffix}{scale}x_{_stamp()}", rendered, out_fps, fmt,
                      sound, meta.get("_rate"), tempo)


def export_reel(run: Path, fmt="mp4", scale=2, seconds_per_clip=15, include_catches=False,
                overlay=None, title=True, audio=True) -> str:
    """Stitch milestone clips (and optionally best-moment catches) into one video."""
    clips = [c for c in list_clips(run)
             if c.get("kind") == "milestone" or (include_catches and c.get("kind") == "catch")]
    if not clips:
        raise ValueError("no recorded clips in this run yet")
    cfg = json.loads((Path(run) / "config.json").read_text())
    ov = overlay if overlay is not None else DEFAULT_REC["overlay"]
    FPS = 30
    rendered_clips = []
    rate = None
    for c in clips:
        frames, infos, vis, meta = load_clip(run, c["name"])
        fps = meta.get("fps", 30)
        n = int(seconds_per_clip * fps)
        frames, infos = frames[:n], infos[:n]
        sound = _audio_slice(meta, 0, len(frames) / fps) if audio else None
        if sound is not None:
            rate = rate or meta["_rate"]
            if meta["_rate"] != rate:
                sound = None
        # retime to 30fps so every section plays at real speed
        idx = np.round(np.arange(0, len(frames), fps / FPS)).astype(int)
        idx = idx[idx < len(frames)]
        r = [render(frames[j], infos[j], ov, int(scale), vis[j] if vis is not None and j < len(vis) else None)
             for j in idx]
        rendered_clips.append((c, r, sound))
    W = max(r[0].shape[1] for _, r, _ in rendered_clips if r)
    H = max(r[0].shape[0] for _, r, _ in rendered_clips if r)
    W, H = W + W % 2, H + H % 2
    out, track = [], []

    def silence(n_frames):
        if rate:
            track.append(np.zeros((int(n_frames / FPS * rate), 2), np.int16))

    if title:
        out += [media.title_card(W, H, [f"Learning {cfg['game']}",
                                        f"{len(clips)} snapshots of an AI teaching itself"])] * 60
    pending_title = 60 if title else 0
    for c, r, sound in rendered_clips:
        if title:
            sub = f"score this attempt: {c.get('score', 0):g}"
            head = c.get("title") or f"After {media.human_steps(c.get('steps', 0))} steps"
            out += [media.title_card(W, H, [head, sub])] * 36
            pending_title += 36
        out += [media._fit(f, W, H) for f in r]
        if rate:
            silence(pending_title)
            pending_title = 0
            want = int(len(r) / FPS * rate)
            s = sound if sound is not None else np.zeros((0, 2), np.int16)
            s = s[:want]
            if len(s) < want:
                s = np.concatenate([s, np.zeros((want - len(s), 2), np.int16)])
            track.append(s)
    audio_all = np.concatenate(track) if (rate and track) else None
    return save_video(_exports(run) / f"highlight_reel_{_stamp()}", out, FPS, fmt, audio_all, rate)


def export_timelapse(run: Path, fmt="mp4", scale=2, fps=30, label=True) -> str:
    """Every saved timelapse frame of training, in order: the whole learning process sped up."""
    files = sorted(glob.glob(str(Path(run) / "timelapse" / "*.jpg")))
    if not files:
        raise ValueError("no timelapse frames yet (turn on 'Training timelapse' when you start training)")
    cfg = json.loads((Path(run) / "config.json").read_text())
    n_envs = cfg.get("n_envs", 1)
    out = []
    for f in files:
        img = cv2.cvtColor(cv2.imread(f), cv2.COLOR_BGR2RGB)
        img = cv2.resize(img, (img.shape[1] * scale, img.shape[0] * scale), interpolation=cv2.INTER_NEAREST)
        if label:
            steps = int(Path(f).stem) * n_envs
            img = media.overlay(img, f"training step ~{media.human_steps(steps)}", "timelapse")
        out.append(img)
    return save_video(_exports(run) / f"timelapse_{_stamp()}", out, fps, fmt)


# ------------------------------------------------------------------ charts & data

CHARTS = {
    "score": ("game_score", "In-game score per attempt"),
    "screens": ("unique_screens", "New screens discovered per attempt"),
    "length": ("length", "Attempt length (decisions survived)"),
}
STAT_CHARTS = {
    "entropy": ("entropy_loss", "Exploration (policy entropy; lower = more decided)", -1),
    "value_loss": ("value_loss", "Value loss (how wrong its score predictions are)", 1),
    "explained_variance": ("explained_variance", "Prediction quality (explained variance, 1 = perfect)", 1),
    "speed": ("steps_per_sec", "Training speed (steps per second)", 1),
}


def read_stats(run: Path) -> list[dict]:
    p = Path(run) / "logs" / "train_stats.csv"
    if not p.exists():
        return []
    rows = []
    with open(p, newline="") as f:
        for r in csv.DictReader(f):
            try:
                rows.append({k: float(v) for k, v in r.items()})
            except (TypeError, ValueError):
                pass
    return rows


def export_chart(run: Path, which="score", fmt="png", dark=False) -> str:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    cfg = json.loads((Path(run) / "config.json").read_text())
    n_envs = cfg.get("n_envs", 1)
    if which in CHARTS:
        key, title = CHARTS[which]
        rows = media.read_episodes(str(run))
        x = np.array([r["steps"] * n_envs for r in rows])
        y = np.array([r[key] for r in rows])
        sign = 1
    elif which in STAT_CHARTS:
        key, title, sign = STAT_CHARTS[which]
        rows = read_stats(run)
        x = np.array([r["steps"] for r in rows])
        y = np.array([r[key] * sign for r in rows])
    else:
        raise ValueError(f"unknown chart {which}")
    if len(y) < 2:
        raise ValueError("not enough data yet for this chart")
    bg, ink, ink2, grid = ("#191919", "#efefef", "#9c9c9c", "#333333") if dark else \
                          ("#ffffff", "#191919", "#666666", "#e6e6e6")
    c_line, c_dot = ("#338ced", "#1757ac") if dark else ("#257de0", "#84b9f3")
    fig, ax = plt.subplots(figsize=(10, 4.2), facecolor=bg)
    ax.set_facecolor(bg)
    if which in CHARTS:
        ax.scatter(x, y, s=9, color=c_dot, alpha=0.6, linewidths=0, label="each attempt")
        win = max(5, len(y) // 25)
        ax.plot(x, media._rolling(y, win), color=c_line, lw=2, label=f"average of last {win}")
        ax.legend(frameon=False, fontsize=9, loc="lower right", bbox_to_anchor=(1, 1.0), ncol=2,
                  labelcolor=ink)
    else:
        ax.plot(x, y, color=c_line, lw=2)
    ax.set_title(f"{cfg['game']}: {title}", loc="left", fontsize=12, color=ink)
    ax.set_xlabel("training steps", color=ink2, fontsize=9)
    ax.grid(axis="y", color=grid, lw=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(grid)
    ax.tick_params(colors=ink2, labelsize=9)
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: media.human_steps(int(v))))
    fig.tight_layout()
    out = _exports(run) / f"chart_{which}_{_stamp()}.{fmt}"
    fig.savefig(out, dpi=150, facecolor=bg)
    plt.close(fig)
    return str(out)


def export_data(run: Path) -> str:
    """All attempts and training stats as spreadsheet-friendly CSV files, zipped."""
    rows = media.read_episodes(str(run))
    out = _exports(run) / f"data_{_stamp()}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        if rows:
            fields = ["steps", "env", "episode", "game_score", "explore_reward", "unique_screens", "length", "time"]
            lines = [",".join(fields)] + [",".join(f"{r.get(k, ''):g}" for k in fields) for r in rows]
            z.writestr("attempts.csv", "\n".join(lines) + "\n")
        sp = Path(run) / "logs" / "train_stats.csv"
        if sp.exists():
            z.write(sp, "training_stats.csv")
        jp = Path(run) / "journal.md"
        if jp.exists():
            z.write(jp, "journal.md")
        z.write(Path(run) / "config.json", "settings.json")
    return str(out)


def export_model(run: Path, which="best") -> str:
    from .train import pick_model
    src = pick_model(Path(run), which)
    dst = _exports(run) / f"{Path(run).name}_{src.stem}_model.zip"
    shutil.copy2(src, dst)
    return str(dst)


def export_run(run: Path, include_models=True, include_timelapse=False) -> str:
    """A backup of the whole run you can copy to another PC."""
    run = Path(run)
    out = _exports(run) / f"{run.name}_backup_{_stamp()}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in run.rglob("*"):
            rel = p.relative_to(run)
            top = rel.parts[0]
            if p.is_dir() or top == "exports" or p.name in ("live.jpg", "live.json", "STOP"):
                continue
            if top == "models" and not include_models:
                continue
            if top == "timelapse" and not include_timelapse:
                continue
            z.write(p, Path(run.name) / rel)
    return str(out)


def list_exports(run: Path) -> list[dict]:
    d = Path(run) / "exports"
    if not d.exists():
        return []
    return [{"name": p.name, "size": p.stat().st_size, "time": p.stat().st_mtime}
            for p in sorted(d.iterdir(), key=lambda p: -p.stat().st_mtime) if p.is_file()]
