"""Race the ghost: points for being as fast as (or faster than) the best so far, a penalty for slower.

Each level (or track) is split into points along the way: every PACE_UNIT of the game's
progress (Mario World: 128 pixels; Mario Kart: each track checkpoint). The fastest time ever
recorded at each split is the ghost. Reaching a split:
  - as fast as the ghost or faster: + MATCH, plus SCALE per second ahead
  - slower: - SCALE per second behind
(capped at CAP either way per split). Faster times become the new ghost straight away.

Attempts that start from a practice checkpoint aren't timed (their clock didn't start at the line).
"""

from __future__ import annotations

import gymnasium as gym

SCALE = 0.5      # reward per second ahead of / behind the ghost
MATCH = 0.2      # bonus for being at least as fast as the ghost
CAP = 2.0        # most reward or penalty from any single split
TOLERANCE = 3    # frames that still count as "as fast"


class Pace(gym.Wrapper):
    def __init__(self, env, unit: int):
        super().__init__(env)
        self.unit = unit
        self.ghosts: dict[str, dict[int, int]] = {}   # level -> {split: fastest frame}
        self.level = "default"
        self.timed = True

    def reset(self, **kw):
        raw = self.env.unwrapped
        self.level = getattr(raw, "_gl_level", None) or "default"
        self.timed = not getattr(raw, "_gl_from_checkpoint", False)
        self.reached: set[int] = set()
        self.frame = 0
        self.first = None
        return self.env.reset(**kw)

    def step(self, action):
        obs, rew, term, trunc, info = self.env.step(action)
        self.frame += 1
        p = info.get("progress")
        if self.timed and p is not None:
            split = int(p) // self.unit
            if self.first is None:
                self.first = split  # where this attempt started
            elif split > self.first and split not in self.reached:
                self.reached.add(split)
                ghost = self.ghosts.setdefault(self.level, {})
                best = ghost.get(split)
                if best is not None:
                    ahead = (best - self.frame) / 60.0
                    bonus = SCALE * ahead + (MATCH if self.frame <= best + TOLERANCE else 0.0)
                    rew += max(-CAP, min(CAP, bonus))
                    info = dict(info, pace=round(ahead, 2))
                if best is None or self.frame < best:
                    ghost[split] = self.frame
        return obs, rew, term, trunc, info
