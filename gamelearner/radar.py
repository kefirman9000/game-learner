"""Enemy radar: mark enemies and items in what the AI sees, read straight from the game's memory.

From 84x84 or 112x112 pixels an enemy is a handful of dots that can blend into the background,
and the AI has to work out from scratch that those dots are dangerous. With the radar on, every
active enemy is painted as a solid bright box (and shells / power-ups in their own colours) in the
AI's view, so "where's the danger" is obvious from the first attempt. Viewers, Watch and
recordings still see the normal game; only the AI's eyes get the markers.

Supported: Super Mario World (its 12-slot sprite table).
"""

from __future__ import annotations

import cv2
import gymnasium as gym
import numpy as np

ENEMY, SHELL, ITEM, PLAYER = 0, 1, 2, 3
COLORS = {ENEMY: (255, 0, 0), SHELL: (255, 150, 0), ITEM: (0, 255, 0), PLAYER: (0, 200, 255)}   # RGB
GRAYS = {ENEMY: 255, SHELL: 200, ITEM: 0, PLAYER: 120}

# Super Mario World sprite numbers that are helpful or harmless, not enemies
_SMW_ITEMS = {0x21, 0x2C, 0x2D, 0x2F, 0x35, 0x3E, 0x74, 0x75, 0x76, 0x77, 0x78, 0x79, 0x7B, 0x80}


def _smw(mem) -> list[tuple[int, int, int, int, int]]:
    """(x, y, w, h, kind) on the 256x224 screen."""
    rd = lambda a, k="|u1": int(mem.extract(a, k))
    camx, camy = rd(0x7E001A, "<u2"), rd(0x7E001C, "<u2")
    out = []
    for i in range(12):
        st = rd(0x7E14C8 + i)          # 0 empty, 8 alive, 9 stationary shell, 0xA kicked shell, 2.. dying
        if st not in (8, 9, 10, 11):
            continue
        num = rd(0x7E009E + i)
        x = (rd(0x7E00E4 + i) | (rd(0x7E14E0 + i) << 8)) - camx
        y = (rd(0x7E00D8 + i) | (rd(0x7E14D4 + i) << 8)) - camy
        if x < -16 or x > 256 or y < -16 or y > 224:
            continue
        kind = ITEM if num in _SMW_ITEMS else SHELL if st in (9, 10, 11) else ENEMY
        out.append((x, y, 16, 16, kind))
    mx, my = rd(0x7E0094, "<u2") - camx, rd(0x7E0096, "<u2") - camy
    out.append((mx + 2, my + 10, 12, 14, PLAYER))
    return out


GAMES = {"SuperMarioWorld-Snes-v0": _smw}


def supported(game: str) -> bool:
    return game in GAMES


def boxes(game: str, mem) -> list:
    fn = GAMES.get(game)
    return fn(mem) if fn else []


def draw(frame: np.ndarray, marks, src_w: int = 256, src_h: int = 224, gray: bool = False) -> np.ndarray:
    """Paint the marks onto an RGB frame of any size (marks are in src_w x src_h screen pixels).
    gray=True uses shades that stay distinct after black-and-white conversion (enemies white)."""
    out = frame.copy()
    h, w = out.shape[:2]
    sx, sy = w / src_w, h / src_h
    for x, y, bw, bh, kind in marks:
        p1 = (int(x * sx), int(y * sy))
        p2 = (int((x + bw) * sx) - 1, int((y + bh) * sy) - 1)
        if out.ndim == 2 or out.shape[2] == 1:
            cv2.rectangle(out, p1, p2, GRAYS[int(kind)], -1)
        elif gray:
            g = GRAYS[int(kind)]
            cv2.rectangle(out, p1, p2, (g, g, g), -1)
        else:
            cv2.rectangle(out, p1, p2, COLORS[int(kind)], -1)
    return out


def pack(marks, limit: int = 13) -> np.ndarray:
    """Marks as a fixed-size int16 array (for saving with recordings)."""
    a = np.full((limit, 5), -9999, np.int16)
    for i, m in enumerate(marks[:limit]):
        a[i] = m
    return a


def unpack(a: np.ndarray) -> list:
    return [tuple(int(v) for v in row) for row in a if row[0] != -9999]


class Radar(gym.ObservationWrapper):
    """Draws the marks onto the frame the AI's eyes are about to see."""

    def __init__(self, env, game: str, vision: str = "gray84"):
        super().__init__(env)
        self.game, self.gray = game, vision != "color112"

    def observation(self, obs):
        mem = self.env.unwrapped.data.memory
        h, w = obs.shape[:2]
        return draw(obs, boxes(self.game, mem), w, h, self.gray)
