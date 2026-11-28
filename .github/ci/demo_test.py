"""Records ~60 s of scripted 'human' play on the bundled test game, then trains a run that
studies it first, and checks the AI learned to copy the recorded buttons."""

import json
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path.cwd()))
from gamelearner import demos, games  # noqa: E402
from gamelearner.train import make_config, new_run  # noqa: E402

GAME = "Airstriker-Genesis-v0"
demos.delete(GAME)
env = games.make_base_env(GAME, None)
buttons = list(env.unwrapped.buttons)
rec = demos.DemoRecorder(GAME, None, buttons)
obs, _ = env.reset()
for i in range(3600):
    held = {"RIGHT", "B"} if (i // 90) % 2 else {"LEFT"}    # weave and shoot
    mask = np.array([1 if b in held else 0 for b in buttons], np.int8)
    rec.add(obs, mask)
    obs, _, term, trunc, _ = env.step(mask)
    if term or trunc:
        obs, _ = env.reset()
        rec.new_attempt()
rec.flush()
env.close()
print("recorded:", demos.summary(GAME))

cfg = make_config(GAME, None, "auto", 2, 200, 1024)
cfg["learn_from_demos"] = True
cfg["brain"] = "large"  # also exercises the IMPALA network on Windows
cfg["vision"] = "color112"  # and the sharp colour eyes
run = new_run(GAME, cfg, "ci-demo")
r = subprocess.run([sys.executable, "learner.py", "train-run", str(run), "--steps", "1024"], capture_output=True, text=True)
print(r.stdout[-3000:], r.stderr[-3000:])
study = json.loads((run / "config.json").read_text()).get("demo_study")
print("study result:", study)
if r.returncode != 0 or not study or not study.get("used") or study["accuracy"] < study["baseline"] + 0.1:
    sys.exit("DEMO LEARNING FAILED")
print("DEMOS OK")
