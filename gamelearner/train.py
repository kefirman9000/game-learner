"""Training (PPO, a standard deep-RL algorithm), milestone recording and the AI player."""

from __future__ import annotations

import csv
import gc
import json
import random
import os
import time
import traceback
from pathlib import Path

import numpy as np

from . import games, media
from .recorder import ClipWriter, rec_options

RUNS_DIR = games.PROJECT_DIR / "runs"

STAT_KEYS = ["train/entropy_loss", "train/value_loss", "train/policy_gradient_loss",
             "train/approx_kl", "train/clip_fraction", "train/explained_variance",
             "train/learning_rate"]


# ------------------------------------------------------------------ run folders

def list_runs() -> list[Path]:
    if not RUNS_DIR.exists():
        return []
    return sorted((p for p in RUNS_DIR.iterdir() if (p / "config.json").exists()),
                  key=lambda p: p.stat().st_mtime)


def latest_run(game_query: str | None = None) -> Path:
    runs = list_runs()
    if game_query:
        q = games._norm(game_query)
        runs = [p for p in runs if q in games._norm(p.name)]
    if not runs:
        raise games.UserError("No training runs found yet.")
    return runs[-1]


def resolve_run(name: str | None) -> Path:
    if not name:
        return latest_run()
    p = Path(name)
    if (p / "config.json").exists():
        return p
    if (RUNS_DIR / name / "config.json").exists():
        return RUNS_DIR / name
    return latest_run(name)


def pick_model(run: Path, which: str = "best") -> Path:
    models = run / "models"
    if (models / f"{which}.zip").exists():
        return models / f"{which}.zip"
    for cand in ["best", "final", "latest"]:
        p = models / f"{cand}.zip"
        if p.exists():
            return p
    snaps = sorted(models.glob("step_*.zip"))
    if snaps:
        return snaps[-1]
    raise games.UserError(f"No saved model in {models}")


def new_run(game: str, cfg: dict, name: str | None = None) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    run = RUNS_DIR / f"{name or game}_{stamp}"
    for sub in ("models", "videos", "clips", "logs"):
        (run / sub).mkdir(parents=True, exist_ok=True)
    (run / "config.json").write_text(json.dumps(cfg, indent=2))
    return run


def make_config(game_query, state=None, reward="auto", n_envs=8, max_steps=4500,
                target_steps=5_000_000, rec=None) -> dict:
    game = games.resolve_game(game_query)
    if reward == "auto":
        reward = "game" if games.has_score_reward(game) else "explore"
    return {
        "game": game,
        "state": state or None,
        "reward": reward,
        # custom games without a start point begin at power-on, so the AI needs START for menus
        "allow_start": (games.is_custom(game) and not state and not games.builtin_states(game)) or reward == "explore",
        "frame_skip": 4,
        "max_steps": max_steps,
        "patience": 600,
        "explore_scale": 1.0,
        "n_envs": n_envs,
        "target_steps": target_steps,
        "trained_steps": 0,
        "rec": rec_options({"rec": rec or {}}),
        # the controls it chooses from, saved with the run so later changes never break it
        "combos": _game_combos(game),
    }


def _game_combos(game: str):
    from . import recipes
    return recipes.combos(game, games.CUSTOM_DIR / game if games.is_custom(game) else None)


def write_status(run: Path, **kw):
    path = run / "status.json"
    cur = {}
    if path.exists():
        try:
            cur = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            cur = {}
    cur.update(kw, updated=time.time())
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur))
    media.replace_file(tmp, path)


# ------------------------------------------------------------------ the AI player

class AgentPlayer:
    """Runs a trained model on one copy of the game, frame by frame.

    Used for milestone recordings during training and for the Watch screen.
    """

    def __init__(self, cfg: dict, model):
        from stable_baselines3.common.vec_env import DummyVecEnv, VecFrameStack, VecTransposeImage
        from .wrappers import ButtonCombos, FrameTap, build_env, find
        self.cfg, self.model = cfg, model
        self.base = DummyVecEnv([lambda: build_env(dict(cfg), 0, None)])
        self.venv = VecTransposeImage(VecFrameStack(self.base, n_stack=4))
        inner = self.base.envs[0]
        self.tap, self.combos = find(inner, FrameTap), find(inner, ButtonCombos)
        self.tap.keep_every = 2  # 60fps emulator -> 30fps video
        self.tap.recording = True
        self.tap.audio_on = True
        self.last_audio = None
        try:
            self.fps = float(self.base.envs[0].unwrapped.em.get_screen_rate()) / 2
        except Exception:
            self.fps = 30.0
        self.obs = self.venv.reset()
        self.score, self.screens, self.decisions = 0.0, 0, 0

    def probs(self):
        try:
            import torch
            with torch.no_grad():
                t = self.model.policy.obs_to_tensor(self.obs)[0]
                p = self.model.policy.get_distribution(t).distribution.probs[0].cpu().numpy()
        except Exception:
            return None  # the thinking panel is a nice-to-have; never break playback over it
        order = np.argsort(p)[::-1][:5]
        return [(self.combos.describe(i), float(p[i])) for i in order]

    def vision(self):
        """The newest frame the AI sees (gray: HxW, colour: HxWx3)."""
        if self.cfg.get("vision") == "color112":
            return np.ascontiguousarray(np.transpose(self.obs[0, -3:], (1, 2, 0)), dtype=np.uint8)
        return np.asarray(self.obs[0, -1], dtype=np.uint8)

    def step(self, deterministic=False, want_probs=True):
        """One decision. Returns (frames, info, done)."""
        probs = self.probs() if want_probs else None
        vision = self.vision()
        if deterministic == "mostly":  # smartest: its top choice, with a rare other move so it can't get stuck
            deterministic = random.random() > 0.05
        action, _ = self.model.predict(self.obs, deterministic=bool(deterministic))
        self.tap.frames = []
        self.obs, _, dones, infos = self.venv.step(action)
        self.last_audio = self.tap.take_audio()
        info = infos[0]
        self.decisions += 1
        self.score += info.get("raw_reward", 0.0)
        self.screens += info.get("new_screen", 0)
        frame_info = {"score": round(self.score, 2), "action": self.combos.describe(action[0]),
                      "probs": probs}
        if info.get("level"):
            frame_info["level"] = info["level"]
        if self.cfg["reward"] != "game":
            frame_info["screens"] = self.screens
        frames = list(self.tap.frames) or [self.tap.latest]
        return frames, frame_info, vision, bool(dones[0])

    def latest(self):
        return self.tap.latest

    def close(self):
        try:
            self.venv.close()
        finally:
            del self.venv, self.base, self.tap
            gc.collect()  # free the emulator so the next one can start


def record_attempt(cfg, model, run: Path, name: str, meta: dict, label: str,
                   max_seconds: int = 60, deterministic=False):
    """Play one full attempt and save it as a clip. Returns (score, preview path, info)."""
    rec = cfg.get("rec") or rec_options(cfg)
    player = AgentPlayer(cfg, model)
    writer = ClipWriter(str(run), name, meta, rec, fps=player.fps)
    max_frames = max_seconds * 30
    try:
        while True:
            filming = len(writer) < max_frames
            frames, info, vision, done = player.step(deterministic, want_probs=filming)
            info["label"] = label
            if filming:
                for f in frames:
                    writer.add(f, info, vision)
                writer.add_audio(player.last_audio, player.tap.audio_rate)
            if done or player.decisions > cfg.get("max_steps", 4500) + 10:
                break
        writer.meta["score"] = player.score
        writer.meta["screens"] = player.screens
        path = writer.save()
        return player.score, path, {"screens": player.screens, "decisions": player.decisions}
    finally:
        player.close()


# ------------------------------------------------------------------ training

def train_run(run: Path, extra_steps: int | None = None):
    """Train (or continue training) the run in `run`. Blocking. Ctrl+C or STOP file ends it."""
    try:
        return _train(run, extra_steps)
    except Exception as e:
        write_status(run, state="error", error=f"{type(e).__name__}: {e}",
                     trace=traceback.format_exc()[-3000:])
        raise


def _study_recordings(run: Path, cfg: dict, model):
    """Before practising, copy the player's recordings for this game (see demos.py)."""
    import json as _json
    from . import demos
    from .wrappers import button_combos
    # your play if asked for, plus the solver's routes (solver.py) if it found any
    parts = "*" if cfg.get("learn_from_demos") else "solver_*"
    metas = sorted(demos.game_dir(cfg["game"]).glob(parts + ".json"))
    if not metas:
        return
    buttons = _json.loads(metas[0].read_text())["buttons"]
    from . import games, recipes
    combos = recipes.combos_for_run(cfg, games.CUSTOM_DIR / cfg["game"] if games.is_custom(cfg["game"]) else None) \
        or button_combos(buttons, cfg["allow_start"])
    write_status(run, state="studying")

    def log(msg):
        print(msg, flush=True)
        media.journal(run, msg)
    try:
        result = demos.pretrain(model, cfg["game"], combos, log=log, vision=cfg.get("vision", "gray84"),
                                radar=bool(cfg.get("radar")), parts=parts)
    except Exception as e:  # never lose the run over this; it just starts from scratch
        log(f"Couldn't learn from your recordings ({e}); starting from scratch instead.")
        return
    if result:
        cfg["demo_study"] = result
        (run / "config.json").write_text(_json.dumps(cfg, indent=2))


LR_START = 2.5e-4


def schedule(frac: float, tuning: int = 2) -> tuple[float, float]:
    """(learning rate, how much to experiment) after `frac` of the planned training (0..1).
    Learning rate eases from 2.5e-4 down to 2.5e-5; experimenting from 0.02 to 0.005 over the
    first 60% (older runs start from their original 0.01)."""
    lr = LR_START * (1 - 0.9 * frac)
    start = 0.02 if tuning >= 2 else 0.01
    ent = start - (start - 0.005) * min(1.0, frac / 0.6)
    return lr, ent


def _train(run: Path, extra_steps: int | None):
    import torch
    from stable_baselines3 import PPO
    from stable_baselines3.common.callbacks import BaseCallback
    from stable_baselines3.common.vec_env import SubprocVecEnv, VecFrameStack, VecTransposeImage
    from .wrappers import build_env

    cfg = json.loads((run / "config.json").read_text())
    cfg["rec"] = rec_options(cfg)
    rec = cfg["rec"]
    game, n_envs = cfg["game"], cfg["n_envs"]
    done_before = cfg.get("trained_steps", 0)
    to_do = extra_steps or max(0, cfg.get("target_steps", 5_000_000) - done_before) or 1_000_000
    target_total = done_before + to_do
    stop_file = run / "STOP"
    if stop_file.exists():
        stop_file.unlink()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    write_status(run, state="starting", game=game, device=device, steps=done_before,
                 target=target_total, pid=os.getpid(), error=None)
    if not done_before:
        media.journal(run, f"Started learning **{game}** (reward: {cfg['reward']}"
                           f"{', start state: ' + cfg['state'] if cfg.get('state') else ''}).")
    else:
        media.journal(run, f"Resumed at {media.human_steps(done_before)} steps.")
    print(f"Training {game} on {device} with {n_envs} game copies -> {run}", flush=True)

    if cfg.get("solver"):  # find a route through the level(s) first (solver.py); reused on resume
        from . import solver

        def slog(msg):
            print(msg, flush=True)
            media.journal(run, msg)
        try:
            write_status(run, state="solving", level=None)
            cfg["solver_report"] = {**cfg.get("solver_report", {}),
                                    **solver.solve_run(run, cfg, slog, lambda **kw: write_status(run, state="solving", **kw))}
            (run / "config.json").write_text(json.dumps(cfg, indent=2))
        except Exception as e:  # never lose the run over this; it practises without a route
            slog(f"The solver couldn't run ({type(e).__name__}: {e}); practising without it.")

    def thunk(rank):
        def make():
            return build_env(cfg, rank, str(run / "logs" / f"episodes_env{rank}.csv"),
                             done_before // n_envs, str(run))
        return make

    # The emulator allows one game per process, so each copy gets its own process.
    venv = VecTransposeImage(VecFrameStack(SubprocVecEnv([thunk(i) for i in range(n_envs)]), n_stack=4))
    latest = run / "models" / "latest.zip"
    if done_before and latest.exists():
        model = PPO.load(latest, env=venv, device=device)
    else:
        from .brains import policy_kwargs
        # tuning v2: longer stretches of play per update and bigger batches (steadier learning)
        cfg["tuning"] = 2
        model = PPO("CnnPolicy", venv, device=device, verbose=0, policy_kwargs=policy_kwargs(cfg.get("brain", "standard")),
                    n_steps=256, batch_size=512, n_epochs=4, learning_rate=LR_START,
                    clip_range=0.1, ent_coef=0.02, vf_coef=0.5, gamma=0.99, gae_lambda=0.95,
                    tensorboard_log=str(run / "tensorboard"))
        if cfg.get("learn_from_demos") or cfg.get("solver"):
            _study_recordings(run, cfg, model)

    def save_latest():
        """A brain Watch / Go live can use, written atomically so a reader never sees half a file."""
        tmp = run / "models" / "latest.saving.zip"
        model.save(tmp)
        media.replace_file(tmp, run / "models" / "latest.zip")

    # right away, so a brand-new run can already be watched or streamed (it plays randomly at first)
    save_latest()

    stats_path = run / "logs" / "train_stats.csv"
    if not stats_path.exists():
        with open(stats_path, "w", newline="") as f:
            csv.writer(f).writerow(["time", "steps", "steps_per_sec"] + [k.split("/")[1] for k in STAT_KEYS])

    class Brain(BaseCallback):
        def __init__(self):
            super().__init__()
            every = max(10_000, int(rec["every"]))
            self.every = every
            self.next_at = (done_before // every + 1) * every
            self.best = float(cfg.get("best_score", "-inf"))
            self.t0 = time.time()
            self.last_status = 0.0
            self.last_snap = -1
            self.last_save = time.time()
            self.stopped = False

        def total(self):
            return done_before + self.num_timesteps

        def _on_step(self):
            total = self.total()
            now = time.time()
            if now - self.last_status > 2:
                self.last_status = now
                rate = self.num_timesteps / max(1e-6, now - self.t0)
                write_status(run, state="running", steps=total, target=target_total,
                             steps_per_sec=round(rate, 1),
                             eta_sec=int((target_total - total) / rate) if rate > 0 else None,
                             elapsed_sec=int(now - self.t0), best=self.best if self.best > -1e300 else None)
            if stop_file.exists():
                self.stopped = True
                write_status(run, state="stopping")
                return False
            if now - self.last_save > 300:  # fresh brain for Watch / Go live every 5 minutes
                self.last_save = now
                save_latest()
            if rec.get("milestones") and total >= self.next_at:
                self.next_at += self.every
                self.snapshot(total)
            return True

        def _on_rollout_start(self):
            # experiment a lot early, then settle on what works; learn in smaller steps as it improves
            frac = min(1.0, self.total() / max(1, cfg.get("target_steps", target_total)))
            lr, ent = schedule(frac, cfg.get("tuning", 1))
            self.model.lr_schedule = lambda _: lr
            self.model.ent_coef = ent

        def _on_rollout_end(self):
            vals = self.model.logger.name_to_value
            if not any(k in vals for k in STAT_KEYS):
                return
            rate = self.num_timesteps / max(1e-6, time.time() - self.t0)
            with open(stats_path, "a", newline="") as f:
                csv.writer(f).writerow([f"{time.time():.0f}", self.total(), f"{rate:.1f}"] +
                                       [f"{vals.get(k, float('nan')):.6g}" for k in STAT_KEYS])
            # a "dead" brain predicts the same thing for every screen and can't learn: say so once
            ev, clip = vals.get("train/explained_variance"), vals.get("train/clip_fraction")
            if ev is not None and clip is not None and abs(ev) < 1e-4 and clip < 0.001:
                self.flat_updates = getattr(self, "flat_updates", 0) + 1
            else:
                self.flat_updates = 0
            if getattr(self, "flat_updates", 0) == 100 and not getattr(self, "warned_dead", False):
                self.warned_dead = True
                media.journal(run, "**Warning:** the AI's brain has stopped reacting to the screen (its predictions "
                                   "are identical for everything), so it can't learn. Start a new run.")

        def snapshot(self, total):
            if total == self.last_snap:
                return
            self.last_snap = total
            write_status(run, state="recording", steps=total)
            self.model.save(run / "models" / f"step_{total:09d}.zip")
            self.model.save(run / "models" / "latest.zip")
            name = f"step_{total:09d}"
            score, path, info = record_attempt(
                cfg, self.model, run, name,
                {"kind": "milestone", "steps": total,
                 "title": f"After {media.human_steps(total)} steps"},
                label=f"after {media.human_steps(total)} steps",
                max_seconds=int(rec.get("clip_seconds", 60)))
            msg = f"{media.human_steps(total)} steps: scored {score:g}"
            if cfg["reward"] != "game":
                msg += f", found {info['screens']} new screens"
            if score > self.best:
                self.best = score
                cfg["best_score"] = score
                self.model.save(run / "models" / "best.zip")
                msg += "  **(new best)**"
            media.journal(run, msg)
            cfg["trained_steps"] = total
            (run / "config.json").write_text(json.dumps(cfg, indent=2))
            media.plot_progress(str(run), cfg["reward"] != "game", n_envs)
            write_status(run, state="running", best=self.best)

    cb = Brain()
    try:
        model.learn(total_timesteps=to_do, callback=cb, reset_num_timesteps=True, progress_bar=False)
    except KeyboardInterrupt:
        print("\nStopping - saving what it has learned so far...", flush=True)
    total = cb.total()
    write_status(run, state="saving", steps=total)
    model.save(run / "models" / "final.zip")
    model.save(run / "models" / "latest.zip")
    venv.close()
    cfg["trained_steps"] = total
    (run / "config.json").write_text(json.dumps(cfg, indent=2))
    if rec.get("milestones"):
        cb.snapshot(total)
    media.plot_progress(str(run), cfg["reward"] != "game", n_envs)
    media.build_reel(str(run))
    media.journal(run, f"{'Stopped' if cb.stopped else 'Finished'} at {media.human_steps(total)} steps."
                       f" Best score {cb.best:g}.")
    write_status(run, state="finished", steps=total, best=cb.best if cb.best > -1e300 else None)
    print(f"Done. Everything is in {run}", flush=True)
    return run


def train(game_query, steps, n_envs, state, reward, record_every, max_steps,
          resume=None, show=False, name=None):
    """Command-line entry point."""
    if resume:
        run = resolve_run(resume)
        return train_run(run, extra_steps=steps)
    cfg = make_config(game_query, state, reward, n_envs, max_steps, steps,
                      {"every": record_every})
    run = new_run(cfg["game"], cfg, name)
    return train_run(run)
