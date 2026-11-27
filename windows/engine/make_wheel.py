"""Pack a cross-compiled stable-retro source tree into a win_amd64 wheel.

Usage: make_wheel.py SRC_DIR VERSION PY_TAG OUT_DIR
"""

import base64
import hashlib
import sys
import zipfile
from pathlib import Path

src, version, tag, out = Path(sys.argv[1]), sys.argv[2], sys.argv[3], Path(sys.argv[4])
wheel_tag = f"{tag}-{tag}-win_amd64"
dist = f"stable_retro-{version}.dist-info"
name = out / f"stable_retro-{version}-{wheel_tag}.whl"

# mingw runtime DLLs bundled next to _retro.pyd. The emulator cores are opened with a plain
# LoadLibrary(full path), which doesn't look next to the core for its own dependencies, so
# load the runtime DLLs into the process first.
PRELOAD = '''
import os as _os, sys as _sys
if _sys.platform == "win32":
    import ctypes as _ctypes
    _here = _os.path.dirname(_os.path.abspath(__file__))
    for _dll in ("libwinpthread-1.dll", "libgcc_s_seh-1.dll", "libstdc++-6.dll"):
        if _os.path.exists(_os.path.join(_here, _dll)):
            _ctypes.WinDLL(_os.path.join(_here, _dll))
'''

SKIP_SUFFIXES = {".cpp", ".c", ".h", ".o", ".a", ".cmake", ".pyc"}


def wanted(rel: Path) -> bool:
    parts = rel.parts
    if "__pycache__" in parts or rel.suffix in SKIP_SUFFIXES:
        return False
    if parts[0] == "retro":
        return rel.suffix == ".py"
    if len(parts) >= 2 and parts[1] == "cores":
        return rel.name.endswith((".json", "_libretro.dll"))
    if len(parts) >= 2 and parts[1] == "data":
        return True  # game integrations (and the bundled test ROM)
    if len(parts) == 2:
        return rel.suffix in (".py", ".pyd", ".dll", ".txt") or rel.name in ("README.md", "LICENSES.md")
    return rel.suffix == ".py"  # scripts/, import/, examples/, testing/


records = []
out.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(name, "w", zipfile.ZIP_DEFLATED) as z:
    def add(arc: str, data: bytes):
        z.writestr(arc, data)
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        records.append(f"{arc},sha256={digest},{len(data)}")

    for pkg in ("stable_retro", "retro"):
        for f in sorted((src / pkg).rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(src)
            if not wanted(rel):
                continue
            data = f.read_bytes()
            if rel.as_posix() == "stable_retro/__init__.py":
                data = PRELOAD.encode() + data
            add(rel.as_posix(), data)
    for lic in ("LICENSE", "LICENSES.md"):
        if (src / lic).exists():
            add(f"{dist}/licenses/{lic}", (src / lic).read_bytes())

    meta = "\n".join([
        "Metadata-Version: 2.1", "Name: stable-retro", f"Version: {version}",
        "Summary: stable-retro emulator engine (Windows build made for Game Learner)",
        "License: MIT", "Requires-Python: >=3.11",
        "Requires-Dist: gymnasium>=1.0.0", "Requires-Dist: pyglet>=2.1.2,<3",
        "Requires-Dist: farama-notifications>=0.0.1", ""])
    add(f"{dist}/METADATA", meta.encode())
    add(f"{dist}/WHEEL", f"Wheel-Version: 1.0\nGenerator: game-learner\nRoot-Is-Purelib: false\nTag: {wheel_tag}\n".encode())
    add(f"{dist}/top_level.txt", b"retro\nstable_retro\n")
    records.append(f"{dist}/RECORD,,")
    z.writestr(f"{dist}/RECORD", "\n".join(records) + "\n")

n = len(records)
cores = sorted(r.split(",")[0].split("/")[-1] for r in records if r.split(",")[0].endswith("_libretro.dll"))
print(f"wrote {name} ({name.stat().st_size // 1024} KB, {n} files)")
print("cores:", ", ".join(cores))
if not any(r.startswith("stable_retro/_retro.pyd,") for r in records):
    sys.exit("_retro.pyd is missing from the build")
