"""Finding, adding and opening console games through stable-retro.

Two kinds of games are supported:

* "Integrated" games - ones stable-retro already knows (about 1,000 titles).
  Their integration files tell the AI where the score and lives live in
  memory, so it can learn from the real in-game score.
* "Custom" games - any other ROM (every GBA game falls here, since
  stable-retro ships no GBA integrations). We create a minimal integration
  folder for them under ./games/ and the AI learns by exploring instead.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import re
import zipfile
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent


class UserError(Exception):
    """A problem to show the user as a plain message (no stack trace)."""
CUSTOM_DIR = PROJECT_DIR / "games"
STATES_DIR = PROJECT_DIR / "states"

# ROM extensions people actually have on disk -> (stable-retro system, extension it wants)
EXTENSION_MAP = {
    ".gba": ("GbAdvance", ".gba"),
    ".gb": ("GameBoy", ".gb"),
    ".gbc": ("GbColor", ".gbc"),
    ".sfc": ("Snes", ".sfc"),
    ".smc": ("Snes", ".sfc"),
    ".nes": ("Nes", ".nes"),
    ".md": ("Genesis", ".md"),
    ".gen": ("Genesis", ".md"),
    ".smd": ("Genesis", ".md"),
    ".sms": ("Sms", ".sms"),
    ".gg": ("GameGear", ".gg"),
    ".pce": ("PCEngine", ".pce"),
    ".a26": ("Atari2600", ".a26"),
    ".32x": ("32x", ".32x"),
    ".n64": ("N64", ".n64"),
    ".z64": ("N64", ".z64"),
    ".v64": ("N64", ".v64"),
    ".nds": ("NintendoDs", ".nds"),
}
SYSTEM_EXT = {sysname: ext for sysname, ext in EXTENSION_MAP.values()}


def retro():
    """Import stable-retro under whichever name the installed version uses."""
    try:
        import stable_retro as r  # current releases
    except ImportError:
        try:
            import retro as r  # older releases / compatibility alias
        except ImportError as exc:
            raise UserError(
                "stable-retro is not installed. Run:  pip install -r requirements.txt\n"
                "(On Windows, run Install Game Learner.bat again to repair it.)"
            ) from exc
    register_custom(r)
    return r


_installed_bundled = False


def register_custom(r=None):
    global _installed_bundled
    r = r or retro()
    CUSTOM_DIR.mkdir(exist_ok=True)
    if not _installed_bundled:  # built-in support for extra games (see recipes.py)
        _installed_bundled = True
        try:
            from . import recipes
            recipes.install(CUSTOM_DIR, STATES_DIR)
        except Exception as e:  # never block the app over this
            print(f"(Couldn't set up built-in game support: {e})")
    path = str(CUSTOM_DIR)
    paths = getattr(r.data.Integrations, "CUSTOM_PATHS", [])
    if path not in paths:
        r.data.Integrations.add_custom_path(path)


def all_integrations(r=None):
    r = r or retro()
    return r.data.Integrations.ALL


def is_custom(game: str) -> bool:
    return (CUSTOM_DIR / game).is_dir()


def system_of(game: str) -> str:
    base = re.sub(r"-v\d+$", "", game)
    base = re.sub(r"-Custom$", "", base)
    return base.rsplit("-", 1)[-1]


def installed_games() -> list[str]:
    """Games whose ROM is actually present (imported or custom-added)."""
    r = retro()
    inttype = all_integrations(r)
    ready = []
    for game in r.data.list_games(inttype):
        if is_custom(game) and _adopted(game):
            continue  # this ROM now uses Game Learner's built-in support under its proper name
        try:
            r.data.get_romfile_path(game, inttype)
            ready.append(game)
        except FileNotFoundError:
            pass
    return sorted(set(ready))


def known_games() -> list[str]:
    r = retro()
    return r.data.list_games(all_integrations(r))


def _adopted(game: str) -> bool:
    """A custom game whose ROM has built-in support now (shown under that name instead)."""
    if not game.endswith("-Custom"):
        return False
    try:
        shas = set((CUSTOM_DIR / game / "rom.sha").read_text().split())
    except OSError:
        return False
    for other in CUSTOM_DIR.iterdir():
        if other.name != game and (other / "scenario.json").exists() and other.is_dir():
            try:
                if "game_learner_recipe" in (other / "scenario.json").read_text() and \
                        shas & set((other / "rom.sha").read_text().split()) and \
                        any(p.suffix != ".sha" for p in other.glob("rom.*")):
                    return True
            except OSError:
                pass
    return False


def has_score_reward(game: str) -> bool:
    """True if the game's integration defines a reward (usually score)."""
    from . import recipes
    if recipes.recipe_for(game, CUSTOM_DIR / game if is_custom(game) else None):
        return True
    r = retro()
    path = r.data.get_file_path(game, "scenario.json", all_integrations(r))
    if not path:
        return False
    try:
        with open(path) as f:
            scen = json.load(f)
    except (OSError, json.JSONDecodeError):
        return False
    reward = scen.get("reward") or {}
    return bool(reward.get("variables") or reward.get("script") or scen.get("rewards"))


def builtin_states(game: str) -> list[str]:
    r = retro()
    return r.data.list_states(game, all_integrations(r))


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def resolve_game(query: str, installed_only: bool = True) -> str:
    """Turn a partial name like 'some game' into its full engine ID like 'SomeGame-Snes-v0'."""
    pool = installed_games() if installed_only else known_games()
    if query in pool:
        return query
    q = _norm(query)
    exact = [g for g in pool if _norm(g) == q or _norm(re.sub(r"-v\d+$", "", g)) == q]
    if len(exact) == 1:
        return exact[0]
    words = [_norm(w) for w in query.split() if _norm(w)]
    hits = [g for g in pool if all(w in _norm(g) for w in words)]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        where = "installed games" if installed_only else "known games"
        raise UserError(
            f"No {where} match '{query}'. Run  python learner.py list  to see what's ready."
        )
    listing = "\n  ".join(hits[:25])
    raise UserError(f"'{query}' matches several games - be more specific:\n  {listing}")


# ---------------------------------------------------------------- adding ROMs

def _iter_rom_files(path: Path):
    """Yield (filename, bytes) for every ROM in a file, folder or zip."""
    paths = [path] if path.is_file() else [p for p in path.rglob("*") if p.is_file()]
    for p in paths:
        ext = p.suffix.lower()
        if ext == ".zip":
            try:
                with zipfile.ZipFile(p) as zf:
                    for info in zf.infolist():
                        if Path(info.filename).suffix.lower() in EXTENSION_MAP:
                            yield info.filename, zf.read(info)
            except zipfile.BadZipFile:
                print(f"  skipped {p.name}: not a valid zip")
        elif ext in EXTENSION_MAP:
            yield p.name, p.read_bytes()


def _groom(r, filename: str, data: bytes):
    """Normalise ROM bytes the same way stable-retro's importer does."""
    name = filename
    if name.lower().endswith(".smc"):
        # .smc files often carry a 512-byte copier header that .sfc files don't
        if len(data) % 1024 == 512:
            data = data[512:]
        name = name[:-4] + ".sfc"
    if name.lower().endswith(".gen"):
        name = name[:-4] + ".md"
    try:
        return r.data.groom_rom(name, io.BytesIO(data))
    except Exception:
        return data, hashlib.sha1(data).hexdigest()


def _clean_name(filename: str) -> str:
    stem = Path(filename).stem
    stem = re.sub(r"[\(\[].*?[\)\]]", "", stem)  # drop "(USA)", "[!]" etc.
    words = re.findall(r"[A-Za-z0-9]+", stem)
    return "".join(w[:1].upper() + w[1:] for w in words) or "Game"


def add_roms(path: str, system_override: str | None = None, name: str | None = None):
    """Import ROMs. Known ROMs go into stable-retro; unknown ones become custom games."""
    r = retro()
    src = Path(path).expanduser()
    if not src.exists():
        raise UserError(f"Not found: {src}")
    known = r.data.get_known_hashes()
    added = []
    for filename, raw in _iter_rom_files(src):
        data, sha = _groom(r, filename, raw)
        if sha in known:
            game, ext, curpath = known[sha]
            game_dir = Path(r.data.path()) / curpath / game
            (game_dir / f"rom{ext}").write_bytes(data)
            meta = game_dir / "metadata.json"
            if meta.exists():
                try:
                    orig = json.loads(meta.read_text()).get("original_rom_name")
                    if orig:
                        (game_dir / orig).write_bytes(data)
                except (OSError, json.JSONDecodeError):
                    pass
            print(f"  {filename}  ->  {game}  (supported game: learns from the real score)")
            added.append(game)
            continue

        ext = Path(filename).suffix.lower()
        system, rom_ext = EXTENSION_MAP.get(ext, (None, None))
        if system_override:
            system = system_override
            rom_ext = SYSTEM_EXT.get(system, rom_ext)
        if not system:
            print(f"  skipped {filename}: unknown console (use --system)")
            continue
        game = f"{name or _clean_name(filename)}-{system}-Custom"
        gdir = CUSTOM_DIR / game
        gdir.mkdir(parents=True, exist_ok=True)
        (gdir / f"rom{rom_ext}").write_bytes(data)
        (gdir / "rom.sha").write_text(sha + "\n")
        if not (gdir / "data.json").exists():
            (gdir / "data.json").write_text(json.dumps({"info": {}}, indent=2))
        if not (gdir / "scenario.json").exists():
            (gdir / "scenario.json").write_text(
                json.dumps({"done": {"variables": {}}, "reward": {"variables": {}}}, indent=2)
            )
        if not (gdir / "metadata.json").exists():
            (gdir / "metadata.json").write_text(json.dumps({}, indent=2))
        print(f"  {filename}  ->  {game}  (custom game: learns by exploring)")
        added.append(game)
    if not added:
        print("No ROMs found. Supported file types: " + ", ".join(sorted(EXTENSION_MAP)) + ", .zip")
    return added


# ---------------------------------------------------------------- save states

def state_path(game: str, name: str) -> Path:
    return STATES_DIR / game / f"{name}.state"


def user_states(game: str) -> list[str]:
    d = STATES_DIR / game
    return sorted(p.stem for p in d.glob("*.state")) if d.is_dir() else []


def save_state(game: str, name: str, blob: bytes) -> Path:
    p = state_path(game, name)
    p.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(p, "wb") as f:
        f.write(blob)
    return p


def make_base_env(game: str, state: str | None = None, render_mode: str = "rgb_array"):
    """Create the raw emulator env and put it at the right starting point.

    state can be: None (game's default start, or power-on for custom games),
    the name of one of the game's built-in states, the name of a state you
    saved with `python learner.py play`, or a path to a .state file.
    """
    r = retro()
    inttype = all_integrations(r)
    user_blob = None
    retro_state = r.State.DEFAULT
    if state:
        p = Path(state).expanduser()
        if p.suffix == ".state" and p.exists():
            user_blob = p
        elif state_path(game, state).exists():
            user_blob = state_path(game, state)
        elif state in builtin_states(game):
            retro_state = state
        else:
            raise UserError(
                f"No save state '{state}' for {game}. Built-in: {builtin_states(game) or 'none'}; "
                f"yours: {user_states(game) or 'none'}"
            )
    elif is_custom(game) and not builtin_states(game):
        retro_state = r.State.NONE

    env = r.make(game, state=retro_state, inttype=inttype, render_mode=render_mode)
    raw = env.unwrapped
    if user_blob is not None:
        with gzip.open(user_blob, "rb") as f:
            raw.initial_state = f.read()
    elif raw.initial_state is None:
        # Power-on start: remember this moment so every episode restarts here.
        raw.initial_state = raw.em.get_state()
    return env
