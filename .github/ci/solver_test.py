"""The solver against the real Windows emulator: a route found by jumping between save states
must replay frame-exactly from the real start, and its save points must load into training.

The bundled test game has no levels, so this gives it a stand-in goal: survive 50 seconds.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
import gymnasium as gym  # noqa: E402

from gamelearner import recipes, solver  # noqa: E402

GAME = "Airstriker-Genesis-v0"


class Survive(gym.Wrapper):
    PACE_UNIT = 60

    def reset(self, **kw):
        obs, info = self.env.reset(**kw)
        self.t = 0
        return obs, info

    def step(self, action):
        obs, r, term, trunc, info = self.env.step(action)
        self.t += 1
        # progress = frames survived since the real start (the offset carries it across save-state jumps)
        info = dict(info, progress=self.t + getattr(self.env.unwrapped, "_ci_offset", 0))
        if info["progress"] >= 3000 and not term:
            term, info["goal"] = True, True
        return obs, r, term, False, info


recipes.RECIPES["ci_survive"] = Survive
recipes.OVERRIDES[GAME] = {"recipe": "ci_survive"}
solver.SOLVABLE.add("ci_survive")

# progress has to survive save/load jumps: keep it in the emulator-independent offset
orig_restore = solver.Level.restore
progress_of = {}


def restore(self, state):
    obs = orig_restore(self, state)
    self.raw._ci_offset = progress_of.get(hash(state), 0)
    return obs


def snapshot(self):
    st = self.raw.em.get_state()
    progress_of[hash(st)] = self.env.t + getattr(self.raw, "_ci_offset", 0)
    return st


solver.Level.restore = restore
solver.Level.snapshot = snapshot

assert solver.supported(GAME)
from gamelearner.wrappers import button_combos  # noqa: E402
from gamelearner import games  # noqa: E402
env = games.make_base_env(GAME, None)
combos = button_combos(env.unwrapped.buttons, False)
env.close()

t = time.time()
r = solver.search(GAME, None, combos, 240, seed=0)
print(f"search: solved={r['solved']} progress={r['progress']} decisions={len(r['actions'])} "
      f"tries={r['tries']} in {time.time() - t:.0f}s", flush=True)
if not r["actions"]:
    sys.exit("SOLVER FOUND NOTHING")
rep = solver.replay(GAME, None, combos, r["actions"])
print(f"replay: outcome={rep['outcome']} progress={rep['progress']} frames={len(rep['frames'])} "
      f"checkpoints={len(rep['checkpoints'])}", flush=True)
# frame-exact: replaying the route from the start must not die where the search survived
if rep["outcome"] == "dead":
    sys.exit("SOLVER ROUTE DOES NOT REPLAY (emulator not frame-exact across save states)")
if r["solved"] and rep["outcome"] != "goal":
    sys.exit("SOLVED ROUTE DID NOT REACH THE GOAL ON REPLAY")
if not r["solved"] and (rep["progress"] or 0) < (r["progress"] or 0) - 4:
    sys.exit("SOLVER ROUTE FELL SHORT ON REPLAY")

# the route's save points load into the practice wrapper
from gamelearner.checkpoints import Checkpoints  # noqa: E402
base = recipes.wrap(games.make_base_env(GAME, None), GAME, None)
cp = Checkpoints(base, {"default": rep["checkpoints"]})
n = len(cp.saved.get("default", []))
starts = 0
for _ in range(20):
    cp.reset()
    starts += cp.from_checkpoint
    for _ in range(5):
        cp.step(base.action_space.sample())
base.close()
print(f"checkpoints kept: {n}, attempts started from one: {starts}/20")
if rep["checkpoints"] and (n == 0 or starts == 0):
    sys.exit("SOLVER CHECKPOINTS NOT USED")
print("SOLVER OK")
