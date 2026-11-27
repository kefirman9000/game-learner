#!/usr/bin/env bash
# Cross-compiles the stable-retro emulator engine for 64-bit Windows (Python 3.12) on Ubuntu,
# using the mingw-w64 toolchain, and packs it into a normal pip wheel.
# stable-retro publishes no Windows wheels, so Game Learner builds its own.
#
# Usage: build_engine.sh OUT_DIR
# Env:   RETRO_REF (stable-retro commit), PY_VER (Windows CPython version for headers/import lib)
set -euo pipefail

OUT="$(realpath -m "${1:-dist}")"
RETRO_REF="${RETRO_REF:-817bb84ca394d82ac2cc5b490fa9f707c1f822b2}"
PY_VER="${PY_VER:-3.12.10}"
PY_TAG="cp$(echo "$PY_VER" | cut -d. -f1,2 | tr -d .)"   # cp312
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="$(realpath -m "${WORK:-build-engine}")"
MINGW=/usr/x86_64-w64-mingw32
mkdir -p "$OUT" "$WORK"
cd "$WORK"

echo "::group::stable-retro source ($RETRO_REF)"
if [ ! -d stable-retro/.git ]; then
  git init -q stable-retro
  git -C stable-retro remote add origin https://github.com/Farama-Foundation/stable-retro
fi
git -C stable-retro fetch -q --depth 1 origin "$RETRO_REF"
git -C stable-retro checkout -q --force FETCH_HEAD
git -C stable-retro submodule update --init --depth 1 --recursive || true
SRC="$WORK/stable-retro"
VERSION="$(tr -d '\n\r ' < "$SRC/stable_retro/VERSION.txt")"
echo "stable-retro $VERSION"
echo "::endgroup::"

echo "::group::Windows Python $PY_VER headers and import library"
PY="$WORK/python-win"
if [ ! -f "$PY/libpython.a" ]; then
  rm -rf "$PY" && mkdir -p "$PY"
  curl -fsSL -o python.nupkg "https://www.nuget.org/api/v2/package/python/$PY_VER"
  unzip -q python.nupkg 'tools/*' -d "$PY/pkg"
  cp -r "$PY/pkg/tools/include" "$PY/include"
  DLL="$(ls "$PY/pkg/tools/"python3?*.dll | grep -v 'python3.dll' | head -1)"
  (cd "$PY" && gendef "$DLL" >/dev/null && \
   x86_64-w64-mingw32-dlltool --as-flags=--64 -m i386:x86-64 -k \
     --output-lib libpython.a --input-def "$(basename "${DLL%.dll}").def")
fi
ls "$PY"
echo "::endgroup::"

echo "::group::Configure"
# luajit's cross build reads ${cross_prefix} (lowercase); the upstream toolchain only sets CROSS_PREFIX
cd "$SRC"
cmake . -G "Unix Makefiles" \
  -DCMAKE_TOOLCHAIN_FILE="$HERE/mingw64.cmake" \
  -DCMAKE_BUILD_TYPE=Release \
  -Dcross_prefix=x86_64-w64-mingw32- \
  -DCMAKE_CXX_FLAGS="-include cstdint" \
  -DBUILD_TESTS=OFF -DBUILD_UI=OFF -DBUILD_MANYLINUX=ON \
  -DBUILD_FBNEO="${BUILD_FBNEO:-OFF}" -DBUILD_N64="${BUILD_N64:-OFF}" \
  -DPYLIB_DIRECTORY="$SRC" \
  -DPython_INCLUDE_DIR="$PY/include" \
  -DPython_LIBRARY="$PY/libpython.a" \
  -DPython_EXECUTABLE="$(command -v python3)" \
  -DPYEXT_SUFFIX=.pyd -DDYNLIB_SUFFIX=.dll
echo "::endgroup::"

echo "::group::Build (cores + engine)"
make -j"$(nproc)" stable_retro
echo "::endgroup::"

echo "::group::Runtime DLL check"
deps() { x86_64-w64-mingw32-objdump -p "$1" | awk '/DLL Name/ {print $3}'; }
for f in "$SRC/stable_retro/_retro.pyd" "$SRC"/stable_retro/cores/*_libretro.dll; do
  echo "$(basename "$f"): $(deps "$f" | tr '\n' ' ')"
done
# ship the mingw runtime DLLs any of them still need, next to the engine
for dll in libwinpthread-1.dll libgcc_s_seh-1.dll libstdc++-6.dll; do
  if deps "$SRC/stable_retro/_retro.pyd" | grep -qi "$dll" || \
     for c in "$SRC"/stable_retro/cores/*_libretro.dll; do deps "$c"; done | grep -qi "$dll"; then
    found="$(find /usr/lib/gcc/x86_64-w64-mingw32 "$MINGW" -name "$dll" 2>/dev/null | grep -i posix | head -1)"
    [ -n "$found" ] || found="$(find /usr/lib/gcc/x86_64-w64-mingw32 "$MINGW" -name "$dll" 2>/dev/null | head -1)"
    echo "bundling $dll from $found"
    cp "$found" "$SRC/stable_retro/"
  fi
done
echo "::endgroup::"

echo "::group::Pack wheel"
python3 "$HERE/make_wheel.py" "$SRC" "$VERSION" "$PY_TAG" "$OUT"
ls -la "$OUT"
echo "::endgroup::"
