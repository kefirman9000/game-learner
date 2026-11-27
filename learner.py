#!/usr/bin/env python3
"""Game Learner - an AI that teaches itself to play console games and records it.

Quick start:
    python learner.py check                      # is everything installed?
    python learner.py add ~/roms                 # add your ROM files
    python learner.py list                       # what's ready to play
    python learner.py train "<game name>"        # learn (Ctrl+C to stop any time)
    python learner.py gui                        # or do all of it in the app
    python learner.py reel                       # rebuild the highlight video
"""

import argparse
import multiprocessing as mp
import os
import sys

os.environ.setdefault("PYTHONUTF8", "1")  # game-copy processes read/write files as UTF-8 on Windows too


def cmd_check(_):
    ok = True
    print(f"Python {sys.version.split()[0]}")
    if sys.version_info < (3, 11):
        print("  !! stable-retro needs Python 3.11 or newer")
        ok = False
    for mod, pip in [("stable_retro", "stable-retro"), ("stable_baselines3", "stable-baselines3"),
                     ("torch", "torch"), ("gymnasium", "gymnasium"), ("cv2", "opencv-python"),
                     ("imageio", "imageio[ffmpeg]"), ("matplotlib", "matplotlib")]:
        try:
            m = __import__(mod)
            print(f"  ok  {pip} {getattr(m, '__version__', '')}".rstrip())
        except ImportError:
            if mod == "stable_retro":
                try:
                    __import__("retro")
                    print("  ok  stable-retro (imported as 'retro')")
                    continue
                except ImportError:
                    pass
            print(f"  --  {pip} missing  ->  pip install {pip}")
            ok = False
    try:
        import torch
        if torch.cuda.is_available():
            print(f"  GPU: {torch.cuda.get_device_name(0)} (training will be much faster)")
        else:
            print("  GPU: none found - training runs on the CPU (works, just slower)")
    except ImportError:
        pass
    if ok:
        from gamelearner import games
        n = len(games.installed_games())
        print(f"\nAll set. {n} game(s) ready." + ("" if n else "  Add ROMs with:  python learner.py add <folder>"))


def cmd_add(a):
    from gamelearner import games
    added = games.add_roms(a.path, a.system, a.name)
    if added:
        print(f"\nAdded {len(added)}. Next:  python learner.py train \"{added[0]}\"")


def cmd_list(a):
    from gamelearner import games
    ready = games.installed_games()
    if a.all:
        pool = games.known_games()
        if a.filter:
            pool = [g for g in pool if a.filter.lower() in g.lower()]
        print("\n".join(pool))
        print(f"\n{len(pool)} games stable-retro knows (you need the matching ROM to play one).")
        return
    if a.filter:
        ready = [g for g in ready if a.filter.lower() in g.lower()]
    if not ready:
        print("No games ready yet. Add ROMs with:  python learner.py add <folder or file>")
        return
    print(f"{'GAME':48} {'AI LEARNS FROM':18} START STATES")
    for g in ready:
        src = "in-game score" if games.has_score_reward(g) else "exploring"
        states = games.builtin_states(g) + [s + "*" for s in games.user_states(g)]
        st = ", ".join(states[:4]) + (f" (+{len(states) - 4})" if len(states) > 4 else "")
        print(f"{g:48} {src:18} {st or 'power-on'}")
    if any(games.user_states(g) for g in ready):
        print("\n* = a state you saved with  python learner.py play")


def cmd_play(a):
    from gamelearner.play import play
    play(a.game, a.state, a.save_as)


def cmd_train(a):
    from gamelearner.train import train
    if not a.game and not a.resume:
        sys.exit("Say which game to train on, e.g.  python learner.py train \"<game name>\"")
    train(a.game, a.steps, a.envs, a.state, a.reward, a.record_every, a.max_steps,
          resume=a.resume, show=a.show, name=a.name)


def cmd_watch(a):
    """Record the AI playing (the app's Watch screen shows it live)."""
    import json, time
    from stable_baselines3 import PPO
    from gamelearner.train import pick_model, record_attempt, resolve_run
    run = resolve_run(a.run)
    cfg = json.loads((run / "config.json").read_text())
    path = pick_model(run, a.model)
    model = PPO.load(path, device="cpu")
    for ep in range(a.episodes):
        name = f"watch_{time.strftime('%Y%m%d-%H%M%S')}"
        score, video, info = record_attempt(cfg, model, run, name,
                                            {"kind": "watch", "title": f"{path.stem} brain"},
                                            f"{path.stem} brain", 600, a.deterministic)
        print(f"attempt {ep + 1}: score {score:g}  ->  {video}")


def cmd_gui(a):
    from gamelearner.server import serve
    serve(a.port, not a.no_browser)


def cmd_train_run(a):
    from pathlib import Path
    from gamelearner.train import train_run
    train_run(Path(a.run), a.steps)


def cmd_reel(a):
    import json
    from gamelearner import media
    from gamelearner.train import resolve_run
    run = resolve_run(a.run)
    cfg = json.loads((run / "config.json").read_text())
    media.plot_progress(str(run), cfg["reward"] != "game", cfg["n_envs"])
    out = media.build_reel(str(run), a.seconds)
    print(f"Saved {out}" if out else "No milestone videos in that run yet.")


def main():
    p = argparse.ArgumentParser(description="An AI that learns to play console games and records itself.")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check", help="check that everything is installed").set_defaults(fn=cmd_check)

    s = sub.add_parser("add", help="add ROM files (a file, a folder, or a .zip)")
    s.add_argument("path")
    s.add_argument("--system", help="force the console, e.g. GbAdvance, Snes, Genesis, Nes, GameBoy")
    s.add_argument("--name", help="name for a custom game (default: from the file name)")
    s.set_defaults(fn=cmd_add)

    s = sub.add_parser("list", help="list games that are ready")
    s.add_argument("filter", nargs="?", help="e.g. snes, or part of a game name")
    s.add_argument("--all", action="store_true", help="every game stable-retro supports, ROM or not")
    s.set_defaults(fn=cmd_list)

    s = sub.add_parser("play", help="play yourself and save a start point for the AI")
    s.add_argument("game")
    s.add_argument("--state", help="start from this save state")
    s.add_argument("--save-as", default="start", help="name for states you save with P")
    s.set_defaults(fn=cmd_play)

    s = sub.add_parser("train", help="let the AI learn a game")
    s.add_argument("game", nargs="?", help="game name; partial names are fine")
    s.add_argument("--steps", type=int, default=5_000_000,
                   help="how many decisions to train for (default 5M; Ctrl+C stops early safely)")
    s.add_argument("--envs", type=int, default=8, help="game copies played in parallel (default 8)")
    s.add_argument("--state", help="start state: built-in name, one you saved, or a .state path")
    s.add_argument("--reward", choices=["auto", "game", "explore", "both"], default="auto",
                   help="what the AI tries to maximise (auto: score if known, else exploring)")
    s.add_argument("--record-every", type=int, default=250_000,
                   help="record a milestone video every N steps (default 250K)")
    s.add_argument("--max-steps", type=int, default=4500,
                   help="longest attempt, in decisions (4 frames each; default 4500 = 5 min)")
    s.add_argument("--resume", metavar="RUN", help="continue an earlier run (folder name or game)")
    s.add_argument("--show", action="store_true", help="show milestone episodes live in a window")
    s.add_argument("--name", help="name for the run folder")
    s.set_defaults(fn=cmd_train)

    s = sub.add_parser("gui", help="open the Game Learner app")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--no-browser", action="store_true")
    s.set_defaults(fn=cmd_gui)

    s = sub.add_parser("train-run", help=argparse.SUPPRESS)
    s.add_argument("run")
    s.add_argument("--steps", type=int)
    s.set_defaults(fn=cmd_train_run)

    s = sub.add_parser("watch", help="record a trained AI playing")
    s.add_argument("run", nargs="?", help="run folder or game name (default: latest run)")
    s.add_argument("--model", default="best", help="best, final, latest, or step_000250000")
    s.add_argument("--episodes", type=int, default=3)
    s.add_argument("--deterministic", action="store_true", help="always take the top choice")
    s.set_defaults(fn=cmd_watch)

    s = sub.add_parser("reel", help="rebuild the chart and highlight reel for a run")
    s.add_argument("run", nargs="?")
    s.add_argument("--seconds", type=int, default=15, help="seconds taken from each milestone")
    s.set_defaults(fn=cmd_reel)

    a = p.parse_args()
    from gamelearner.games import UserError
    try:
        a.fn(a)
    except UserError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    mp.freeze_support()
    main()
