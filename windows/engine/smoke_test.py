"""Checks the Windows engine wheel actually emulates: loads the bundled test game and plays it."""

import sys
import time

import numpy as np
import stable_retro as retro

print("stable-retro", retro.__version__.strip(), "from", retro.__file__)
game = "Airstriker-Genesis-v0"
env = retro.make(game, render_mode="rgb_array")
obs, info = env.reset(seed=0)
print("screen", obs.shape, obs.dtype)
t = time.time()
total, frames = 0.0, 600
for _ in range(frames):
    obs, rew, term, trunc, info = env.step(env.action_space.sample())
    total += rew
    if term or trunc:
        env.reset()
fps = frames / (time.time() - t)
audio = env.em.get_audio()
env.close()
print(f"played {frames} frames at {fps:.0f} fps, reward {total}, info {info}, audio samples {len(audio)}")
if obs.shape[-1] != 3 or not np.any(obs):
    sys.exit("screen is blank")
print("ENGINE OK")
