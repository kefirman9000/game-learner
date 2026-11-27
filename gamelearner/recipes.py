"""Built-in support for specific games stable-retro doesn't cover: how to score them.

Each bundled game lives in gamelearner/integrations/<Game>/ (memory addresses, start states,
the ROM fingerprints it accepts). At startup those files are copied into the user's games
folder, and a ROM you already added as a custom game is moved over automatically.
The reward itself is a small wrapper (a "recipe") applied right after the emulator.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import gymnasium as gym
import numpy as np

BUNDLED = Path(__file__).parent / "integrations"
SHIPPED_FILES = ("data.json", "scenario.json", "metadata.json", "rom.sha")


def recipe_name(game_dir: Path) -> str | None:
    try:
        return json.loads((game_dir / "scenario.json").read_text()).get("game_learner_recipe")
    except (OSError, json.JSONDecodeError):
        return None


# ------------------------------------------------------------------ recipes

class MarioKartLaps(gym.Wrapper):
    """Super Mario Kart: finish laps as fast as possible.

    + 1 for every track checkpoint passed (about one every half second at full speed)
    + 10 for every lap completed, + 20 for finishing the race (5 laps)
    - the same amounts for going backwards, so wrong-way driving never pays
    - a small cost for every frame, so faster is always better
    The attempt ends when the race is finished, or if no new checkpoint is reached for 20 seconds.
    """

    FIRST_LAP, FINISHED = 128, 133        # lap counter: 127 before the start line, 128 = lap 1 ...
    TIME_COST = 0.002                     # per frame (60 per second)
    PATIENCE = 20 * 60                    # frames without a new best checkpoint

    def _read(self):
        d = self.env.unwrapped.data
        return int(d.lookup_value("lap")), int(d.lookup_value("checkpoint"))

    def reset(self, **kw):
        obs, info = self.env.reset(**kw)
        self.prev = self._read()
        self.best = self._progress(*self.prev)
        self.since_best = 0
        return obs, info

    @staticmethod
    def _progress(lap, cp):
        return lap * 256 + cp

    def step(self, action):
        obs, _, term, trunc, info = self.env.step(action)
        lap, cp = self._read()
        plap, pcp = self.prev
        if lap == plap:
            r = float(np.clip(cp - pcp, -3, 3))
        elif lap == plap + 1:           # crossed the finish line forwards
            r = 1.0 + (10.0 if plap >= self.FIRST_LAP else 0.0)
        elif lap == plap - 1:           # crossed it backwards
            r = -1.0 - (10.0 if lap >= self.FIRST_LAP else 0.0)
        else:                           # reset or a glitch: no reward either way
            r = 0.0
        r -= self.TIME_COST
        self.prev = (lap, cp)
        p = self._progress(lap, cp)
        if p > self.best:
            self.best, self.since_best = p, 0
        else:
            self.since_best += 1
        if lap >= self.FINISHED:
            r += 20.0
            term = True
        elif self.since_best >= self.PATIENCE:
            trunc = True
        info = dict(info, lap=max(0, lap - self.FIRST_LAP + 1), checkpoint=cp)
        return obs, r, term, trunc, info


RECIPES = {"mario_kart_laps": MarioKartLaps}


def wrap(env, game_dir: Path | None):
    """Apply the game's recipe, if it has one."""
    name = recipe_name(game_dir) if game_dir else None
    cls = RECIPES.get(name or "")
    return cls(env) if cls else env


# ------------------------------------------------------------------ installing bundled games

def install(custom_dir: Path, states_dir: Path):
    """Copy bundled game support into the user's games folder; adopt matching custom ROMs."""
    if not BUNDLED.is_dir():
        return
    custom_dir.mkdir(parents=True, exist_ok=True)
    for src in BUNDLED.iterdir():
        if not (src / "rom.sha").exists():
            continue
        dst = custom_dir / src.name
        dst.mkdir(exist_ok=True)
        for f in [*(src / n for n in SHIPPED_FILES), *src.glob("*.state")]:
            if f.exists() and (not (dst / f.name).exists() or (dst / f.name).read_bytes() != f.read_bytes()):
                shutil.copyfile(f, dst / f.name)
        if any(dst.glob("rom.*[!a]")):  # rom.sfc / rom.gb ... (not rom.sha)
            continue
        shas = set((src / "rom.sha").read_text().split())
        for other in custom_dir.iterdir():
            if other == dst or not other.is_dir() or not (other / "rom.sha").exists():
                continue
            if set((other / "rom.sha").read_text().split()) & shas:
                for rom in other.glob("rom.*"):
                    if rom.suffix != ".sha":
                        shutil.copyfile(rom, dst / rom.name)
                # bring the player's own save states along too
                old_states, new_states = states_dir / other.name, states_dir / dst.name
                if old_states.is_dir():
                    new_states.mkdir(parents=True, exist_ok=True)
                    for s in old_states.glob("*.state"):
                        if not (new_states / s.name).exists():
                            shutil.copyfile(s, new_states / s.name)
                break
