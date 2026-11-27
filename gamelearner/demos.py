"""Learning from your own play ("demonstrations").

While you play on the Play page with "Record for the AI" on, every decision point (each 4th
frame, the same rhythm the AI plays at) is saved as the 84x84 grayscale picture the AI would
see plus the buttons you were holding. Before practising on its own, a new run can first study
these recordings: for each moment it learns to press what you pressed ("behaviour cloning").
It then starts practice as a rough copy of you instead of from random button mashing.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import cv2
import numpy as np

from . import games

DEMOS_DIR = games.PROJECT_DIR / "demos"
FRAME_SKIP = 4          # matches the AI's decision rhythm (config "frame_skip")
FLUSH_EVERY = 60 * 15   # decisions; save a part every ~1 minute of play so nothing is lost


def game_dir(game: str) -> Path:
    return DEMOS_DIR / game


def gray84(frame: np.ndarray) -> np.ndarray:
    """Exactly what the AI sees (wrappers.Gray84)."""
    gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
    return cv2.resize(gray, (84, 84), interpolation=cv2.INTER_AREA)


class DemoRecorder:
    """Collects (screen, buttons) pairs from a Play session and saves them in parts."""

    def __init__(self, game: str, state: str | None, buttons: list):
        self.game, self.state = game, state
        self.buttons = [b or "" for b in buttons]
        self.frames: list[np.ndarray] = []
        self.masks: list[np.ndarray] = []
        self.starts: list[int] = [0]   # indexes where a new attempt (reset) begins
        self.n_frames = 0
        self.saved_decisions = 0
        self.stamp = time.strftime("%Y%m%d-%H%M%S")
        self.part = 0

    @property
    def seconds(self) -> float:
        return (self.saved_decisions + len(self.frames)) * FRAME_SKIP / 60

    def add(self, frame: np.ndarray, mask: np.ndarray):
        """Call once per emulator frame with the frame shown and the buttons held for it."""
        self.n_frames += 1
        if self.n_frames % FRAME_SKIP:
            return
        self.frames.append(gray84(frame))
        self.masks.append(np.asarray(mask, np.int8).copy())
        if len(self.frames) >= FLUSH_EVERY:
            self.flush()

    def new_attempt(self):
        """The game was reset (or the attempt ended): don't stack frames across it."""
        self.n_frames = 0
        if self.frames and self.starts[-1] != len(self.frames):
            self.starts.append(len(self.frames))

    def flush(self):
        if len(self.frames) < 8:
            return
        d = game_dir(self.game)
        d.mkdir(parents=True, exist_ok=True)
        name = f"you_{self.stamp}_{self.part:03d}"
        np.savez_compressed(d / (name + ".npz"), frames=np.stack(self.frames), masks=np.stack(self.masks),
                            starts=np.array(sorted(set(s for s in self.starts if s < len(self.frames))), np.int32))
        (d / (name + ".json")).write_text(json.dumps({
            "game": self.game, "state": self.state, "buttons": self.buttons,
            "decisions": len(self.frames), "seconds": round(len(self.frames) * FRAME_SKIP / 60, 1),
            "frame_skip": FRAME_SKIP, "created": time.time()}))
        self.saved_decisions += len(self.frames)
        self.part += 1
        self.frames, self.masks, self.starts = [], [], [0]


def summary(game: str) -> dict:
    d = game_dir(game)
    parts = sorted(d.glob("*.json")) if d.exists() else []
    seconds = 0.0
    for p in parts:
        try:
            seconds += json.loads(p.read_text()).get("seconds", 0)
        except (OSError, json.JSONDecodeError):
            pass
    return {"parts": len(parts), "seconds": round(seconds, 1)}


def delete(game: str):
    import shutil
    shutil.rmtree(game_dir(game), ignore_errors=True)


# ------------------------------------------------------------------ turning recordings into lessons

def _combo_index(held: set[str], combos: list[list[str]]) -> int:
    """The AI's choice closest to what you were holding (it picks from ~25 button combos)."""
    def norm(b):
        return b[5:] if b.startswith("DPAD_") else b
    held = {norm(b) for b in held}
    best, best_score = 0, None
    for i, combo in enumerate(combos):
        c = {norm(b) for b in combo}
        score = (len(c & held) * 2 - len(c - held) * 3, -len(c))
        if best_score is None or score > best_score:
            best, best_score = i, score
    return best


def load_dataset(game: str, combos: list[list[str]]):
    """All recordings for a game as (obs, actions): obs is (N, 4, 84, 84) uint8 like the AI's input."""
    d = game_dir(game)
    obs_parts, act_parts = [], []
    for meta_path in sorted(d.glob("*.json")) if d.exists() else []:
        try:
            meta = json.loads(meta_path.read_text())
            data = np.load(meta_path.with_suffix(".npz"))
        except (OSError, json.JSONDecodeError, ValueError):
            continue
        frames, masks = data["frames"], data["masks"]
        buttons = meta["buttons"]
        starts = set(int(s) for s in data["starts"]) | {0}
        n = len(frames)
        # 4-frame stacks, oldest first; zeros before an attempt's first frame (like VecFrameStack)
        stacked = np.zeros((n, 4, 84, 84), np.uint8)
        first = 0
        for i in range(n):
            if i in starts:
                first = i
            for k in range(4):
                j = i - 3 + k
                if j >= first:
                    stacked[i, k] = frames[j]
        actions = np.array([_combo_index({buttons[b] for b in np.flatnonzero(m) if buttons[b]}, combos)
                            for m in masks], np.int64)
        obs_parts.append(stacked)
        act_parts.append(actions)
    if not obs_parts:
        return None, None
    return np.concatenate(obs_parts), np.concatenate(act_parts)


def pretrain(model, game: str, combos: list[list[str]], log=print, max_updates: int = 4000) -> dict | None:
    """Teach a fresh PPO model to copy your recordings before it practises on its own."""
    import torch

    obs, acts = load_dataset(game, combos)
    if obs is None or len(obs) < 200:
        log("Not enough recordings to learn from yet (need about 15 seconds of play or more).")
        return None
    rng = np.random.default_rng(0)
    order = rng.permutation(len(obs))
    n_val = max(50, len(obs) // 20)
    val, train = order[:n_val], order[n_val:]
    policy = model.policy
    policy.set_training_mode(True)
    opt = torch.optim.Adam(policy.parameters(), lr=3e-4)
    batch = 256
    epochs = int(np.clip(max_updates * batch / max(1, len(train)), 1, 30))
    dev = policy.device
    minutes = len(obs) * FRAME_SKIP / 3600
    log(f"Studying your recordings: {minutes:.1f} min of play, {len(obs):,} decisions, {epochs} passes...")

    def accuracy(idx):
        policy.set_training_mode(False)
        hits = 0
        with torch.no_grad():
            for s in range(0, len(idx), 512):
                b = idx[s:s + 512]
                o = torch.as_tensor(obs[b], device=dev)
                pred = policy.get_distribution(o).distribution.probs.argmax(1).cpu().numpy()
                hits += int((pred == acts[b]).sum())
        policy.set_training_mode(True)
        return hits / max(1, len(idx))

    before = accuracy(val)
    for ep in range(epochs):
        rng.shuffle(train)
        for s in range(0, len(train), batch):
            b = train[s:s + batch]
            o = torch.as_tensor(obs[b], device=dev)
            a = torch.as_tensor(acts[b], device=dev)
            _, log_prob, entropy = policy.evaluate_actions(o, a)
            loss = -log_prob.mean() - 0.01 * entropy.mean()
            opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(policy.parameters(), 0.5)
            opt.step()
    after = accuracy(val)
    policy.set_training_mode(False)
    log(f"Done studying: it now picks what you picked {after:.0%} of the time (was {before:.0%}).")
    return {"minutes": round(minutes, 1), "decisions": int(len(obs)), "accuracy": round(after, 3),
            "accuracy_before": round(before, 3), "epochs": epochs}
