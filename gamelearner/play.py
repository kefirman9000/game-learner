"""Play a game yourself with the keyboard and save a starting point for the AI.

Why: custom games (e.g. GBA) start at the power-on screen. Get past the
menus yourself, press P, and the AI can start every attempt from there.
"""

from __future__ import annotations

import time

import cv2
import numpy as np

from . import games, media

KEYS = {
    "w": "UP", "s": "DOWN", "a": "LEFT", "d": "RIGHT",
    "j": "A", "k": "B", "u": "X", "i": "Y", "q": "L", "e": "R",
    "\r": "START", "\n": "START", " ": "SELECT", "c": "C", "z": "Z",
}
HOLD_FRAMES = 8  # a key press holds the button this many frames (keyboard repeat keeps it held)

HELP = """Controls (click the game window first):
  W A S D  = D-pad         J = A    K = B    U = X    I = Y
  Q / E    = L / R         Enter = Start     Space = Select
  P        = save this moment as a start state for the AI
  R        = restart       Esc = quit"""


def _resolve_button(name, buttons):
    if name in buttons:
        return name
    alias = {"UP": "DPAD_UP", "DOWN": "DPAD_DOWN", "LEFT": "DPAD_LEFT", "RIGHT": "DPAD_RIGHT",
             "A": "BUTTON", "SELECT": "MODE"}.get(name)
    return alias if alias in buttons else None


def play(game_query: str, state: str | None, save_as: str):
    game = games.resolve_game(game_query)
    env = games.make_base_env(game, state)
    raw = env.unwrapped
    buttons = list(raw.buttons)
    obs, _ = env.reset()
    hold = np.zeros(len(buttons), dtype=int)
    win = f"You are playing {game}"
    cv2.namedWindow(win, cv2.WINDOW_NORMAL)
    print(HELP)
    saved = 0
    flash = ""
    flash_until = 0.0
    try:
        while True:
            t = time.time()
            key = cv2.waitKey(1)
            if key != -1:
                ch = chr(key & 0xFF).lower()
                if key & 0xFF == 27:
                    break
                if ch == "p":
                    name = save_as if saved == 0 else f"{save_as}{saved + 1}"
                    p = games.save_state(game, name, raw.em.get_state())
                    saved += 1
                    flash, flash_until = f"saved state '{name}'", time.time() + 2
                    print(f"Saved {p}\n  Train from here with:  python learner.py train \"{game}\" --state {name}")
                elif ch == "r":
                    obs, _ = env.reset()
                elif ch in KEYS:
                    b = _resolve_button(KEYS[ch], buttons)
                    if b:
                        hold[buttons.index(b)] = HOLD_FRAMES
            action = (hold > 0).astype(np.int8)
            hold = np.maximum(hold - 1, 0)
            obs, _, term, trunc, _ = env.step(action)
            if term or trunc:
                obs, _ = env.reset()
            pressed = "+".join(b for b, on in zip(buttons, action) if on and b) or "-"
            left = flash if time.time() < flash_until else "P = save start point"
            frame = media.overlay(media.upscale(obs), left, pressed)
            cv2.imshow(win, cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))
            delay = 1 / 60 - (time.time() - t)
            if delay > 0:
                time.sleep(delay)
    finally:
        env.close()
        cv2.destroyAllWindows()
