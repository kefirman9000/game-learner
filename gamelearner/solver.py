"""Solver: find a way through a level by search, then use it to teach the AI.

The emulator plays out exactly the same way every time, so a level can be "solved" by search
instead of by learning: keep save states at every new point reached ("cells"), keep going back to
the most promising ones (furthest along, best score, least explored) and try random button
sequences from there. Points are only kept if Mario survives a moment after reaching them, so
cells right before an unavoidable death don't clutter the search. This is the idea behind the
"Go-Explore" and "Brute" research methods, which beat plain trial-and-error learning on
platformers by a wide margin.

What a solution is used for:
  * save points ("checkpoints") all along it, so practice can start past where the AI keeps
    dying instead of only before it (see checkpoints.py);
  * a recording, studied like your own play before practice starts (see demos.py).

Even if no full solution is found in the time given, the furthest point reached still gives
checkpoints. Solutions are kept in demos/<game>/solver_<level>.json and reused by later runs.
"""

from __future__ import annotations

import json
import math
import random
import time
import zlib
from pathlib import Path

import numpy as np

from . import demos, games, recipes

FRAME_SKIP = 4
CONFIRM = 12            # decisions (~0.8 s) Mario must survive after reaching a point to keep it
SOLVABLE = {"mario_world_progress", "mario_kart_laps"}   # recipes that know when a level is done


def supported(game: str) -> bool:
    gd = games.CUSTOM_DIR / game if games.is_custom(game) else None
    return recipes.recipe_for(game, gd) in SOLVABLE


def _game_dir(game):
    return games.CUSTOM_DIR / game if games.is_custom(game) else None


def _cell_size(game) -> float:
    unit = recipes.pace_unit(game, _game_dir(game)) or 1
    return unit / 4 if unit >= 8 else unit     # Mario World: every 32 pixels; Mario Kart: every checkpoint


class Level:
    """One level in the emulator, stepped by the AI's button choices with the game's reward recipe."""

    def __init__(self, game: str, state: str | None, combos: list[list[str]]):
        from .wrappers import ButtonCombos
        base = games.make_base_env(game, state)
        self.env = recipes.wrap(base, game, _game_dir(game))
        self.raw = base.unwrapped
        self.start = self.raw.initial_state
        self.masks = ButtonCombos(base, allow_start=False, combos=combos)._masks
        self.game = game

    def restore(self, state: bytes):
        """Back to a saved moment, frame-exact. (The environment's reset also plays one blank frame
        after loading; loading again undoes it, so a route found by jumping between save points
        plays out identically from the real start.)"""
        self.raw.initial_state = state
        obs, _ = self.env.reset()      # resets the recipe's bookkeeping (furthest point, etc.)
        self.raw.em.set_state(state)
        self.raw.data.update_ram()
        return obs

    def step(self, a: int):
        """One decision (4 frames). Returns obs, reward, outcome ('alive', 'dead', 'goal', 'stuck'), info."""
        total, info, obs, stuck = 0.0, {}, None, False
        for _ in range(FRAME_SKIP):
            obs, r, term, trunc, info = self.env.step(self.masks[a])
            total += float(r)
            if term:
                return obs, total, "goal" if info.get("goal") else "dead", info
            stuck = stuck or trunc   # the recipe's "no progress for a while": finish the decision anyway,
                                     # so replays stay frame-exact
        return obs, total, "stuck" if stuck else "alive", info

    def snapshot(self) -> bytes:
        return self.raw.em.get_state()

    def close(self):
        try:
            self.env.close()
        except Exception:
            pass


class LiveView:
    """Shows what the search is trying on the run's live view (the same place training shows the
    game, so it also appears in Go live): a few screens a second, plus a line saying how far it got.
    The search runs much faster than real time and keeps jumping back to save points, so it looks
    like a fast-forward of many attempts."""

    GAP = 0.12

    def __init__(self, run_dir: str | None, level: str):
        import re
        self.dir = Path(run_dir) if run_dir else None
        self.level = re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", level)   # YoshiIsland1 -> Yoshi Island 1
        self.last = 0.0

    def show(self, frame, furthest, tries, buttons, solved=False):
        if self.dir is None or time.time() - self.last < self.GAP:
            return
        self.last = time.time()
        try:
            from .recorder import _atomic_jpeg, _atomic_json
            _atomic_jpeg(str(self.dir / "live.jpg"), frame)
            note = (f"Solver found a route through {self.level}!" if solved else
                    f"Solver exploring {self.level} · furthest {furthest:,.0f} · try {tries:,}")
            _atomic_json(str(self.dir / "live.json"), {"score": round(furthest), "action": buttons,
                                                       "note": note, "solving": True, "t": time.time()})
        except Exception:
            self.dir = None   # never let the picture slow down or break the search


def search(game: str, state: str | None, combos: list[list[str]], seconds: float, seed: int = 0,
           max_decisions: int = 6000, live_dir: str | None = None) -> dict:
    """Search for a way to the goal. Returns {"solved", "actions", "progress", "tries"}."""
    rng = random.Random(seed)
    view = LiveView(live_dir, state or "the level")
    lv = Level(game, state, combos)
    # a person's habits: favour the choices that head the way the level goes, and hold each one a while
    prefer = recipes.OVERRIDES.get(game, {}).get("solver_prefer")
    bias = [3.0 if prefer and prefer in c else 1.0 for c in combos]
    moves = []
    for move in recipes.OVERRIDES.get(game, {}).get("solver_moves", []):
        try:
            moves.append([(combos.index(b), lo, hi) for b, lo, hi in move])
        except ValueError:
            pass   # a run with different controls: skip that move
    size = _cell_size(game)
    n = len(combos)
    lv.restore(lv.start)
    # cell: key -> [state(zlib), actions(bytes), score, progress, times chosen]
    cells = {(0, 0): [zlib.compress(lv.start, 1), b"", 0.0, float("-inf"), 0]}
    best_key = (0, 0)
    deadline = time.time() + seconds
    tries = 0
    solution = None
    try:
        while time.time() < deadline and solution is None:
            tries += 1
            keys = list(cells)
            pick = rng.random()
            if pick < 0.4:     # the frontier: the furthest few
                keys = sorted(keys, key=lambda k: cells[k][3])[-5:]
            elif pick < 0.6:   # the highest few near the frontier (climbing onto things; smaller = higher)
                far = cells[best_key][3]
                near = [k for k in keys if cells[k][3] >= far - 8 * size] or keys
                keys = sorted(near, key=lambda k: k[1])[:5]
            weights = [1 / math.sqrt(1 + cells[k][4]) for k in keys]
            key = rng.choices(keys, weights)[0]
            cell = cells[key]
            cell[4] += 1
            lv.restore(zlib.decompress(cell[0]))
            acts = bytearray(cell[1])
            score = cell[2]
            pending = []          # (decision index, key, state, actions, score, progress)
            length = rng.randint(20, 160)
            a, hold = 0, 0
            plan = []             # a scripted move being played out: [(choice, decisions), ...]
            outcome = "alive"
            for i in range(length):
                if hold <= 0 and plan:
                    a, hold = plan.pop(0)
                elif hold <= 0 and moves and rng.random() < 0.15:
                    plan = [(c, rng.randint(lo, hi)) for c, lo, hi in rng.choice(moves)]
                    plan = [p for p in plan if p[1] > 0]
                    a, hold = plan.pop(0)
                elif hold <= 0:
                    a = rng.choices(range(n), bias)[0]
                    # sometimes hold it much longer: run-ups for big running jumps (up to ~3 s)
                    hold = rng.randint(12, 45) if rng.random() < 0.15 else int(rng.expovariate(1 / 6)) + 1
                hold -= 1
                frame, r, outcome, info = lv.step(a)
                acts.append(a)
                score += r
                if live_dir:
                    far = cells[best_key][3]
                    view.show(frame, far if far > float("-inf") else 0, tries,
                              "+".join(combos[a]) or "nothing", solved=outcome == "goal")
                if outcome == "goal":
                    solution = bytes(acts)
                    break
                if outcome != "alive" or len(acts) >= max_decisions:
                    break
                p = info.get("progress")
                if p is None:
                    continue
                h = info.get("height")       # climbing counts as somewhere new too
                k = (int(p // size), int(h // 24) if h is not None else 0)
                old = cells.get(k)
                if old is None or score > old[2] + 1e-6 or (abs(score - old[2]) < 1e-6 and len(acts) < len(old[1])):
                    pending.append((i, k, lv.snapshot(), bytes(acts), score, float(p)))
            died_at = i if outcome == "dead" else None
            for (j, k, st, ac, sc, p) in pending:
                if died_at is not None and died_at - j < CONFIRM:
                    continue          # reached just before an unavoidable death: not worth keeping
                old = cells.get(k)
                if old is None or sc > old[2] + 1e-6 or (abs(sc - old[2]) < 1e-6 and len(ac) < len(old[1])):
                    cells[k] = [zlib.compress(st, 1), ac, sc, p, old[4] if old else 0]
                    if cells[k][3] > cells[best_key][3]:
                        best_key = k
    finally:
        lv.close()
    if solution is not None:
        return {"solved": True, "actions": list(solution), "progress": None, "tries": tries}
    best = cells[best_key]
    return {"solved": False, "actions": list(best[1]), "progress": best[3], "tries": tries}


def _search_worker(args):
    return search(*args)


# ------------------------------------------------------------------ using a solution

def replay(game: str, state: str | None, combos, actions: list[int], radar: bool = False) -> dict:
    """Play the actions from the real start; collect checkpoints and a recording."""
    from . import radar as radar_mod
    lv = Level(game, state, combos)
    obs = lv.restore(lv.start)
    spacing = recipes.pace_unit(game, _game_dir(game)) or 1     # one save point per ghost split
    frames, masks, marks, cps = [], [], [], []
    last_cp = float("-inf")
    outcome, prog = "alive", None
    use_radar = radar and radar_mod.supported(game)
    try:
        for a in actions:
            frames.append(_small(obs))
            masks.append(lv.masks[a])
            if use_radar:
                lv.raw.data.update_ram()
                marks.append(radar_mod.pack(radar_mod.boxes(game, lv.raw.data.memory)))
            obs, _, outcome, info = lv.step(a)
            p = info.get("progress")
            if p is not None:
                prog = p
                if outcome == "alive" and p >= last_cp + spacing:
                    last_cp = p
                    cps.append((float(p), zlib.compress(lv.snapshot(), 1)))
            if outcome == "stuck":     # the "no progress for a while" cut-off; the route continues
                outcome = "alive"
            if outcome != "alive":
                break
    finally:
        buttons = [b or "" for b in lv.raw.buttons]
        lv.close()
    # the last couple of save points before a death in a partial solution are traps; drop them
    if outcome == "dead":
        cps = cps[:-2]
    return {"outcome": outcome, "progress": prog, "checkpoints": cps, "frames": frames,
            "masks": masks, "marks": marks, "buttons": buttons}


def _small(frame):
    import cv2
    return cv2.resize(frame, (112, 112), interpolation=cv2.INTER_AREA)


def _solution_path(game: str, level: str) -> Path:
    return demos.game_dir(game) / f"solver_{level}.solution"


def _save_recording(game: str, level: str, rep: dict):
    """Write the solution as a recording part, in the same format as your own play."""
    d = demos.game_dir(game)
    d.mkdir(parents=True, exist_ok=True)
    name = f"solver_{level}"
    extra = {"marks": np.stack(rep["marks"])} if rep["marks"] and len(rep["marks"]) == len(rep["frames"]) else {}
    np.savez_compressed(d / (name + ".npz"), frames=np.stack(rep["frames"]), masks=np.stack(rep["masks"]),
                        starts=np.array([0], np.int32), **extra)
    (d / (name + ".json")).write_text(json.dumps({
        "game": game, "state": level, "buttons": rep["buttons"], "source": "solver",
        "decisions": len(rep["frames"]), "seconds": round(len(rep["frames"]) * FRAME_SKIP / 60, 1),
        "frame_skip": FRAME_SKIP, "format": demos.RECORD_FORMAT, "created": time.time()}))


def checkpoints_path(run: Path) -> Path:
    return run / "solver" / "checkpoints.bin"


def _load(run: Path) -> dict:
    import pickle
    p = checkpoints_path(run)
    try:
        d = pickle.loads(p.read_bytes()) if p.exists() else {}
    except Exception:
        d = {}
    return d if "cps" in d else {"cps": {}, "solved": [], "tried": []}


def load_checkpoints(run: Path | None) -> dict:
    """{level: [(progress, compressed state), ...]} found by the solver for this run."""
    return _load(run)["cps"] if run else {}


SEARCH_LEVELS = 4    # levels searched per training session (saved routes are reused for free)


def solve_run(run: Path, cfg: dict, log=print, status=None) -> dict:
    """Find routes for the run's level(s) before practice. Uses as many CPU workers as game copies."""
    import multiprocessing as mp
    import pickle

    game = cfg["game"]
    combos = recipes.combos_for_run(cfg, _game_dir(game))
    if cfg.get("campaign"):
        from .campaign import levels_for
        pairs = [(lv, lv) for lv in levels_for(game)]
    else:
        pairs = [(cfg.get("state"), "default")]
    data = _load(run)
    data["tried"] = []
    workers = max(1, int(cfg.get("n_envs", 4)))

    def saved_route(name):
        try:
            s = json.loads(_solution_path(game, name).read_text())
            return s if s.get("combos") == combos else None
        except (OSError, json.JSONDecodeError):
            return None

    # levels still needing a search this session: not solved for this run, no saved full route
    todo = [lv for lv, key in pairs if key not in data["solved"] and not (saved_route(lv or "start") or {}).get("solved")
            and (lv or "start") not in data["tried"]][:SEARCH_LEVELS]
    budget = float(cfg.get("solver_minutes", 10)) * 60 / max(1, len(todo))
    report = {}
    for level, key in pairs:
        name = level or "start"
        if key in data["solved"]:
            continue
        route = saved_route(name)
        if not (route and route.get("solved")):
            if level not in todo:
                continue
            if status:
                status(level=name)
            log(f"Solver: searching **{name}** for a way to the goal ({budget / 60:.0f} min, {workers} workers)...")
            # the first worker shows what it's trying on the run's live view
            jobs = [(game, level, combos, budget, seed, 6000, str(run) if seed == 0 else None)
                    for seed in range(workers)]
            with mp.get_context("spawn").Pool(workers) as pool:
                results = pool.map(_search_worker, jobs)
            wins = [r for r in results if r["solved"]]
            if wins:
                route = {"solved": True, "actions": min(wins, key=lambda r: len(r["actions"]))["actions"]}
            else:
                far = max(results, key=lambda r: r["progress"] if r["progress"] is not None else float("-inf"))
                old_far = (route or {}).get("progress")
                if route is None or (far["progress"] or 0) > (old_far or 0):
                    route = {"solved": False, "actions": far["actions"], "progress": far["progress"]}
            route.update(game=game, level=name, combos=combos)
            p = _solution_path(game, name)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(route))
            data["tried"].append(name)
        if not route.get("actions"):
            log(f"Solver: no progress found on {name}.")
            continue
        rep = replay(game, level, combos, route["actions"], radar=bool(cfg.get("radar")))
        data["cps"][key] = rep["checkpoints"]
        seconds = len(rep["frames"]) * FRAME_SKIP / 60
        if rep["outcome"] == "goal":
            data["solved"].append(key)
            _save_recording(game, name, rep)
            log(f"Solver: **found a route through {name}** ({seconds:.0f} s of game time). Practice can now start "
                f"from {len(rep['checkpoints'])} save points along it, and it studies the route first.")
        else:
            log(f"Solver: no full route through {name} yet; got {rep['progress']:g} along. Practice can start "
                f"from {len(rep['checkpoints'])} save points up to there.")
        report[name] = {"solved": rep["outcome"] == "goal", "checkpoints": len(rep["checkpoints"]),
                        "seconds": round(seconds, 1)}
    p = checkpoints_path(run)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(pickle.dumps(data))
    return report
