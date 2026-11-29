"""Learning from your own play ("demonstrations").

While you play on the Play page with "Record for the AI" on, every decision point (each 4th
frame, the same rhythm the AI plays at) is saved as a small colour picture (112x112, the
"sharp" eyes; older recordings were 84x84 black-and-white) plus the buttons you were holding. Before practising on its own, a new run can first study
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
    """84x84 black-and-white, as the standard eyes see it."""
    gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
    return cv2.resize(gray, (84, 84), interpolation=cv2.INTER_AREA)


RECORD_FORMAT = "color112"


def to_vision(frames: np.ndarray, stored: str, vision: str) -> np.ndarray | None:
    """Recorded frames -> (N, H, W, C) as a run with `vision` eyes sees them; None if impossible."""
    if stored == vision:
        return frames if frames.ndim == 4 else frames[..., None]
    if stored == "color112" and vision == "gray84":
        return np.stack([cv2.resize(cv2.cvtColor(f, cv2.COLOR_RGB2GRAY), (84, 84), interpolation=cv2.INTER_AREA)
                         for f in frames])[..., None]
    return None  # black-and-white recordings can't become colour


class DemoRecorder:
    """Collects (screen, buttons) pairs from a Play session and saves them in parts."""

    def __init__(self, game: str, state: str | None, buttons: list):
        self.game, self.state = game, state
        self.buttons = [b or "" for b in buttons]
        self.frames: list[np.ndarray] = []
        self.masks: list[np.ndarray] = []
        self.marks: list[np.ndarray] = []   # enemy radar boxes per decision (games with radar support)
        self.starts: list[int] = [0]   # indexes where a new attempt (reset) begins
        self.n_frames = 0
        self.saved_decisions = 0
        self.stamp = time.strftime("%Y%m%d-%H%M%S")
        self.part = 0

    @property
    def seconds(self) -> float:
        return (self.saved_decisions + len(self.frames)) * FRAME_SKIP / 60

    def add(self, frame: np.ndarray, mask: np.ndarray, marks=None):
        """Call once per emulator frame with the frame shown and the buttons held for it."""
        self.n_frames += 1
        if self.n_frames % FRAME_SKIP:
            return
        self.frames.append(cv2.resize(frame, (112, 112), interpolation=cv2.INTER_AREA))
        self.masks.append(np.asarray(mask, np.int8).copy())
        if marks is not None:
            from .radar import pack
            self.marks.append(pack(marks))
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
        extra = {"marks": np.stack(self.marks)} if len(self.marks) == len(self.frames) else {}
        np.savez_compressed(d / (name + ".npz"), frames=np.stack(self.frames), masks=np.stack(self.masks),
                            starts=np.array(sorted(set(s for s in self.starts if s < len(self.frames))), np.int32),
                            **extra)
        (d / (name + ".json")).write_text(json.dumps({
            "game": self.game, "state": self.state, "buttons": self.buttons,
            "decisions": len(self.frames), "seconds": round(len(self.frames) * FRAME_SKIP / 60, 1),
            "frame_skip": FRAME_SKIP, "format": RECORD_FORMAT, "created": time.time()}))
        self.saved_decisions += len(self.frames)
        self.part += 1
        self.frames, self.masks, self.marks, self.starts = [], [], [], [0]


def summary(game: str) -> dict:
    d = game_dir(game)
    parts = sorted(d.glob("you_*.json")) if d.exists() else []   # your play (not the solver's routes)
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


MAX_DECISIONS = 30_000   # newest ~33 minutes of play per game are used for studying


class Dataset:
    """All recordings for a game, ready to study; 4-frame stacks are built per batch to save memory."""

    def __init__(self, game: str, combos: list[list[str]], vision: str = "gray84", log=print, radar: bool = False,
                 parts: str = "*"):
        d = game_dir(game)
        no_marks = 0
        frames, actions, sources = [], [], []
        skipped = 0
        offset = 0
        for meta_path in sorted(d.glob(parts + ".json")) if d.exists() else []:
            try:
                meta = json.loads(meta_path.read_text())
                data = np.load(meta_path.with_suffix(".npz"))
            except (OSError, json.JSONDecodeError, ValueError):
                continue
            raw = data["frames"]
            if radar and meta.get("format") == "color112":
                if "marks" in data.files:  # paint the same markers the AI will see while training
                    from .radar import draw, unpack
                    raw = np.stack([draw(fr, unpack(m), gray=vision != "color112") for fr, m in zip(raw, data["marks"])])
                else:
                    no_marks += 1
            f = to_vision(raw, meta.get("format", "gray84"), vision)
            if f is None:
                skipped += 1
                continue
            buttons = meta["buttons"]
            starts = set(int(s) for s in data["starts"]) | {0}
            n = len(f)
            # for each decision, the indexes of its 4 stacked frames (oldest first); -1 = blank,
            # like VecFrameStack shows right after a reset
            src = np.full((n, 4), -1, np.int64)
            first = 0
            for i in range(n):
                if i in starts:
                    first = i
                for k in range(4):
                    j = i - 3 + k
                    if j >= first:
                        src[i, k] = offset + j
            frames.append(f)
            sources.append(src)
            actions.append(np.array([_combo_index({buttons[b] for b in np.flatnonzero(m) if buttons[b]}, combos)
                                     for m in data["masks"]], np.int64))
            offset += n
        if skipped:
            log(f"({skipped} older black-and-white recording parts can't be used with colour eyes; skipped.)")
        if no_marks:
            log(f"({no_marks} older recording parts have no enemy-radar data; used without markers.)")
        if not frames:
            self.n = 0
            return
        self.frames = np.concatenate(frames)
        self.src = np.concatenate(sources)
        self.actions = np.concatenate(actions)
        if len(self.actions) > MAX_DECISIONS:  # newest play first
            keep = slice(len(self.actions) - MAX_DECISIONS, None)
            self.src, self.actions = self.src[keep], self.actions[keep]
        self.n = len(self.actions)

    def obs(self, idx: np.ndarray) -> np.ndarray:
        """(B, 4*C, H, W) uint8, the layout the AI's network gets (VecFrameStack + VecTransposeImage)."""
        h, w, c = self.frames.shape[1:]
        out = np.zeros((len(idx), 4, h, w, c), np.uint8)
        src = self.src[idx]
        valid = src >= 0
        out[valid] = self.frames[src[valid]]
        return out.transpose(0, 1, 4, 2, 3).reshape(len(idx), 4 * c, h, w)


def load_dataset(game: str, combos: list[list[str]], vision: str = "gray84"):
    """(obs, actions) for every recorded decision (small datasets / tests)."""
    ds = Dataset(game, combos, vision)
    if not ds.n:
        return None, None
    return ds.obs(np.arange(ds.n)), ds.actions


def pretrain(model, game: str, combos: list[list[str]], log=print, max_updates: int = 3000,
             vision: str = "gray84", radar: bool = False, parts: str = "*") -> dict | None:
    """Teach a fresh PPO model to copy your recordings before it practises on its own.

    Gentle on purpose: a too-aggressive study can collapse the network into always pressing your
    most common buttons (and then it can't learn at all). It stops when held-back moves stop
    improving, keeps the best version, and if the result is no better than "always press the most
    common thing" (or it only ever predicts one thing), it's thrown away and training starts fresh.
    """
    import copy

    import torch

    ds = Dataset(game, combos, vision, log, radar, parts)
    if ds.n < 200:
        log("Not enough recordings to learn from yet (need about 15 seconds of play or more).")
        return None
    acts = ds.actions
    rng = np.random.default_rng(0)
    order = rng.permutation(ds.n)
    n_val = max(100, ds.n // 10)
    val, train = order[:n_val], order[n_val:]
    baseline = np.bincount(acts[val]).max() / len(val)   # "always press your most common choice"
    policy = model.policy
    original = copy.deepcopy(policy.state_dict())
    batch = 128
    # enough learning steps even for short recordings; early stopping guards against overfitting
    epochs = int(np.clip(max_updates * batch / max(1, len(train)), 3, 60))
    dev = policy.device
    minutes = ds.n * FRAME_SKIP / 3600
    log(f"Studying recordings: {minutes:.1f} min of play, {ds.n:,} decisions, up to {epochs} passes...")

    def evaluate(idx):
        policy.set_training_mode(False)
        preds, nll = [], 0.0
        with torch.no_grad():
            for s in range(0, len(idx), 256):
                b = idx[s:s + 256]
                o = torch.as_tensor(ds.obs(b), device=dev)
                probs = policy.get_distribution(o).distribution.probs
                preds.append(probs.argmax(1).cpu().numpy())
                a = torch.as_tensor(acts[b], device=dev)
                nll += float(-torch.log(probs.gather(1, a[:, None]).clamp_min(1e-8)).sum())
        policy.set_training_mode(True)
        p = np.concatenate(preds)
        return float((p == acts[idx]).mean()), float(np.bincount(p).max() / len(p)), nll / len(idx)

    before, _, _ = evaluate(val)
    # Rare choices count a bit more, so "always press the most common thing" isn't a comfortable
    # place to get stuck (the network sometimes sat there for the whole study).
    counts = np.bincount(acts[train], minlength=int(acts.max()) + 1).astype(np.float64)
    weight = torch.as_tensor(np.where(counts > 0, np.sqrt(counts.max() / np.maximum(counts, 1)), 0),
                             dtype=torch.float32, device=dev)

    def attempt(lr, seed):
        opt = torch.optim.Adam(policy.parameters(), lr=lr)
        order_rng = np.random.default_rng(seed)
        best, best_state, best_one, stale, best_loss = -1.0, None, 1.0, 0, float("inf")
        for ep in range(epochs):
            policy.set_training_mode(True)
            order_rng.shuffle(train)
            for s in range(0, len(train), batch):
                b = train[s:s + batch]
                o = torch.as_tensor(ds.obs(b), device=dev)
                a = torch.as_tensor(acts[b], device=dev)
                _, log_prob, entropy = policy.evaluate_actions(o, a)
                w = weight[a]
                loss = -(w * log_prob).sum() / w.sum() - 0.01 * entropy.mean()
                opt.zero_grad()
                loss.backward()
                torch.nn.utils.clip_grad_norm_(policy.parameters(), 0.5)
                opt.step()
            acc, one_choice, val_loss = evaluate(val)
            improving = False
            if acc > best + 0.005:
                best, best_state, best_one, improving = acc, copy.deepcopy(policy.state_dict()), one_choice, True
            # how sure it is of the right answer keeps improving even while its top guess hasn't
            # flipped yet, so that counts as progress too
            if val_loss < best_loss * 0.995:
                best_loss, improving = val_loss, True
            if improving:
                stale = 0
            else:
                stale += 1
                if stale >= 6 and ep >= 10:
                    break
        return best, best_state, best_one

    def good(b, one):
        return b > baseline + 0.05 and one < 0.9

    best, best_state, best_one = attempt(1e-4, 0)
    if best_state is None or not good(best, best_one):
        # stuck: one more go from a fresh random start with bigger steps; keep whichever did better
        for m in policy.modules():
            if m is not policy and hasattr(m, "reset_parameters"):
                m.reset_parameters()
        log(f"First pass got stuck ({max(best, 0):.0%}); trying once more from a fresh start with bigger steps...")
        b2, s2, o2 = attempt(3e-4, 1)
        if s2 is not None and (best_state is None or (good(b2, o2), b2) > (good(best, best_one), best)):
            best, best_state, best_one = b2, s2, o2
    policy.set_training_mode(False)
    useful = best_state is not None and good(best, best_one)
    if not useful:
        policy.load_state_dict(original)
        log(f"Studying didn't produce anything better than always pressing your most common buttons "
            f"({best:.0%} vs {baseline:.0%}), so it starts from scratch instead. More varied recordings help.")
        return {"minutes": round(minutes, 1), "decisions": int(ds.n), "accuracy": round(max(best, 0), 3),
                "accuracy_before": round(before, 3), "baseline": round(float(baseline), 3), "used": False}
    policy.load_state_dict(best_state)
    log(f"Done studying: it now picks what you picked {best:.0%} of the time "
        f"(was {before:.0%}; always pressing your most common choice would get {baseline:.0%}).")
    return {"minutes": round(minutes, 1), "decisions": int(ds.n), "accuracy": round(best, 3),
            "accuracy_before": round(before, 3), "baseline": round(float(baseline), 3), "used": True}
