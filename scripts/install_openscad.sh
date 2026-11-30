#!/usr/bin/env bash
# install_openscad.sh — set up OpenSCAD and the check tooling in a fresh sandbox (MSF "3D Printing for All").
# Tested on Ubuntu 24.04 in the claude.ai sandbox and in a Claude Code cloud container. Installs:
#   native OpenSCAD 2021.01 (apt) + xvfb + fonts-liberation — PNG views only (render_views.py)
#   openscad-fast = OpenSCAD 2025.07.18 with the Manifold engine (npm openscad-wasm) — every geometry export
#   Python: trimesh numpy scipy shapely rtree networkx pillow matplotlib — the checks (networkx: section walls,
#           T19; matplotlib: section drawings)
# The snapshot host files.openscad.org is usually unreachable (403); pass --snapshot URL to try one.
# Safe to run again: installed parts are skipped, the readiness test always runs.
#   --with-slicer: PrusaSlicer from apt (2.7 on Ubuntu 24.04, ~130 MB) for slicer_dry_run.py — T15 grams and hours, T27 G-code views
# Usage:  bash scripts/install_openscad.sh [--with-slicer] [--snapshot https://files.openscad.org/snapshots/OpenSCAD-<date>-x86_64.AppImage]
set -u
SNAP=""; SLICER=""
while [ $# -gt 0 ]; do
  case "$1" in --snapshot) SNAP="${2:-}"; shift;; --with-slicer) SLICER=1;; esac; shift
done
SUDO=""; command -v sudo >/dev/null 2>&1 && [ "$(id -u)" != "0" ] && SUDO="sudo"
export DEBIAN_FRONTEND=noninteractive

# 1. a broken third-party apt list breaks apt-get update in some images
$SUDO rm -f /etc/apt/sources.list.d/nodesource* 2>/dev/null || true

# 2. foreground install with a timeout — background installs die when a tool call returns
if ! command -v openscad >/dev/null 2>&1; then
  timeout 600 bash -c "$SUDO apt-get update -qq && $SUDO apt-get install -y -qq --no-install-recommends openscad xvfb fonts-liberation" \
    || echo "apt install failed — check the network settings"
fi

# 3. optional snapshot AppImage (Manifold backend, fast renders, native headless PNG)
if [ -n "$SNAP" ]; then
  $SUDO apt-get install -y -qq --no-install-recommends libegl1 libgl1 libopengl0 libgbm1 libwayland-client0 libfontconfig1 libharfbuzz0b libgmp10 >/dev/null 2>&1 || true
  if curl -fsSL --max-time 120 -o /tmp/openscad.AppImage "$SNAP"; then
    chmod +x /tmp/openscad.AppImage && (cd /tmp && ./openscad.AppImage --appimage-extract >/dev/null 2>&1) \
      && $SUDO ln -sf /tmp/squashfs-root/AppRun /usr/local/bin/openscad && echo "snapshot installed"
  else
    echo "snapshot host not reachable — staying with the apt version"
  fi
fi

# 4. python tooling for the checks (shapely + rtree + networkx for sections, scipy for the footprint), installed for
#    the python3 that runs the scripts: a plain `pip` can belong to another Python in the same image
PY_PKGS="trimesh numpy scipy shapely rtree networkx pillow matplotlib manifold3d"   # manifold3d: exact booleans for check_mm_set.py
PIP="python3 -m pip"; $PIP --version >/dev/null 2>&1 || PIP="pip"
pipi() { timeout 300 $PIP install -q "$@" --break-system-packages 2>/dev/null \
           || timeout 300 $PIP install -q "$@" 2>&1 | tail -1; }   # older pip has no --break-system-packages
pipi $PY_PKGS
# a system Pillow built for another Python version shadows the new one ("cannot import name '_imaging'")
python3 -c "import PIL.Image" 2>/dev/null || pipi --ignore-installed pillow

# 5. FAST GEOMETRY EXPORT: OpenSCAD 2025.07 with the Manifold engine, from the npm package openscad-wasm
#    (npmjs.org is on the sandbox allow-list; files.openscad.org is not). 4-28x faster than 2021.01 CGAL on
#    typical MSF parts (measured Sept 2026). Used automatically by export.sh, sweep.py, flatten_scad.py and
#    lint_customizer.py through the `openscad-fast` wrapper.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if command -v node >/dev/null 2>&1; then
  if [ ! -f "$HOME/.openscad-wasm/node_modules/openscad-wasm/openscad.js" ]; then
    mkdir -p "$HOME/.openscad-wasm"
    timeout 280 npm install --prefix "$HOME/.openscad-wasm" --no-audit --no-fund --silent openscad-wasm@0.0.4 2>&1 | tail -1
  fi
  chmod +x "$HERE"/*.sh "$HERE"/*.py "$HERE/openscad-fast" "$HERE/openscad_manifold.mjs" 2>/dev/null   # git may drop the bits
  $SUDO ln -sf "$HERE/openscad-fast" /usr/local/bin/openscad-fast 2>/dev/null || true
  # readiness test = a real export through the PATH symlink (catches a broken symlink, a missing wasm, missing fonts)
  FAST_BIN="$(command -v openscad-fast 2>/dev/null || echo "$HERE/openscad-fast")"
  printf 'echo(v=version()); linear_extrude(1) text("1", font="Liberation Sans:style=Bold");\n' > /tmp/_osf_test.scad
  if timeout 120 "$FAST_BIN" -o /tmp/_osf_test.stl --export-format binstl /tmp/_osf_test.scad > /tmp/_osf_test.log 2>&1 \
     && [ -s /tmp/_osf_test.stl ] && ! grep -q "Can't get font" /tmp/_osf_test.log; then
    echo "openscad-fast: $("$FAST_BIN" --version 2>&1 | sed 's/^\[OpenSCAD\]: //' | head -1) (Manifold) via node, fonts OK — ready"
  else
    echo "openscad-fast NOT working — see /tmp/_osf_test.log; export.sh falls back to the native openscad"; tail -3 /tmp/_osf_test.log
  fi
  rm -f /tmp/_osf_test.scad /tmp/_osf_test.stl
else
  echo "node not found — openscad-fast (Manifold) unavailable; native 2021.01 will be used"
fi

if [ -n "$SLICER" ] && ! command -v prusa-slicer >/dev/null 2>&1; then
  timeout 900 bash -c "$SUDO apt-get install -y -qq --no-install-recommends prusa-slicer || { $SUDO apt-get update -qq && $SUDO apt-get install -y -qq --no-install-recommends prusa-slicer; }" >/dev/null 2>&1 \
    || echo "prusa-slicer install failed — slicer_dry_run.py (T15, T27) unavailable"
fi
command -v prusa-slicer >/dev/null 2>&1 && echo "slicer: $(prusa-slicer --help 2>&1 | head -1 | cut -d' ' -f1) — slicer_dry_run.py ready"
echo "openscad: $(openscad --version 2>&1 | head -1)"
python3 -c "import trimesh, shapely, scipy, rtree, networkx, PIL, matplotlib; print('python tooling ok')" 2>&1 | tail -1
python3 -c "import manifold3d" 2>/dev/null || echo "manifold3d missing — check_mm_set.py estimates overlaps by sampling (python3 -m pip install manifold3d)"
echo "STL export: openscad-fast (Manifold, seconds)  ·  PNG views: native openscad via render_views.py (xvfb-run)"
