"""Everything that records the AI's progress: videos, charts, highlight reel, journal."""

from __future__ import annotations

import csv
import glob
import os
import re
import time

import cv2
import numpy as np


def replace_file(src, dst, tries: int = 40):
    """os.replace that copes with Windows, where it fails while another process has dst open."""
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if os.name != "nt" or i == tries - 1:
                raise
            time.sleep(0.025)

BAR_H = 34
BLUE = "#257de0"
BLUE_LIGHT = "#84b9f3"
INK = "#191919"
INK_2 = "#666666"


# ------------------------------------------------------------------ frames

def upscale(frame: np.ndarray, target_h: int = 480) -> np.ndarray:
    k = max(1, round(target_h / frame.shape[0]))
    return cv2.resize(frame, (frame.shape[1] * k, frame.shape[0] * k),
                      interpolation=cv2.INTER_NEAREST)


def overlay(frame: np.ndarray, left: str, right: str = "") -> np.ndarray:
    """Add a dark info bar above a frame (RGB in, RGB out)."""
    h, w = frame.shape[:2]
    out = np.zeros((h + BAR_H, w, 3), np.uint8)
    out[:BAR_H] = (25, 25, 25)
    out[BAR_H:] = frame
    font = cv2.FONT_HERSHEY_SIMPLEX
    cv2.putText(out, left, (10, 23), font, 0.6, (239, 239, 239), 1, cv2.LINE_AA)
    if right:
        (tw, _), _ = cv2.getTextSize(right, font, 0.6, 1)
        cv2.putText(out, right, (w - tw - 10, 23), font, 0.6, (156, 156, 156), 1, cv2.LINE_AA)
    return out


def title_card(w: int, h: int, lines: list[str]) -> np.ndarray:
    img = np.full((h, w, 3), 25, np.uint8)
    font = cv2.FONT_HERSHEY_SIMPLEX
    sizes = [1.1] + [0.75] * (len(lines) - 1)
    total = sum(int(40 * s) for s in sizes)
    y = (h - total) // 2 + 30
    for line, s in zip(lines, sizes):
        (tw, th), _ = cv2.getTextSize(line, font, s, 2 if s > 1 else 1)
        color = (239, 239, 239) if s > 1 else (180, 180, 180)
        cv2.putText(img, line, ((w - tw) // 2, y), font, s, color, 2 if s > 1 else 1, cv2.LINE_AA)
        y += int(48 * s)
    return img


def _even(frame):
    h, w = frame.shape[:2]
    return frame[: h - h % 2, : w - w % 2]


# ------------------------------------------------------------------ video

def write_video(path: str, frames: list[np.ndarray], fps: int = 30, quality: int = 7) -> str:
    """Save RGB frames as an .mp4 (H.264 if available), falling back to .gif."""
    if not frames:
        return ""
    frames = [_even(f) for f in frames]
    try:
        import imageio.v2 as imageio
        with imageio.get_writer(path, fps=fps, codec="libx264", quality=quality,
                                pixelformat="yuv420p", macro_block_size=1) as w:
            for f in frames:
                w.append_data(f)
        return path
    except Exception:
        pass
    try:  # OpenCV fallback (always installed with this project)
        h, w = frames[0].shape[:2]
        vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
        if vw.isOpened():
            for f in frames:
                vw.write(cv2.cvtColor(f, cv2.COLOR_RGB2BGR))
            vw.release()
            return path
    except Exception:
        pass
    gif = os.path.splitext(path)[0] + ".gif"
    from PIL import Image
    imgs = [Image.fromarray(f) for f in frames[::2]]
    imgs[0].save(gif, save_all=True, append_images=imgs[1:], duration=int(2000 / fps), loop=0)
    return gif


def tempo_filter(tempo: float) -> str:
    """ffmpeg atempo only accepts 0.5-2.0 per stage, so chain stages."""
    parts = []
    while tempo > 2.0:
        parts.append("atempo=2.0")
        tempo /= 2.0
    while tempo < 0.5:
        parts.append("atempo=0.5")
        tempo /= 0.5
    parts.append(f"atempo={tempo:.4f}")
    return ",".join(parts)


def mux_audio(video_path: str, audio: np.ndarray | None, rate: float, tempo: float = 1.0) -> str:
    """Add a game-audio track (int16 stereo samples) to a finished video file."""
    if audio is None or len(audio) == 0 or video_path.endswith(".gif"):
        return video_path
    import subprocess
    import tempfile
    from .broadcast import ffmpeg_exe
    ext = os.path.splitext(video_path)[1]
    codec = ["-c:a", "libopus", "-b:a", "128k"] if ext == ".webm" else ["-c:a", "aac", "-b:a", "160k"]
    tmp_out = video_path + ".mux" + ext
    with tempfile.NamedTemporaryFile(suffix=".raw", delete=False) as f:
        f.write(np.ascontiguousarray(audio, dtype=np.int16).tobytes())
        raw = f.name
    try:
        cmd = [ffmpeg_exe(), "-y", "-loglevel", "error", "-i", video_path,
               "-f", "s16le", "-ar", str(int(round(rate))), "-ac", "2", "-i", raw,
               "-map", "0:v", "-map", "1:a", "-c:v", "copy", *codec]
        if abs(tempo - 1.0) > 1e-3:
            cmd += ["-filter:a", tempo_filter(tempo)]
        cmd += ["-shortest", tmp_out]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode == 0:
            replace_file(tmp_out, video_path)
    finally:
        os.unlink(raw)
        if os.path.exists(tmp_out):
            os.unlink(tmp_out)
    return video_path


def write_wav(path: str, audio: np.ndarray, rate: float):
    import wave
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(int(round(rate)))
        w.writeframes(np.ascontiguousarray(audio, dtype=np.int16).tobytes())


def read_wav(path: str) -> tuple[np.ndarray, int]:
    import wave
    with wave.open(path, "rb") as w:
        rate = w.getframerate()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).reshape(-1, 2)
    return data, rate


def read_video(path: str) -> list[np.ndarray]:
    cap = cv2.VideoCapture(path)
    frames = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        frames.append(cv2.cvtColor(f, cv2.COLOR_BGR2RGB))
    cap.release()
    return frames


def _fit(frame, w, h):
    fh, fw = frame.shape[:2]
    k = min(w / fw, h / fh)
    nw, nh = int(fw * k), int(fh * k)
    out = np.full((h, w, 3), 25, np.uint8)
    out[(h - nh) // 2:(h - nh) // 2 + nh, (w - nw) // 2:(w - nw) // 2 + nw] = cv2.resize(
        frame, (nw, nh), interpolation=cv2.INTER_NEAREST)
    return out


def human_steps(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1e6:.2f}".rstrip("0").rstrip(".") + "M"
    if n >= 1_000:
        return f"{n / 1e3:.0f}K"
    return str(n)


def build_reel(run_dir: str, seconds_per_clip: int = 15) -> str:
    """Stitch milestone clips into highlights.mp4 in the run folder."""
    import shutil
    from .exporter import export_reel
    try:
        out = export_reel(run_dir, "mp4", 2, seconds_per_clip)
    except (ValueError, OSError):
        return ""
    dst = os.path.join(run_dir, "highlights.mp4")
    shutil.move(out, dst)
    return dst


# ------------------------------------------------------------------ logs & charts

def read_episodes(run_dir: str) -> list[dict]:
    rows = []
    for path in glob.glob(os.path.join(run_dir, "logs", "episodes_env*.csv")):
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                try:
                    rows.append({k: float(v) for k, v in r.items()})
                except (TypeError, ValueError):
                    continue
    # Each game copy counts its own steps; sorting by them interleaves the
    # copies correctly (they all advance at the same rate).
    rows.sort(key=lambda r: (r["steps"], r["env"]))
    return rows


def _rolling(x, n):
    if len(x) == 0:
        return x
    n = max(1, min(n, len(x)))
    c = np.cumsum(np.insert(x, 0, 0.0))
    out = np.empty(len(x))
    for i in range(len(x)):
        lo = max(0, i - n + 1)
        out[i] = (c[i + 1] - c[lo]) / (i + 1 - lo)
    return out


def plot_progress(run_dir: str, explore: bool, n_envs: int) -> str:
    """One chart per measure (never two y-axes): score, and screens discovered."""
    rows = read_episodes(run_dir)
    if len(rows) < 2:
        return ""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    steps = np.array([r["steps"] * n_envs for r in rows])
    panels = []
    if not explore or any(r["game_score"] for r in rows):
        panels.append(("game_score", "In-game score per episode"))
    if explore:
        panels.append(("unique_screens", "New screens discovered per episode"))
    fig, axes = plt.subplots(len(panels), 1, figsize=(9, 3.4 * len(panels)), squeeze=False)
    window = max(5, len(rows) // 25)
    for ax, (key, title) in zip(axes[:, 0], panels):
        y = np.array([r[key] for r in rows])
        ax.scatter(steps, y, s=9, color=BLUE_LIGHT, alpha=0.6, linewidths=0, label="each episode")
        ax.plot(steps, _rolling(y, window), color=BLUE, lw=2, label=f"average of last {window}")
        ax.set_title(title, loc="left", fontsize=12, color=INK)
        ax.set_xlabel("training steps (all game copies combined)", color=INK_2, fontsize=9)
        ax.grid(axis="y", color="#e6e6e6", lw=0.8)
        ax.set_axisbelow(True)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color("#cccccc")
        ax.tick_params(colors=INK_2, labelsize=9)
        ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: human_steps(int(v))))
        ax.legend(frameon=False, fontsize=9, loc="lower right", bbox_to_anchor=(1, 1.0),
                  ncol=2, borderaxespad=0.2)
    fig.tight_layout()
    path = os.path.join(run_dir, "progress.png")
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return path


def journal(run_dir: str, line: str):
    with open(os.path.join(run_dir, "journal.md"), "a") as f:
        f.write(f"- {time.strftime('%Y-%m-%d %H:%M')} - {line}\n")
