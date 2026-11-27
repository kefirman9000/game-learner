"""Recording: raw clips + per-frame data, live view, training timelapse, best-moment catches.

Every clip is stored twice:
  clips/<name>.mp4   raw game footage at native resolution (the master copy)
  clips/<name>.json  what happened on each frame: score, buttons, AI confidence...
  videos/<name>.mp4  a ready-to-watch preview with the default overlay

Because the master copy has no overlay baked in, the Export screen can
re-render any clip at any size / speed / format with any overlay you like.
"""

from __future__ import annotations

import json
import os
import time

import cv2
import gymnasium as gym
import numpy as np

from . import media

DEFAULT_REC = {
    "milestones": True,        # record an attempt every `every` steps
    "every": 250_000,
    "clip_seconds": 60,        # longest milestone clip
    "best_catches": True,      # save game copy #1's new personal bests as they happen
    "timelapse": True,         # one frame from game copy #1 every `timelapse_every` decisions
    "timelapse_every": 100,
    "live_view": True,         # stream game copy #1 to the dashboard
    "overlay": {"score": True, "buttons": True, "steps": True, "brain": True, "vision": False},
    "preview_scale": 2,
}


def rec_options(cfg: dict) -> dict:
    rec = dict(DEFAULT_REC)
    rec.update(cfg.get("rec") or {})
    ov = dict(DEFAULT_REC["overlay"])
    ov.update((cfg.get("rec") or {}).get("overlay") or {})
    rec["overlay"] = ov
    return rec


# ---------------------------------------------------------------- rendering

def render(frame: np.ndarray, info: dict, overlay: dict, scale: int = 2,
           vision: np.ndarray | None = None) -> np.ndarray:
    """Draw the chosen overlay pieces onto one raw frame."""
    img = cv2.resize(frame, (frame.shape[1] * scale, frame.shape[0] * scale),
                     interpolation=cv2.INTER_NEAREST) if scale != 1 else frame.copy()
    show_bar = overlay.get("score") or overlay.get("steps") or overlay.get("buttons")
    if overlay.get("vision") and vision is not None:
        v = cv2.resize(vision, (84 * scale // 2 * 2, 84 * scale // 2 * 2), interpolation=cv2.INTER_NEAREST)
        if v.ndim == 2:
            v = cv2.cvtColor(v, cv2.COLOR_GRAY2RGB)
        h, w = v.shape[:2]
        y0, x0 = img.shape[0] - h - 8, img.shape[1] - w - 8
        if y0 > 0 and x0 > 0:
            img[y0 - 2:y0 + h + 2, x0 - 2:x0 + w + 2] = (25, 25, 25)
            img[y0:y0 + h, x0:x0 + w] = v
    if overlay.get("brain") and info.get("probs"):
        img = _brain_panel(img, info["probs"])
    if show_bar:
        left = []
        if overlay.get("steps") and info.get("label"):
            left.append(info["label"])
        if overlay.get("score"):
            left.append(f"score {info.get('score', 0):g}")
            if info.get("screens") is not None:
                left.append(f"new screens {info['screens']}")
        right = f"pressing {info.get('action', '')}" if overlay.get("buttons") else ""
        img = media.overlay(img, "   ".join(left), right)
    return img


def _brain_panel(img, probs):
    """Side panel: the AI's top choices and how sure it is about each."""
    h = img.shape[0]
    pw = 190
    out = np.zeros((h, img.shape[1] + pw, 3), np.uint8)
    out[:, :img.shape[1]] = img
    out[:, img.shape[1]:] = (32, 32, 32)
    x = img.shape[1] + 12
    font = cv2.FONT_HERSHEY_SIMPLEX
    cv2.putText(out, "AI is thinking:", (x, 26), font, 0.5, (200, 200, 200), 1, cv2.LINE_AA)
    y = 52
    for name, p in probs[:5]:
        cv2.putText(out, name[:18], (x, y), font, 0.42, (230, 230, 230), 1, cv2.LINE_AA)
        bw = int((pw - 30) * p)
        cv2.rectangle(out, (x, y + 6), (x + pw - 30, y + 14), (60, 60, 60), -1)
        cv2.rectangle(out, (x, y + 6), (x + max(bw, 1), y + 14), (37, 125, 224), -1)  # #257de0
        cv2.putText(out, f"{p * 100:.0f}%", (x + pw - 62, y), font, 0.42, (170, 170, 170), 1, cv2.LINE_AA)
        y += 34
    return out


# ---------------------------------------------------------------- clip files

class ClipWriter:
    """Collects raw frames + per-frame info + game audio; saves master, sidecar and preview."""

    def __init__(self, run_dir: str, name: str, meta: dict, rec: dict, fps: float = 30):
        self.run_dir, self.name, self.meta, self.rec, self.fps = run_dir, name, meta, rec, fps
        self.frames: list[np.ndarray] = []
        self.infos: list[dict] = []
        self.visions: list[np.ndarray] = []
        self.audio: list[np.ndarray] = []
        self.audio_rate: float | None = None

    def add(self, frame, info, vision=None):
        self.frames.append(frame)
        self.infos.append(info)
        if vision is not None:
            self.visions.append(vision)

    def add_audio(self, chunk, rate):
        if chunk is not None and len(chunk):
            self.audio.append(chunk)
            self.audio_rate = rate

    def __len__(self):
        return len(self.frames)

    def save(self) -> str:
        if not self.frames:
            return ""
        clips = os.path.join(self.run_dir, "clips")
        videos = os.path.join(self.run_dir, "videos")
        os.makedirs(clips, exist_ok=True)
        os.makedirs(videos, exist_ok=True)
        audio = np.concatenate(self.audio) if self.audio else None
        if audio is not None and self.audio_rate:
            # trim audio to the video's length so they stay in sync
            audio = audio[: int(len(self.frames) / self.fps * self.audio_rate)]
            media.write_wav(os.path.join(clips, self.name + ".wav"), audio, self.audio_rate)
        media.write_video(os.path.join(clips, self.name + ".mp4"), self.frames, self.fps, quality=9)
        if self.visions:
            np.savez_compressed(os.path.join(clips, self.name + ".vision.npz"),
                                v=np.stack(self.visions))
        meta = dict(self.meta, frames=len(self.frames), fps=self.fps, created=time.time(),
                    audio=audio is not None)
        with open(os.path.join(clips, self.name + ".json"), "w") as f:
            json.dump({"meta": meta, "frames": self.infos}, f)
        scale = self.rec.get("preview_scale", 2)
        vis = self.visions if self.visions else [None] * len(self.frames)
        preview = [render(fr, inf, self.rec["overlay"], scale, v)
                   for fr, inf, v in zip(self.frames, self.infos, vis)]
        out = media.write_video(os.path.join(videos, self.name + ".mp4"), preview, self.fps)
        if audio is not None:
            media.mux_audio(out, audio, self.audio_rate)
        return out


# ---------------------------------------------------------------- training-side tap

class TrainingCamera(gym.Wrapper):
    """Wraps game copy #1 during training: live view, timelapse, best-moment catches."""

    def __init__(self, env, run_dir: str, rec: dict, combos, step_offset: int = 0, n_envs: int = 1):
        super().__init__(env)
        self.n_envs = max(1, n_envs)
        self.run_dir, self.rec, self.combos = run_dir, rec, combos
        self.decisions = step_offset
        self.last_live = 0.0
        self.best = -float("inf")
        self.buf: list[bytes] = []
        self.buf_info: list[dict] = []
        self.score = 0.0
        self.screens = 0
        self.buf_audio: list[np.ndarray] = []
        self.stream_flag = os.path.join(run_dir, "STREAMING")
        self.streaming = False
        self.last_flag_check = 0.0
        self.tl_dir = os.path.join(run_dir, "timelapse")
        if rec.get("timelapse"):
            os.makedirs(self.tl_dir, exist_ok=True)

    def _tap(self):
        if not hasattr(self, "_tap_ref"):
            from .wrappers import FrameTap, find
            self._tap_ref = find(self.env, FrameTap)
            self._tap_ref.audio_on = bool(self.rec.get("best_catches"))
        return self._tap_ref

    def _frame(self):
        return self._tap().latest

    def reset(self, **kw):
        out = self.env.reset(**kw)
        self.buf, self.buf_info, self.buf_audio, self.score, self.screens = [], [], [], 0.0, 0
        self._tap().take_audio()
        return out

    def step(self, action):
        obs, rew, term, trunc, info = self.env.step(action)
        self.decisions += 1
        self.score += info.get("raw_reward", 0.0)
        self.screens += info.get("new_screen", 0)
        frame = self._frame()
        if frame is None:
            return obs, rew, term, trunc, info
        act = self.combos.describe(action)
        now = time.time()
        if now - self.last_flag_check > 2:
            self.last_flag_check = now
            self.streaming = os.path.exists(self.stream_flag)
        live_gap = 1 / 30 if self.streaming else 0.12  # smoother feed while someone is streaming
        if (self.rec.get("live_view") or self.streaming) and now - self.last_live > live_gap:
            self.last_live = now
            _atomic_jpeg(os.path.join(self.run_dir, "live.jpg"), frame)
            _atomic_json(os.path.join(self.run_dir, "live.json"),
                         {"score": self.score, "action": act, "screens": self.screens, "t": now})
        if self.rec.get("timelapse") and self.decisions % max(1, self.rec["timelapse_every"]) == 0:
            cv2.imwrite(os.path.join(self.tl_dir, f"{self.decisions:010d}.jpg"),
                        cv2.cvtColor(frame, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 85])
        chunk = self._tap().take_audio()
        if self.rec.get("best_catches") and len(self.buf) < 3600:
            if chunk is not None:
                self.buf_audio.append(chunk)
            ok, jpg = cv2.imencode(".jpg", cv2.cvtColor(frame, cv2.COLOR_RGB2BGR),
                                   [cv2.IMWRITE_JPEG_QUALITY, 88])
            if ok:
                self.buf.append(jpg.tobytes())
                self.buf_info.append({"score": round(self.score, 2), "action": act,
                                      "screens": self.screens,
                                      "label": f"training, ~{media.human_steps(self.decisions * self.n_envs)} steps"})
        if (term or trunc) and self.rec.get("best_catches"):
            if self.score > self.best and len(self.buf) > 30 and self.decisions > 2000:
                self.best = self.score
                total = self.decisions * self.n_envs
                name = f"best_{total:010d}_score_{self.score:g}"
                w = ClipWriter(self.run_dir, name,
                               {"kind": "catch", "steps": total, "score": self.score,
                                "title": f"New personal best during training ({self.score:g})"},
                               self.rec, fps=15)
                for jpg, inf in zip(self.buf, self.buf_info):
                    fr = cv2.cvtColor(cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR),
                                      cv2.COLOR_BGR2RGB)
                    w.add(fr, inf)
                if self.buf_audio and self._tap().audio_rate:
                    w.fps = len(self.buf) / (sum(len(a) for a in self.buf_audio) / self._tap().audio_rate)
                    w.add_audio(np.concatenate(self.buf_audio), self._tap().audio_rate)
                w.save()
            elif self.score > self.best:
                self.best = self.score
        return obs, rew, term, trunc, info


def _atomic_jpeg(path, frame):
    tmp = path + ".tmp.jpg"
    cv2.imwrite(tmp, cv2.cvtColor(frame, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 85])
    media.replace_file(tmp, path)


def _atomic_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    media.replace_file(tmp, path)
