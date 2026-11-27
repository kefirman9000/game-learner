"""Run by the installer: confirms every library imports and the emulator engine plays a game."""

import importlib
import sys

ok = True
for mod in ("stable_retro", "stable_baselines3", "torch", "cv2", "flask", "imageio_ffmpeg", "matplotlib", "psutil", "win32com.client"):
    try:
        importlib.import_module(mod)
        print(f"      ok  {mod}")
    except Exception as e:  # noqa: BLE001 - show the user anything that failed
        print(f"      !!  {mod}: {e}")
        ok = False

if ok:
    try:
        import stable_retro as retro
        env = retro.make("Airstriker-Genesis-v0", render_mode="rgb_array")
        env.reset()
        for _ in range(60):
            env.step(env.action_space.sample())
        env.close()
        print("      ok  emulator engine plays games")
    except Exception as e:  # noqa: BLE001
        print(f"      !!  emulator engine: {e}")
        ok = False
    import torch
    print("      GPU:", torch.cuda.get_device_name(0) if torch.cuda.is_available() else "none (CPU training)")

sys.exit(0 if ok else 1)
