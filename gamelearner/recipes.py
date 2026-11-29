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


# Games stable-retro already supports, but whose built-in reward teaches the wrong thing.
OVERRIDES = {
    # stock data rewards score only and ends at game over; score barely moves in SMW
    "SuperMarioWorld-Snes-v0": {
        "recipe": "mario_world_progress",
        # 3 of 10 choices jump (the old set had 6 of 11, so an undecided AI hopped constantly)
        "combos": [[], ["RIGHT"], ["RIGHT", "Y"], ["RIGHT", "B"], ["RIGHT", "Y", "B"], ["RIGHT", "A"],
                   ["LEFT"], ["LEFT", "Y"], ["DOWN"], ["Y"]],
        # runs made before that keep their controls (their brains were built for 11 choices)
        "solver_prefer": "RIGHT",   # the solver mostly tries choices that move right (solver.py)
        # moves a person would try (solver.py): [buttons, fewest, most decisions] in order.
        # Backing up, then a sprint, then a running (spin) jump: gets onto tall stacks and over gaps.
        "solver_moves": [
            [[["LEFT", "Y"], 3, 14], [["RIGHT", "Y"], 8, 22], [["RIGHT", "Y", "B"], 3, 12], [["RIGHT", "Y"], 0, 8]],
            [[["LEFT", "Y"], 3, 14], [["RIGHT", "Y"], 8, 22], [["RIGHT", "A"], 3, 12], [["RIGHT"], 0, 8]],
            [[["RIGHT", "Y"], 6, 20], [["RIGHT", "Y", "B"], 6, 14]],
            [[[], 4, 30], [["RIGHT", "B"], 3, 12]],                    # wait (moving platforms), then hop on
        ],
        "combos_legacy": [[], ["RIGHT"], ["RIGHT", "Y"], ["RIGHT", "B"], ["RIGHT", "Y", "B"], ["RIGHT", "A"],
                          ["RIGHT", "Y", "A"], ["LEFT"], ["LEFT", "B"], ["B"], ["DOWN"]],
        # "Whole game": the levels stable-retro has starting points for, in the order you'd play them
        "campaign": ['YoshiIsland1', 'YoshiIsland2', 'YoshiIsland3', 'YoshiIsland4', 'DonutPlains1', 'DonutPlains2', 'DonutPlains3', 'DonutPlains4', 'DonutPlains5', 'VanillaDome1', 'VanillaDome2', 'VanillaDome3', 'VanillaDome4', 'VanillaDome5', 'Bridges1', 'Bridges2', 'Forest1', 'Forest2', 'Forest3', 'Forest4', 'Forest5', 'ChocolateIsland1', 'ChocolateIsland2', 'ChocolateIsland3'],
    },
}


def _scenario(game_dir: Path | None) -> dict:
    if not game_dir:
        return {}
    try:
        return json.loads((game_dir / "scenario.json").read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def combos(game: str, game_dir: Path | None) -> list[list[str]] | None:
    """The controls the AI chooses from, when a game defines its own (e.g. Mario Kart: always on the gas)."""
    if game in OVERRIDES:
        return OVERRIDES[game].get("combos")
    return _scenario(game_dir).get("game_learner_combos")


def campaign_for(game: str, game_dir: Path | None) -> list[str]:
    """The built-in level/track order for whole-game mode, if the game has one."""
    if game in OVERRIDES:
        return OVERRIDES[game].get("campaign", [])
    return _scenario(game_dir).get("game_learner_campaign", [])


def combos_for_run(cfg: dict, game_dir: Path | None) -> list[list[str]] | None:
    """The controls a run was created with (newer runs store them; older runs get what they had)."""
    if cfg.get("combos"):
        return cfg["combos"]
    legacy = OVERRIDES.get(cfg.get("game"), {}).get("combos_legacy")
    return legacy or combos(cfg.get("game"), game_dir)


def recipe_for(game: str, game_dir: Path | None) -> str | None:
    if game in OVERRIDES:
        return OVERRIDES[game].get("recipe")
    return _scenario(game_dir).get("game_learner_recipe")


# ------------------------------------------------------------------ recipes

class MarioKartLaps(gym.Wrapper):
    """Super Mario Kart: finish laps as fast as possible.

    + 1 for every track checkpoint passed (about one every half second at full speed)
    + 10 for every lap completed, + 20 for finishing the race (5 laps)
    + 2 for every racer passed, - 2 for every racer that passes it (Grand Prix), and
      + 5 per place ahead of last at the finish
    - the same amounts for going backwards, so wrong-way driving never pays
    - a small cost for every frame, so faster is always better
    The attempt ends when the race is finished, or if no new checkpoint is reached for 20 seconds.
    """

    FIRST_LAP, FINISHED = 128, 133        # lap counter: 127 before the start line, 128 = lap 1 ...
    PACE_UNIT = 1                         # race the ghost at every track checkpoint
    TIME_COST = 0.002                     # per frame (60 per second)
    PATIENCE = 20 * 60                    # frames without a new best checkpoint

    def _read(self):
        d = self.env.unwrapped.data
        return int(d.lookup_value("lap")), int(d.lookup_value("checkpoint"))

    def _place(self, lap, cp):
        """1st..8th, worked out from every racer's lap and checkpoint (each racer has a 0x100 block)."""
        mem = self.env.unwrapped.data.memory
        me, ahead = self._progress(lap, cp), 0
        for k in range(1, 8):
            olap = int(mem.extract(0x7E10C1 + k * 0x100, "|u1"))
            if 120 <= olap <= 140:  # a real racer (Time Trial has none)
                if self._progress(olap, int(mem.extract(0x7E10C0 + k * 0x100, "|u1"))) > me:
                    ahead += 1
        return ahead + 1

    def reset(self, **kw):
        obs, info = self.env.reset(**kw)
        self.prev = self._read()
        self.best = self._progress(*self.prev)
        self.since_best = 0
        self.place = self._place(*self.prev)
        self.frame = 0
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
        self.frame += 1
        if self.frame % 8 == 0:  # passing / being passed
            place = self._place(lap, cp)
            r += 2.0 * (self.place - place)
            self.place = place
        self.prev = (lap, cp)
        p = self._progress(lap, cp)
        if p > self.best:
            self.best, self.since_best = p, 0
        else:
            self.since_best += 1
        if lap >= self.FINISHED:
            r += 20.0 + 5.0 * (8 - self._place(lap, cp))
            term = True
            info = dict(info, goal=True)
        elif self.since_best >= self.PATIENCE:
            trunc = True
        info = dict(info, lap=max(0, lap - self.FIRST_LAP + 1), checkpoint=cp, progress=self.best, place=self.place)
        return obs, r, term, trunc, info


class PokemonProgress(gym.Wrapper):
    """Pokemon Red/Blue (international versions): explore, level up, catch, earn badges.

    + 0.05 for every map tile stepped on for the first time this attempt, + 2 for each new area
    + 1 per party level gained, + 3 per new Pokedex entry caught, + 30 per gym badge
    + 2 per story event (the game's event flags: Oak's parcel, the Pokedex, beaten trainers...)
    - 1 each time one of its Pokemon faints, - 5 for blacking out (whole party fainted)
    The attempt ends if nothing new is reached for 3 minutes.
    """

    PATIENCE = 3 * 60 * 60     # frames
    CHECK_EVERY = 8            # frames between memory reads (it only changes this fast)

    def _read(self):
        d = self.env.unwrapped.data
        v = d.lookup_value
        n = min(6, int(v("party_count")))
        levels = sum(int(v(f"party{i}_level")) for i in range(1, n + 1))
        hps = [int(v(f"party{i}_current_hp")) for i in range(1, n + 1)]
        hp = sum(hps)
        fainted = sum(1 for h in hps if h == 0)
        owned = sum(bin(int(v(f"owned_{i}"))).count("1") for i in range(19))
        mem = d.memory
        events = sum(bin(int(mem.extract(a, "|u1"))).count("1") for a in range(0xD747, 0xD887))
        return {"map": int(v("current_map")), "x": int(v("player_x")), "y": int(v("player_y")),
                "badges": bin(int(v("badges"))).count("1"), "levels": levels, "hp": hp, "party": n,
                "owned": owned, "events": events, "fainted": fainted}

    def reset(self, **kw):
        obs, info = self.env.reset(**kw)
        s = self._read()
        self.tiles = {(s["map"], s["x"], s["y"])}
        self.maps = {s["map"]}
        self.prev = s
        self.since_new = 0
        self.frame = 0
        return obs, info

    def step(self, action):
        obs, _, term, trunc, info = self.env.step(action)
        self.frame += 1
        self.since_new += 1
        r = 0.0
        if self.frame % self.CHECK_EVERY == 0:
            s, p = self._read(), self.prev
            if s["party"] == p["party"]:  # party sizes changing (catching, depositing) isn't levelling up
                r += max(0, s["levels"] - p["levels"]) * 1.0
            r += max(0, s["owned"] - p["owned"]) * 3.0
            r += max(0, s["badges"] - p["badges"]) * 30.0
            r += max(0, s["events"] - p["events"]) * 2.0
            if p["hp"] > 0 and s["hp"] == 0 and s["party"]:
                r -= 5.0
            if s["party"] == p["party"]:
                r -= max(0, s["fainted"] - p["fainted"]) * 1.0
            tile = (s["map"], s["x"], s["y"])
            if tile not in self.tiles:
                self.tiles.add(tile)
                r += 0.05
                self.since_new = 0
            if s["map"] not in self.maps:
                self.maps.add(s["map"])
                r += 2.0
            self.prev = s
            info = dict(info, badges=s["badges"], party_levels=s["levels"], places=len(self.maps),
                        tiles=len(self.tiles), caught=s["owned"])
        info = dict(info, progress=len(self.maps) * 1000 + self.prev["badges"] * 100000 +
                    self.prev["levels"] * 50 + self.prev["owned"] * 200 + self.prev["events"] * 2000)
        if self.since_new >= self.PATIENCE:
            trunc = True
        return obs, r, term, trunc, info


class MarioWorldProgress(gym.Wrapper):
    """Super Mario World: get further through the level, and finish it fast.

    + 1 for every 16 pixels (one tile) further right than the furthest point this attempt
    + 50 for reaching the goal, plus 0.5 for every second left on the level timer
    - a small cost every frame, so standing around never pays
    - 25 for dying (the attempt ends there)
    - 5 for getting hit (losing a power-up), + 5 for grabbing a mushroom, flower or feather
    - 0.25 for each jump (takeoff), so hopping for no reason costs a little
    + 2 for defeating an enemy (stomp, spin jump, fireball, shell...), more for chains; a little
      for coins (from the in-game score: 0.1 per 10 points, at most 5 at once)
    The attempt also ends 15 seconds after the last new progress.
    """

    TIME_COST = 0.002          # per frame
    PATIENCE = 15 * 60         # frames
    PACE_UNIT = 128            # race the ghost every 128 pixels (8 tiles)
    JUMP_COST = 0.25

    def _mem(self, addr, kind="|u1"):
        return int(self.env.unwrapped.data.memory.extract(addr, kind))

    def _x(self):
        return self._mem(0x7E0094, "<u2")          # Mario's X position in the level

    def reset(self, **kw):
        obs, info = self.env.reset(**kw)
        self.best = self._x()
        self.since_best = 0
        self.done_flag = False
        self.powerup = self._mem(0x7E0019)        # 0 small, 1 big, 2 cape, 3 fire
        self.score = self._score()
        self.air = self._mem(0x7E0072)            # 0 on the ground, 11 rising from a jump, 36 falling
        return obs, info

    def _score(self):
        return self._mem(0x7E0F34, "<u4") & 0xFFFFFF  # in tens of points

    def step(self, action):
        obs, _, term, trunc, info = self.env.step(action)
        r = -self.TIME_COST
        x = self._x()
        if x > self.best + 15:                     # ignore tiny wobbles
            r += (x - self.best) / 16.0
            self.best = x
            self.since_best = 0
        else:
            self.since_best += 1
        air = self._mem(0x7E0072)
        if self.air == 0 and air == 11:           # took off
            r -= self.JUMP_COST
        self.air = air
        sc = self._score()
        if sc > self.score and not self.done_flag:   # enemies defeated, coins (not the goal tally)
            r += min(5.0, 0.1 * (sc - self.score))
        self.score = sc
        pw = self._mem(0x7E0019)
        if pw != self.powerup:
            r += -5.0 if pw == 0 else 5.0   # a hit always drops Mario to small; anything else is a pick-up
            self.powerup = pw
        if self._mem(0x7E0071) == 0x09:            # death animation
            r -= 25.0
            term = True
        elif self._mem(0x7E1493) and not self.done_flag:   # goal reached (end-of-level timer runs)
            self.done_flag = True
            seconds_left = self._mem(0x7E0F31) * 100 + self._mem(0x7E0F32) * 10 + self._mem(0x7E0F33)
            # the speed bonus only counts from the real start (a practice checkpoint near the goal isn't fast)
            r += 50.0 + (0.0 if getattr(self.env.unwrapped, "_gl_from_checkpoint", False) else 0.5 * seconds_left)
            term = True
            info = dict(info, goal=True)
        elif self.since_best >= self.PATIENCE:
            trunc = True
        info = dict(info, progress=self.best, height=self._mem(0x7E0096, "<u2"))
        return obs, r, term, trunc, info


RECIPES = {"mario_kart_laps": MarioKartLaps, "pokemon_progress": PokemonProgress,
           "mario_world_progress": MarioWorldProgress}


def wrap(env, game: str, game_dir: Path | None):
    """Apply the game's recipe, if it has one."""
    cls = RECIPES.get(recipe_for(game, game_dir) or "")
    return cls(env) if cls else env


def pace_unit(game: str, game_dir: Path | None) -> int | None:
    """How often the game races its own ghost (see pace.py); None if it doesn't."""
    cls = RECIPES.get(recipe_for(game, game_dir) or "")
    return getattr(cls, "PACE_UNIT", None) if cls else None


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
