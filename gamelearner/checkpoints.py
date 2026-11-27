"""Practise the hard parts: start some attempts from the furthest point reached so far.

On long levels the AI keeps replaying the easy opening and rarely gets practice where it
actually fails. Whenever an attempt gets further than ever before (the game's reward recipe
reports info["progress"]), the emulator state there is saved as a checkpoint, kept only if the
AI then survives a couple of seconds (so it never starts somewhere it's doomed). A share of
later attempts start from a checkpoint, mostly the furthest. This is the core idea of the
"Go-Explore" research that cracked famously hard games.

Training only: Watch and live streams always play from the real start.
"""

from __future__ import annotations

import random
import zlib

import gymnasium as gym

SHARE = 0.4          # fraction of attempts that start from a checkpoint
KEEP = 8             # checkpoints kept per level (oldest-least-progress dropped first)
CONFIRM = 120        # frames the AI must survive after a new best before it becomes a checkpoint


class Checkpoints(gym.Wrapper):
    def __init__(self, env):
        super().__init__(env)
        self.saved: dict[str, list[tuple[float, bytes]]] = {}   # level -> [(progress, compressed state)]
        self.level = "default"
        self.best = float("-inf")
        self.pending: tuple[float, bytes, int] | None = None
        self.frame = 0
        self.from_checkpoint = False
        self.origin = env.unwrapped.initial_state   # the real start (whole-game mode sets one per level)

    def _level(self) -> str:
        return getattr(self.env.unwrapped, "_gl_level", None) or "default"

    def reset(self, **kw):
        raw = self.env.unwrapped
        self.level = self._level()
        cps = self.saved.get(self.level, [])
        self.from_checkpoint = bool(cps) and random.random() < SHARE
        start = getattr(raw, "_gl_level_state", None) or self.origin
        raw._gl_from_checkpoint = self.from_checkpoint
        if self.from_checkpoint:
            _, blob = cps[-1] if random.random() < 0.6 else random.choice(cps)
            raw.initial_state = zlib.decompress(blob)
        else:
            raw.initial_state = start
        self.best = cps[-1][0] if cps else float("-inf")
        self.pending, self.frame = None, 0
        return self.env.reset(**kw)

    def step(self, action):
        obs, rew, term, trunc, info = self.env.step(action)
        self.frame += 1
        p = info.get("progress")
        if p is not None and not (term or trunc):
            if p > self.best:
                self.best = p
                if self.pending is None:  # keep it until confirmed; the next new best makes the next one
                    self.pending = (p, zlib.compress(self.env.unwrapped.em.get_state(), 1), self.frame)
            if self.pending and self.frame - self.pending[2] >= CONFIRM:
                cps = self.saved.setdefault(self.level, [])
                cps.append(self.pending[:2])
                cps.sort(key=lambda c: c[0])
                del cps[:-KEEP]
                self.pending = None
        if term or trunc:
            self.pending = None
            info = dict(info, from_checkpoint=self.from_checkpoint)
        elif self.from_checkpoint:
            info = dict(info, from_checkpoint=True)
        return obs, rew, term, trunc, info
