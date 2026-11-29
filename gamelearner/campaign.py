"""'Whole game' mode: one AI learns a list of levels and plays them in order.

Training (curriculum): every attempt starts on one of the levels unlocked so far: half the
time the furthest one, otherwise any earlier one so it doesn't forget them.
Training ("keep moving forward", cfg["campaign_forward"]): each game copy stays on its level,
retrying after every death, until it clears it from the real start; then it moves on to the
next one, and only loops back to the first level after the last. Positions survive a resume. A level unlocks
the next once it has been cleared CLEARS_TO_UNLOCK times. Each game copy keeps its tallies in
runs/<run>/levels/env<N>.json and all copies read each other's.

Watching / streaming (in order): starts at the first level, moves on after reaching the goal,
retries after dying, and loops back to the start after the last level.
"""

from __future__ import annotations

import gzip
import json
import random
import time
from pathlib import Path

import gymnasium as gym

from . import games, media

CLEARS_TO_UNLOCK = 3


def levels_for(game: str) -> list[str]:
    """The game's level order: its built-in order, then the player's own saved starting points."""
    from .recipes import campaign_for
    game_dir = games.CUSTOM_DIR / game if games.is_custom(game) else None
    order = [s for s in campaign_for(game, game_dir) if s in games.builtin_states(game)]
    return order + [s for s in games.user_states(game) if s not in order]


def _blob(game: str, name: str) -> bytes:
    user = games.state_path(game, name)
    if user.exists():
        path = user
    else:
        r = games.retro()
        path = Path(r.data.get_file_path(game, f"{name}.state", games.all_integrations(r)))
    with gzip.open(path, "rb") as f:
        return f.read()


def tallies(run: Path) -> dict:
    """Combined {level: {"tries": n, "clears": n}} from every game copy."""
    total: dict = {}
    for p in (run / "levels").glob("env*.json"):
        try:
            for lvl, t in json.loads(p.read_text()).items():
                cur = total.setdefault(lvl, {"tries": 0, "clears": 0})
                cur["tries"] += t.get("tries", 0)
                cur["clears"] += t.get("clears", 0)
        except (OSError, json.JSONDecodeError):
            continue
    return total


def unlocked(levels: list[str], tal: dict) -> int:
    n = 1
    for lvl in levels[:-1]:
        if tal.get(lvl, {}).get("clears", 0) >= CLEARS_TO_UNLOCK:
            n += 1
        else:
            break
    return n


def summary(run: Path, cfg: dict) -> dict | None:
    levels = cfg.get("campaign")
    if not levels:
        return None
    tal = tallies(run)
    return {"levels": levels, "unlocked": unlocked(levels, tal), "tallies": tal}


class Campaign(gym.Wrapper):
    """Picks the level for each attempt (see module docstring). Wraps the game's reward recipe,
    which reports info["goal"] when a level is finished."""

    def __init__(self, env, cfg: dict, run: Path | None, rank: int):
        super().__init__(env)
        self.game = cfg["game"]
        self.levels = cfg["campaign"]
        self.blobs = {lvl: _blob(self.game, lvl) for lvl in self.levels}
        self.run, self.rank = run, rank
        self.in_order = run is None
        # watching: shared cursor so the next attempt (a fresh player) continues where this one left off
        self.cursor = cfg.setdefault("_cursor", {"i": 0}) if self.in_order else None
        self.mine: dict = {}
        self.current = self.levels[0]
        self.cleared = False
        self._known_unlocked = 1
        self.forward = bool(cfg.get("campaign_forward")) and not self.in_order
        self.pos = 0
        if self.forward and run is not None:
            try:
                self.pos = int(json.loads((run / "levels" / f"pos{rank}.json").read_text())["i"])
            except (OSError, ValueError, KeyError, json.JSONDecodeError):
                self.pos = rank % 2   # spread the copies over the first two levels at the start

    def _pick(self) -> str:
        if self.in_order:
            return self.levels[self.cursor["i"] % len(self.levels)]
        if self.forward:
            return self.levels[self.pos % len(self.levels)]
        tal = tallies(self.run)
        n = unlocked(self.levels, tal)
        if self.rank == 0 and n > self._known_unlocked:
            for lvl in self.levels[self._known_unlocked:n]:
                media.journal(self.run, f"Unlocked **{lvl}** ({n} of {len(self.levels)} levels).")
            self._known_unlocked = n
        return self.levels[n - 1] if random.random() < 0.5 else random.choice(self.levels[:n])

    def reset(self, **kw):
        if self.in_order and self.cleared:
            self.cursor["i"] = (self.cursor["i"] + 1) % len(self.levels)
        if self.forward and self.cleared:
            self.pos = (self.pos + 1) % len(self.levels)
            if self.run is not None:
                d = self.run / "levels"
                d.mkdir(exist_ok=True)
                tmp = d / f"pos{self.rank}.tmp"
                tmp.write_text(json.dumps({"i": self.pos}))
                media.replace_file(tmp, d / f"pos{self.rank}.json")
                if self.pos == 0 and self.rank == 0:
                    media.journal(self.run, "Went through every level; starting the loop again from the first.")
        self.cleared = False
        self.current = self._pick()
        raw = self.env.unwrapped
        raw.initial_state = raw._gl_level_state = self.blobs[self.current]
        raw._gl_level = self.current
        return self.env.reset(**kw)

    def step(self, action):
        obs, rew, term, trunc, info = self.env.step(action)
        if info.get("goal") and not info.get("from_checkpoint"):  # a clear from a checkpoint doesn't count
            self.cleared = True
        info = dict(info, level=self.current)
        if (term or trunc) and self.run is not None:
            t = self.mine.setdefault(self.current, {"tries": 0, "clears": 0})
            t["tries"] += 1
            t["clears"] += int(self.cleared)
            d = self.run / "levels"
            d.mkdir(exist_ok=True)
            tmp = d / f"env{self.rank}.tmp"
            tmp.write_text(json.dumps(self.mine))
            media.replace_file(tmp, d / f"env{self.rank}.json")
            if self.cleared and self.rank == 0 and t["clears"] == 1:
                media.journal(self.run, f"First clear of **{self.current}**.")
        return obs, rew, term, trunc, info
