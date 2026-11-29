"""Layers between the emulator and the AI.

Order (inner -> outer):
  emulator -> FrameTap -> ButtonCombos -> FrameSkip -> ScoreScale
           -> ExploreBonus -> TimeLimit -> EpisodeLog -> 84x84 grayscale
"""

from __future__ import annotations

import csv
import os
import time
from collections import Counter

import cv2
import gymnasium as gym
import numpy as np


class FrameTap(gym.Wrapper):
    """Keeps full-resolution frames (and game audio) so they can be shown or recorded."""

    def __init__(self, env, keep_every: int = 2):
        super().__init__(env)
        self.keep_every = keep_every
        self.frames: list[np.ndarray] = []
        self.recording = False
        self.audio_on = False       # collect game audio into self.audio
        self.audio: list[np.ndarray] = []
        self.audio_rate = None
        self.latest = None
        self._n = 0

    def _grab_audio(self):
        try:
            em = self.env.unwrapped.em
            if self.audio_rate is None:
                self.audio_rate = float(em.get_audio_rate())
            a = em.get_audio()
            if len(a):
                self.audio.append(np.array(a, dtype=np.int16).reshape(-1, 2))
        except (AttributeError, RuntimeError):
            self.audio_on = False  # this emulator build has no audio; carry on silently

    def take_audio(self) -> np.ndarray | None:
        if not self.audio:
            return None
        out = np.concatenate(self.audio)
        self.audio = []
        return out

    def reset(self, **kw):
        obs, info = self.env.reset(**kw)
        self.latest = obs
        self._n = 0
        if self.recording:
            self.frames = [obs.copy()]
        return obs, info

    def step(self, action):
        obs, rew, term, trunc, info = self.env.step(action)
        self.latest = obs
        self._n += 1
        if self.recording and self._n % self.keep_every == 0:
            self.frames.append(obs.copy())
        if self.audio_on:
            self._grab_audio()
        return obs, rew, term, trunc, info


def button_combos(buttons: list, allow_start: bool) -> list[list[str]]:
    """A compact set of sensible controller inputs for any console."""
    have = {b for b in buttons if b}
    pref = "DPAD_" if "DPAD_LEFT" in have else ""
    up, down, left, right = (pref + d for d in ("UP", "DOWN", "LEFT", "RIGHT"))
    face = [b for b in ("A", "B", "X", "Y", "C", "Z", "BUTTON") if b in have]
    shoulders = [b for b in ("L", "R") if b in have]
    combos = [[], [up], [down], [left], [right],
              [up, left], [up, right], [down, left], [down, right]]
    combos += [[f] for f in face]
    combos += [[d, f] for d in (left, right) for f in face]
    combos += [[up, f] for f in face[:2]] + [[down, f] for f in face[:2]]
    combos += [[s] for s in shoulders]
    if allow_start:
        combos += [[b] for b in ("START", "SELECT", "MODE", "RESET", "PAUSE") if b in have]
    return [c for c in combos if all(b in have for b in c)]


class ButtonCombos(gym.ActionWrapper):
    """Turns 'press any of 4,096 button patterns' into ~20-30 useful choices."""

    def __init__(self, env, allow_start: bool, combos: list[list[str]] | None = None):
        super().__init__(env)
        buttons = env.unwrapped.buttons
        self.combos = combos or button_combos(buttons, allow_start)
        self._masks = []
        for combo in self.combos:
            mask = np.zeros(env.action_space.n, dtype=np.int8)
            for b in combo:
                mask[buttons.index(b)] = 1
            self._masks.append(mask)
        self.action_space = gym.spaces.Discrete(len(self._masks))

    def action(self, act):
        return self._masks[int(act)].copy()

    def describe(self, act) -> str:
        return "+".join(self.combos[int(act)]) or "(nothing)"


class FrameSkip(gym.Wrapper):
    """Repeat each decision for n frames; occasionally keep the old input (sticky)."""

    def __init__(self, env, n: int = 4, sticky: float = 0.25):
        super().__init__(env)
        self.n, self.sticky = n, sticky
        self.cur = None
        self.rng = np.random.default_rng()

    def reset(self, **kw):
        self.cur = None
        return self.env.reset(**kw)

    def step(self, action):
        # Sticky actions: sometimes the "new" decision arrives one frame late,
        # like a human's reaction time. Makes the AI robust instead of brittle.
        total, term, trunc, info, obs = 0.0, False, False, {}, None
        for i in range(self.n):
            if i == 0 and self.cur is not None and self.rng.random() < self.sticky:
                act = self.cur
            else:
                act = action
            obs, rew, term, trunc, info = self.env.step(act)
            total += float(rew)
            if term or trunc:
                break
        self.cur = action
        info = dict(info)
        info["raw_reward"] = total
        return obs, total, term, trunc, info


class EpisodeLog(gym.Wrapper):
    """Writes one CSV row per finished episode: the raw record of the learning."""

    FIELDS = ["time", "env", "episode", "steps", "game_score", "explore_reward",
              "unique_screens", "length"]

    def __init__(self, env, path: str | None, rank: int, step_offset: int = 0):
        super().__init__(env)
        self.path, self.rank = path, rank
        self.episode = 0
        self.total_steps = step_offset
        self._reset_counters()
        if path and not os.path.exists(path):
            with open(path, "w", newline="") as f:
                csv.writer(f).writerow(self.FIELDS)

    def _reset_counters(self):
        self.score = 0.0
        self.bonus = 0.0
        self.new = 0
        self.length = 0

    def reset(self, **kw):
        self._reset_counters()
        return self.env.reset(**kw)

    def step(self, action):
        obs, rew, term, trunc, info = self.env.step(action)
        self.score += info.get("raw_reward", rew)
        self.bonus += info.get("explore_bonus", 0.0)
        self.new += info.get("new_screen", 0)
        self.length += 1
        self.total_steps += 1
        if term or trunc:
            self.episode += 1
            info = dict(info)
            info["game_score"] = self.score
            info["unique_screens"] = self.new
            if self.path:
                with open(self.path, "a", newline="") as f:
                    csv.writer(f).writerow([
                        f"{time.time():.0f}", self.rank, self.episode, self.total_steps,
                        f"{self.score:.2f}", f"{self.bonus:.2f}", self.new, self.length])
                # how the attempt ended, for the progress report
                outcome = "goal" if info.get("goal") else ("ended" if term else "cut_short")
                opath = os.path.join(os.path.dirname(self.path), f"outcomes_env{self.rank}.csv")
                new_file = not os.path.exists(opath)
                with open(opath, "a", newline="") as f:
                    w = csv.writer(f)
                    if new_file:
                        w.writerow(["time", "steps", "level", "from_checkpoint", "outcome", "score", "length", "progress"])
                    w.writerow([f"{time.time():.0f}", self.total_steps, info.get("level", ""),
                                int(bool(info.get("from_checkpoint"))), outcome, f"{self.score:.2f}",
                                self.length, info.get("progress", "")])
        return obs, rew, term, trunc, info


class ExploreBonus(gym.Wrapper):
    """Curiosity: rewards reaching screens the AI hasn't seen much yet.

    This is what lets the AI make progress in games with no score hooked up
    (any GBA game, any ROM stable-retro doesn't know). It also ends episodes
    where nothing new has happened for a while, so the AI doesn't idle.
    """

    def __init__(self, env, scale: float = 1.0, patience: int = 600, game_weight: float = 1.0):
        super().__init__(env)
        self.scale, self.patience, self.game_weight = scale, patience, game_weight
        self.counts: Counter = Counter()
        self.since_new = 0

    @staticmethod
    def _key(frame):
        small = cv2.resize(frame, (16, 12), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY) // 32  # 8 brightness levels
        return gray.tobytes()

    def reset(self, **kw):
        obs, info = self.env.reset(**kw)
        self.since_new = 0
        self.counts[self._key(obs)] += 1
        return obs, info

    def step(self, action):
        obs, rew, term, trunc, info = self.env.step(action)
        k = self._key(obs)
        self.counts[k] += 1
        n = self.counts[k]
        bonus = self.scale / np.sqrt(n)
        if n == 1:
            self.since_new = 0
        else:
            self.since_new += 1
        if self.since_new >= self.patience:
            trunc = True
        info = dict(info)
        info["explore_bonus"] = bonus
        info["new_screen"] = int(n == 1)
        return obs, self.game_weight * rew + bonus, term, trunc, info


class ScoreScale(gym.RewardWrapper):
    """Squash game-score jumps (e.g. +1000 for a boss) into a learnable range."""

    def reward(self, r):
        return float(np.sign(r) * np.log1p(abs(r)))


VISIONS = {
    # what DeepMind's Atari agents saw: small and black-and-white; cheap, fine for simple games
    "gray84": (84, 1),
    # colour and a bit sharper, so small enemies don't blur into the background
    "color112": (112, 3),
}


def eyes(frame: np.ndarray, vision: str = "gray84") -> np.ndarray:
    """One emulator frame as the AI sees it: (size, size, channels) uint8."""
    size, ch = VISIONS.get(vision, VISIONS["gray84"])
    small = cv2.resize(frame, (size, size), interpolation=cv2.INTER_AREA)
    if ch == 1:
        return cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)[:, :, None]
    return small


class Eyes(gym.ObservationWrapper):
    """What the AI sees each step (see VISIONS)."""

    def __init__(self, env, vision: str = "gray84"):
        super().__init__(env)
        self.vision = vision if vision in VISIONS else "gray84"
        size, ch = VISIONS[self.vision]
        self.observation_space = gym.spaces.Box(0, 255, (size, size, ch), np.uint8)

    def observation(self, obs):
        return eyes(obs, self.vision)


Gray84 = Eyes  # older name


def build_env(cfg: dict, rank: int = 0, log_path: str | None = None, step_offset: int = 0,
              run_dir: str | None = None):
    """Everything one game instance needs. cfg comes from the run's config.json.

    If run_dir is given and this is game copy #1, it also gets the training
    camera (live view, timelapse, best-moment catches).
    """
    from .games import make_base_env

    env = make_base_env(cfg["game"], cfg.get("state"))
    from . import games, recipes
    game_dir = games.CUSTOM_DIR / cfg["game"] if games.is_custom(cfg["game"]) else None
    env = recipes.wrap(env, cfg["game"], game_dir)
    unit = recipes.pace_unit(cfg["game"], game_dir)
    if cfg.get("race_ghost", True) and log_path and unit:
        from .pace import Pace  # training only: points for beating its best run's split times
        env = Pace(env, unit)
    if (cfg.get("practice_hard_parts") or cfg.get("solver")) and log_path and recipes.recipe_for(cfg["game"], game_dir):
        from pathlib import Path
        from .checkpoints import Checkpoints  # training only: some attempts start at its furthest point
        seeds = None
        if cfg.get("solver"):
            from .solver import load_checkpoints  # save points along the solver's route
            seeds = load_checkpoints(Path(log_path).parent.parent)
        env = Checkpoints(env, seeds)
    if cfg.get("campaign"):  # "Whole game": choose the level for each attempt
        from pathlib import Path
        from .campaign import Campaign
        env = Campaign(env, cfg, Path(log_path).parent.parent if log_path else None, rank)
    env = FrameTap(env)
    env = ButtonCombos(env, allow_start=cfg["allow_start"], combos=recipes.combos_for_run(cfg, game_dir))
    env = FrameSkip(env, n=cfg.get("frame_skip", 4))
    mode = cfg["reward"]
    if mode in ("game", "both"):
        env = ScoreScale(env)
    if mode in ("explore", "both"):
        scale = cfg.get("explore_scale", 1.0) * (1.0 if mode == "explore" else 0.1)
        env = ExploreBonus(env, scale=scale, patience=cfg.get("patience", 600),
                           game_weight=0.0 if mode == "explore" else 1.0)
    env = gym.wrappers.TimeLimit(env, max_episode_steps=cfg.get("max_steps", 4500))
    env = EpisodeLog(env, log_path, rank, step_offset)
    if run_dir and rank == 0:
        from .recorder import TrainingCamera, rec_options
        env = TrainingCamera(env, run_dir, rec_options(cfg), find(env, ButtonCombos),
                             step_offset, cfg.get("n_envs", 1))
    if cfg.get("radar"):
        from . import radar
        if radar.supported(cfg["game"]):  # mark enemies/items in the AI's view, from the game's memory
            env = radar.Radar(env, cfg["game"], cfg.get("vision", "gray84"))
    env = Eyes(env, cfg.get("vision", "gray84"))
    return env


def find(env, cls):
    """Dig a specific wrapper out of the stack."""
    while env is not None:
        if isinstance(env, cls):
            return env
        env = getattr(env, "env", None)
    return None
