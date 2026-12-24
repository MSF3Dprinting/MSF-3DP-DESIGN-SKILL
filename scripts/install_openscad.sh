#!/usr/bin/env bash
# install_openscad.sh — set up OpenSCAD and the check tooling in a fresh sandbox (MSF "3D Printing for All").
# Tested on Ubuntu 24.04 in the claude.ai sandbox and in a Claude Code cloud container. Installs:
#   native OpenSCAD 2021.01 (apt) + xvfb — PNG views (render_views.py) and the language check (lint_customizer.py)
#   fonts-liberation, and fonts-dejavu-core for Arabic letters (§6.5)
#   openscad-fast — every geometry export, with the Manifold engine: OpenSCAD 2026.08.01, the version of the MSF
#           customizer site (x86_64 only, 300 MB in $HOME/.openscad-site), else OpenSCAD 2025.07.18 (npm openscad-wasm)
#   Python: trimesh numpy scipy shapely rtree networkx pillow matplotlib — the checks (networkx: section walls,
#           T19; matplotlib: section drawings)
# files.openscad.org is blocked in some places (the claude.ai sandbox) and drops a version after about a year: one
# line says so then, and 2025.07 exports.
# Safe to run again: installed parts are skipped, the readiness test always runs.
#   --with-slicer: PrusaSlicer from apt (2.7 on Ubuntu 24.04, ~130 MB) for slicer_dry_run.py — T15 grams and hours, T27 G-code views
# Usage:  bash scripts/install_openscad.sh [--with-slicer]
set -u
SLICER=""
while [ $# -gt 0 ]; do
  case "$1" in --with-slicer) SLICER=1;; esac; shift
done
SUDO=""; command -v sudo >/dev/null 2>&1 && [ "$(id -u)" != "0" ] && SUDO="sudo"
export DEBIAN_FRONTEND=noninteractive

# 1. a broken third-party apt list breaks apt-get update in some images
$SUDO rm -f /etc/apt/sources.list.d/nodesource* 2>/dev/null || true

# 2. foreground install with a timeout — background installs die when a tool call returns. The fonts are looked at
#    on their own: an image can have OpenSCAD without them
APT=""
fonts_ok() { [ "$(dpkg-query -W -f '${db:Status-Status} ' fonts-liberation fonts-dejavu-core 2>/dev/null)" = "installed installed " ]; }
command -v openscad >/dev/null 2>&1 || APT="openscad xvfb"
fonts_ok || APT="$APT fonts-liberation fonts-dejavu-core"
if [ -n "$APT" ]; then
  timeout 600 bash -c "$SUDO apt-get update -qq && $SUDO apt-get install -y -qq --no-install-recommends $APT" \
    || echo "apt install failed — check the network settings"
fi

# 3. the OpenSCAD version of the MSF customizer site, for openscad-fast. `openscad` stays the native 2021.01
SITE="$HOME/.openscad-site"
SITE_URL=https://files.openscad.org/snapshots/OpenSCAD-2026.08.01-x86_64.AppImage
SITE_SHA=a42bce926bf22e74fd4262dfbcfc65b0c4dc3f1f465a00e863a63f9013f124ce
site_runs() { "$SITE/squashfs-root/AppRun" --version >/dev/null 2>&1; }
exec 9>"$HOME/.openscad-site.lock"; flock -w 400 9   # a second installer waits for the first one
if [ "$(uname -m)" = "x86_64" ] && ! site_runs; then
  rm -rf "$SITE"; mkdir -p "$SITE"
  WHY="less than 450 MB free in $HOME"
  if [ "$(df -Pk "$HOME" | awk 'NR == 2 {print $4}')" -ge 450000 ] && WHY="files.openscad.org is blocked here, or no longer has it" \
     && curl -fsL --connect-timeout 10 --max-time 180 -o "$SITE/openscad.AppImage" "$SITE_URL" 9>&-; then
    WHY="the download is not the expected file"
    if echo "$SITE_SHA  $SITE/openscad.AppImage" | sha256sum -c --status 2>/dev/null; then
      WHY="it does not run here"
      SITE_LIBS="libegl1 libgl1 libopengl0 libgbm1 libwayland-client0 libfontconfig1 libharfbuzz0b libgmp10"
      timeout 300 bash -c "$SUDO apt-get install -y -qq --no-install-recommends $SITE_LIBS || { $SUDO apt-get update -qq && $SUDO apt-get install -y -qq --no-install-recommends $SITE_LIBS; }" >/dev/null 2>&1 || true
      chmod +x "$SITE/openscad.AppImage"; mkdir "$SITE/new"   # renamed when complete: a stopped unpacking is not kept
      (cd "$SITE/new" && ../openscad.AppImage --appimage-extract >/dev/null 2>&1) && mv "$SITE/new/squashfs-root" "$SITE/"; rm -rf "$SITE/new"
    fi
  fi
  rm -f "$SITE/openscad.AppImage"
  site_runs || { rm -rf "$SITE"; echo "OpenSCAD 2026.08.01 not installed ($WHY) — openscad-fast exports with 2025.07"; }
fi
exec 9>&-

# 4. python tooling for the checks (shapely + rtree + networkx for sections, scipy for the footprint), installed for
#    the python3 that runs the scripts: a plain `pip` can belong to another Python in the same image
PY_PKGS="trimesh numpy scipy shapely rtree networkx pillow matplotlib manifold3d"   # manifold3d: exact booleans for check_mm_set.py
PIP="python3 -m pip"; $PIP --version >/dev/null 2>&1 || PIP="pip"
pipi() { timeout 300 $PIP install -q "$@" --break-system-packages 2>/dev/null \
           || timeout 300 $PIP install -q "$@" 2>&1 | tail -1; }   # older pip has no --break-system-packages
pipi $PY_PKGS
# a system Pillow built for another Python version shadows the new one ("cannot import name '_imaging'")
python3 -c "import PIL.Image" 2>/dev/null || pipi --ignore-installed pillow

# 5. FAST GEOMETRY EXPORT, the fallback for step 3: OpenSCAD 2025.07 with the Manifold engine, from the npm package
#    openscad-wasm (npmjs.org is on the sandbox allow-list, files.openscad.org is not). 4-28x faster than 2021.01
#    CGAL on typical MSF parts (measured Sept 2026). export.sh, sweep.py, flatten_scad.py and lint_customizer.py use
#    the version that the `openscad-fast` wrapper finds.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if command -v node >/dev/null 2>&1; then
  if [ ! -f "$HOME/.openscad-wasm/node_modules/openscad-wasm/openscad.js" ]; then
    mkdir -p "$HOME/.openscad-wasm"
    timeout 280 npm install --prefix "$HOME/.openscad-wasm" --no-audit --no-fund --silent openscad-wasm@0.0.4 2>&1 | tail -1
  fi
else
  echo "node not found — OpenSCAD 2025.07 (the fallback of openscad-fast) unavailable"
fi
chmod +x "$HERE"/*.sh "$HERE"/*.py "$HERE/openscad-fast" "$HERE/openscad_manifold.mjs" 2>/dev/null   # git may drop the bits
$SUDO ln -sf "$HERE/openscad-fast" /usr/local/bin/openscad-fast 2>/dev/null || true
# readiness test = both font packages (OpenSCAD gives no message when a font is missing) and a real export through the
# PATH symlink (catches a broken symlink, a missing engine)
FAST_BIN="$(command -v openscad-fast 2>/dev/null || echo "$HERE/openscad-fast")"
printf 'echo(v=version()); linear_extrude(1) text("1", font="Liberation Sans:style=Bold");\n' > /tmp/_osf_test.scad
if ! fonts_ok; then
  echo "NOT ready: fonts-liberation or fonts-dejavu-core is missing — text would come out in another font or as empty boxes, without any message"
elif timeout 120 "$FAST_BIN" -o /tmp/_osf_test.stl --export-format binstl /tmp/_osf_test.scad > /tmp/_osf_test.log 2>&1 \
   && [ -s /tmp/_osf_test.stl ]; then
  echo "openscad-fast: $("$FAST_BIN" --version 2>&1 | sed 's/^\[OpenSCAD\]: //' | head -1) (Manifold), fonts OK — ready"
else
  echo "openscad-fast NOT working — see /tmp/_osf_test.log; export.sh falls back to the native openscad"; tail -3 /tmp/_osf_test.log
fi
rm -f /tmp/_osf_test.scad /tmp/_osf_test.stl

if [ -n "$SLICER" ] && ! command -v prusa-slicer >/dev/null 2>&1; then
  timeout 900 bash -c "$SUDO apt-get install -y -qq --no-install-recommends prusa-slicer || { $SUDO apt-get update -qq && $SUDO apt-get install -y -qq --no-install-recommends prusa-slicer; }" >/dev/null 2>&1 \
    || echo "prusa-slicer install failed — slicer_dry_run.py (T15, T27) unavailable"
fi
command -v prusa-slicer >/dev/null 2>&1 && echo "slicer: $(prusa-slicer --help 2>&1 | head -1 | cut -d' ' -f1) — slicer_dry_run.py ready"
echo "openscad: $(openscad --version 2>&1 | head -1)"
python3 -c "import trimesh, shapely, scipy, rtree, networkx, PIL, matplotlib; print('python tooling ok')" 2>&1 | tail -1
python3 -c "import manifold3d" 2>/dev/null || echo "manifold3d missing — check_mm_set.py estimates overlaps by sampling (python3 -m pip install manifold3d)"
echo "STL export: openscad-fast (Manifold, seconds)  ·  PNG views: native openscad via render_views.py (xvfb-run)"
