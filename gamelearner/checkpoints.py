"""Practise the hard parts: start some attempts just before where it usually fails.

On long levels the AI keeps replaying the easy opening and rarely gets practice where it
actually fails. During attempts the emulator state is saved at new progress points
(info["progress"] from the game's reward recipe), kept only if the AI then survives a couple
of seconds there, and spread out along the level (not all bunched at the furthest point).

A share of attempts start from a checkpoint: mostly the one just before the point where
attempts from the real start usually end (that's where it needs practice), otherwise any of
them. This is the core idea of the "Go-Explore" research on famously hard games.

With the solver (solver.py), the run also starts with save points all along the route it
found, so practice reaches parts of the level the AI couldn't get to on its own yet.

Training only: Watch and live streams always play from the real start.
"""

from __future__ import annotations

import random
import statistics
import zlib
from collections import deque

import gymnasium as gym

SHARE = 0.3          # fraction of attempts that start from a checkpoint
KEEP = 16            # checkpoints kept per level
CONFIRM = 120        # frames the AI must survive after a point before it becomes a checkpoint
SPREAD = 16          # checkpoints are kept at least (level so far / SPREAD) progress apart


class Checkpoints(gym.Wrapper):
    def __init__(self, env, seeds: dict | None = None):
        super().__init__(env)
        self.saved: dict[str, list[tuple[float, bytes]]] = {}   # level -> [(progress, compressed state)]
        self.reach: dict[str, deque] = {}                        # level -> furthest progress of recent real-start attempts
        self.level = "default"
        self.best = float("-inf")
        self.far = float("-inf")
        self.pending: tuple[float, bytes, int] | None = None
        self.frame = 0
        self.from_checkpoint = False
        self.origin = env.unwrapped.initial_state   # the real start (whole-game mode sets one per level)
        for level, cps in (seeds or {}).items():    # the solver's route
            self.level = level
            for cp in cps:
                self._keep(cp)
        self.level = "default"

    def _level(self) -> str:
        return getattr(self.env.unwrapped, "_gl_level", None) or "default"

    def _choose(self, cps):
        reach = self.reach.get(self.level)
        if reach and random.random() < 0.7:
            # where real-start attempts usually end: start just before it
            typical = statistics.median(reach)
            before = [c for c in cps if c[0] < typical]
            if before:
                return before[-1]
            return cps[0]
        return random.choice(cps)

    def reset(self, **kw):
        raw = self.env.unwrapped
        self.level = self._level()
        cps = self.saved.get(self.level, [])
        self.from_checkpoint = bool(cps) and random.random() < SHARE
        start = getattr(raw, "_gl_level_state", None) or self.origin
        raw._gl_from_checkpoint = self.from_checkpoint
        if self.from_checkpoint:
            raw.initial_state = zlib.decompress(self._choose(cps)[1])
        else:
            raw.initial_state = start
        self.best = float("-inf")
        self.far = float("-inf")
        self.pending, self.frame = None, 0
        return self.env.reset(**kw)

    def _keep(self, point):
        cps = self.saved.setdefault(self.level, [])
        top = max([point[0]] + [c[0] for c in cps])
        gap = max(1.0, abs(top) / SPREAD)
        near = [i for i, c in enumerate(cps) if abs(c[0] - point[0]) < gap]
        for i in reversed(near):  # replace nearby ones with the fresher state
            del cps[i]
        cps.append(point)
        cps.sort(key=lambda c: c[0])
        while len(cps) > KEEP:   # thin out: drop the one closest to its neighbour
            gaps = [cps[i + 1][0] - cps[i][0] for i in range(len(cps) - 1)]
            del cps[gaps.index(min(gaps)) + 1]

    def step(self, action):
        obs, rew, term, trunc, info = self.env.step(action)
        self.frame += 1
        p = info.get("progress")
        if p is not None:
            self.far = max(self.far, p)
            if not (term or trunc):
                if p > self.best:
                    self.best = p
                    if self.pending is None:  # keep it until confirmed; the next new point makes the next one
                        self.pending = (p, zlib.compress(self.env.unwrapped.em.get_state(), 1), self.frame)
                if self.pending and self.frame - self.pending[2] >= CONFIRM:
                    self._keep(self.pending[:2])
                    self.pending = None
        if term or trunc:
            self.pending = None
            if not self.from_checkpoint and self.far > float("-inf"):
                self.reach.setdefault(self.level, deque(maxlen=30)).append(self.far)
            info = dict(info, from_checkpoint=self.from_checkpoint)
        elif self.from_checkpoint:
            info = dict(info, from_checkpoint=True)
        return obs, rew, term, trunc, info
