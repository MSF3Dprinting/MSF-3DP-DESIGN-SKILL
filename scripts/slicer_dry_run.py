#!/usr/bin/env python3
"""slicer_dry_run.py — slice an STL with a real PrusaSlicer vendor profile (MSF "3D Printing for All").

T15 (slicer dry run) and T27 (G-code views), references/verification.md §10.1. Composes the printer, print and
filament presets from the PrusaSlicer vendor bundle (PrusaResearch.ini) by resolving their `inherits` chains —
PrusaSlicer 2.7 has no --printer-profile option — writes text G-code (binary_gcode = 0; MK4 presets write binary
G-code otherwise), and reports grams, print time and the slicer's warnings. The skill's default profile is
applied on top (0.2 mm layers, 2 perimeters, 15 % infill — the setting every part must carry its loads with,
§5.5); --setting changes any value.
  --fit N        how many copies fit on one plate (the slicer's own arrange, up to N) — count a batch per plate
                 this way, not from bounding boxes
  --layer-view Z G-code layer view at height Z: outer wall, walls, solid and sparse infill, bridges in colours —
                 the evidence that the slicer lays walls round an internal feature (sealed slits, channels)
  --top-view Z   the extrusion paths of every layer from height Z up, seen from above, arcs (G2/G3) included —
                 the evidence that fine relief and text survive slicing (a whole-line view once passed letters
                 that broke up)
Figures go to --out (default: docs/verification/export/ next to the STL); the G-code stays in a temporary folder
unless --keep-gcode — it never goes into the package.

Usage
  python3 slicer_dry_run.py stl/part_holder_v1.0.stl
  python3 slicer_dry_run.py stl/part_holder_v1.0.stl --printer XL --filament "Generic PLA @PG"
  python3 slicer_dry_run.py stl/part_plate_v1.0.stl --fit 12
  python3 slicer_dry_run.py stl/medal_v1.0.stl --top-view 2.4 --layer-view 1.1
  python3 slicer_dry_run.py part.stl --setting perimeters=4 --setting fill_density=40%
  python3 slicer_dry_run.py --list-printers
Printers by short name: MK4S (default; the 2.7 bundle has no MK4S, so its closest profile, MK4 Input Shaper, is
used — same bed), MK4, MK3S, MINI, XL, XL2 (two toolheads), XL5 (five), or any [printer:…] name of the bundle.
Needs prusa-slicer (scripts/install_openscad.sh --with-slicer); the views need matplotlib.
"""
import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True

BUNDLES = ["/usr/share/PrusaSlicer/profiles/PrusaResearch.ini",
           os.path.expanduser("~/.config/PrusaSlicer/vendor/PrusaResearch.ini")]
PRINTERS = {   # short name -> (printer preset, print preset, filament preset)
    "MK4S": ("Original Prusa MK4 Input Shaper 0.4 nozzle", "0.20mm SPEED @MK4IS 0.4", "Prusament PETG @PG"),
    "MK4":  ("Original Prusa MK4 0.4 nozzle", "0.20mm SPEED @MK4 0.4", "Prusament PETG @PG"),
    "MK3S": ("Original Prusa i3 MK3S & MK3S+", "0.20mm SPEED @MK3", "Prusament PETG"),
    "MINI": ("Original Prusa MINI & MINI+", "0.20mm SPEED @MINI", "Prusament PETG @MINI"),
    "XL":   ("Original Prusa XL 0.4 nozzle", "0.20mm SPEED @XL 0.4", "Prusament PETG @PG"),
    "XL2":  ("Original Prusa XL - 2T 0.4 nozzle", "0.20mm SPEED @XL 0.4", "Prusament PETG @PG"),
    "XL5":  ("Original Prusa XL - 5T 0.4 nozzle", "0.20mm SPEED @XL 0.4", "Prusament PETG @PG"),
}
DEFAULTS = {"layer_height": "0.2", "perimeters": "2", "fill_density": "15%", "binary_gcode": "0",
            "support_material": "0", "brim_width": "0"}
TYPE_COLOURS = {"External perimeter": "#d62728", "Perimeter": "#ff7f0e", "Overhang perimeter": "#9467bd",
                "Internal infill": "#bcbd22", "Solid infill": "#9b59b6", "Top solid infill": "#e377c2",
                "Bridge infill": "#17becf", "Gap fill": "#8c564b", "Skirt/Brim": "#7f7f7f", "Skirt": "#7f7f7f",
                "Support material": "#2ca02c", "Support material interface": "#98df8a", "Custom": "#c7c7c7"}


# ----------------------------------------------------------------------------- the vendor bundle
def load_bundle(path):
    """{(type, name): {key: value}} from a PrusaSlicer vendor .ini bundle."""
    sections, cur = {}, None
    for line in open(path, encoding="utf-8", errors="replace"):
        line = line.rstrip("\n")
        m = re.match(r"^\[(\w+):(.*)\]\s*$", line)
        if m:
            cur = sections.setdefault((m.group(1), m.group(2)), {})
            continue
        if cur is not None and "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            cur[k.strip()] = v.strip()
    return sections


def resolve(sections, kind, name, seen=()):
    """A preset with its `inherits` chain applied: parents left to right, then its own keys."""
    if (kind, name) not in sections:
        raise KeyError(f"no [{kind}:{name}] in the bundle")
    if name in seen:
        raise ValueError(f"inheritance loop at {kind}:{name}")
    own = sections[(kind, name)]
    out = {}
    for parent in [p.strip() for p in own.get("inherits", "").split(";") if p.strip()]:
        out.update(resolve(sections, kind, parent, seen + (name,)))
    out.update({k: v for k, v in own.items() if k != "inherits"})
    return out


def compose(bundle_path, printer, print_, filament, settings):
    sections = load_bundle(bundle_path)
    cfg = {}
    for kind, name in (("printer", printer), ("print", print_), ("filament", filament)):
        cfg.update(resolve(sections, kind, name))
    cfg.update(DEFAULTS)
    cfg.update(settings)
    for k in ("compatible_printers_condition", "compatible_prints_condition", "compatible_printers", "compatible_prints",
              "renamed_from", "alias"):
        cfg.pop(k, None)
    return cfg


def write_ini(cfg, path):
    with open(path, "w", encoding="utf-8") as f:
        for k, v in sorted(cfg.items()):
            f.write(f"{k} = {v}\n")


# ----------------------------------------------------------------------------- slicing
def slice_stl(stl, ini, gcode, extra=(), timeout=900):
    cmd = ["prusa-slicer", "--export-gcode", "--load", ini, "--output", gcode] + list(extra) + [stl]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    out = p.stdout + p.stderr
    ok = p.returncode == 0 and os.path.exists(gcode) and os.path.getsize(gcode) > 0
    return ok, out


def footer(gcode):
    """Grams, time and other totals from the comment block PrusaSlicer writes at the end of the G-code."""
    info = {}
    with open(gcode, "rb") as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - 60000))
        tail = f.read().decode("utf-8", "replace")
    for key, pat in (("grams", r"; filament used \[g\] = ([\d.]+)"), ("mm", r"; filament used \[mm\] = ([\d.]+)"),
                     ("cm3", r"; filament used \[cm3\] = ([\d.]+)"),
                     ("time", r"; estimated printing time \(normal mode\) = (.+)")):
        m = re.search(pat, tail)
        if m:
            info[key] = m.group(1).strip()
    if "time" in info:
        t = info["time"]
        secs = sum(int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u] for n, u in re.findall(r"(\d+)([dhms])", t))
        info["minutes"] = round(secs / 60, 1)
    return info


def warnings_of(log):
    keep = []
    for line in log.splitlines():
        if re.match(r"^\s*\d+ =>|Slicing result exported to ", line):      # progress lines ("69 => Alert if supports needed") and the file's name are not warnings
            continue
        low = line.lower()
        if any(w in low for w in ("warning", "error", "low bed adhesion", "empty layer", "outside", "floating",
                                  "too tall", "supports", "collision", "extrusions", "overhang", "fragile", "brim")):
            keep.append(line.strip())
    return keep[:12]


# ----------------------------------------------------------------------------- G-code paths
def gcode_paths(gcode, z_min=None, z_max=None):
    """Extrusion segments [(x0, y0, x1, y1, z, type)] between z_min and z_max, G2/G3 arcs interpolated."""
    segs = []
    x = y = z = 0.0
    rel_xyz, rel_e = False, True
    ftype = "Custom"
    num = re.compile(r"([XYZEIJF])(-?\d*\.?\d+)")
    with open(gcode, encoding="utf-8", errors="replace") as f:
        for raw in f:
            if raw.startswith(";TYPE:"):
                ftype = raw[6:].strip(); continue
            line = raw.split(";", 1)[0].strip()
            if not line:
                continue
            cmd = line.split()[0]
            if cmd == "G90": rel_xyz = False; continue
            if cmd == "G91": rel_xyz = True; continue
            if cmd == "M82": rel_e = False; continue
            if cmd == "M83": rel_e = True; continue
            if cmd not in ("G0", "G1", "G2", "G3"):
                continue
            v = {k: float(val) for k, val in num.findall(line)}
            nx = (x + v.get("X", 0)) if rel_xyz else v.get("X", x)
            ny = (y + v.get("Y", 0)) if rel_xyz else v.get("Y", y)
            nz = (z + v.get("Z", 0)) if rel_xyz else v.get("Z", z)
            extruding = v.get("E", 0) > 0 if rel_e else False
            inside = (z_min is None or nz >= z_min - 1e-6) and (z_max is None or nz <= z_max + 1e-6)
            if extruding and inside and (nx != x or ny != y):
                if cmd in ("G2", "G3") and ("I" in v or "J" in v):
                    cx, cy = x + v.get("I", 0), y + v.get("J", 0)
                    a0 = math.atan2(y - cy, x - cx); a1 = math.atan2(ny - cy, nx - cx); r = math.hypot(x - cx, y - cy)
                    if cmd == "G2" and a1 >= a0: a1 -= 2 * math.pi
                    if cmd == "G3" and a1 <= a0: a1 += 2 * math.pi
                    n = max(2, int(abs(a1 - a0) * r / 0.2))
                    px, py = x, y
                    for i in range(1, n + 1):
                        t = a0 + (a1 - a0) * i / n
                        qx, qy = cx + r * math.cos(t), cy + r * math.sin(t)
                        segs.append((px, py, qx, qy, nz, ftype)); px, py = qx, qy
                else:
                    segs.append((x, y, nx, ny, nz, ftype))
            x, y, z = nx, ny, nz
    return segs


def layer_heights(segs):
    return sorted({round(s[4], 3) for s in segs})


def bed_box(cfg):
    pts = [tuple(float(v) for v in p.split("x")) for p in cfg.get("bed_shape", "0x0,250x0,250x210,0x210").split(",")]
    return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)


def fits_on_bed(gcode, box, tol=0.5):
    """True when every printed path (not the purge line of the start G-code) lies on the bed."""
    segs = [s for s in gcode_paths(gcode) if s[5] not in ("Custom", "Skirt", "Skirt/Brim")]
    if not segs:
        return False
    xs = [v for s in segs for v in (s[0], s[2])]; ys = [v for s in segs for v in (s[1], s[3])]
    return min(xs) >= box[0] - tol and max(xs) <= box[2] + tol and min(ys) >= box[1] - tol and max(ys) <= box[3] + tol


def fit_count(stl, ini, tmp, box, upto):
    """Most copies (≤ upto) the slicer's arrange puts on the bed — it exports copies off the bed without an error,
    so the printed paths are checked against the bed outline. Binary search; the arrange is close to monotone."""
    lo, hi = 1, upto + 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        g = os.path.join(tmp, f"fit{mid}.gcode")
        ok, _ = slice_stl(stl, ini, g, ["--duplicate", str(mid)])
        if ok and fits_on_bed(g, box):
            lo = mid
        else:
            hi = mid
        if os.path.exists(g):
            os.remove(g)
    return lo


def draw(segs, out, title, by="type", width_mm=0.45):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import LineCollection
    fig, ax = plt.subplots(figsize=(9, 9), dpi=160)
    if not segs:
        plt.close(fig)
        return False
    xs = [s[0] for s in segs] + [s[2] for s in segs]; ys = [s[1] for s in segs] + [s[3] for s in segs]
    span = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    lw = max(0.3, width_mm / span * 9 * 72 * 0.9)          # the extrusion width at the figure's scale
    if by == "type":
        groups = {}
        for s in segs:
            groups.setdefault(s[5], []).append([(s[0], s[1]), (s[2], s[3])])
        for t, lines in groups.items():
            ax.add_collection(LineCollection(lines, colors=TYPE_COLOURS.get(t, "#1f77b4"), linewidths=lw,
                                             capstyle="round", label=t))
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.08), ncol=4, fontsize=7, frameon=False)
    else:   # by height: the top layer darkest
        zs = sorted({s[4] for s in segs}); cmap = matplotlib.colormaps["viridis"]
        norm = matplotlib.colors.Normalize(min(zs), max(zs) if len(zs) > 1 else min(zs) + 1)
        for zz in zs:
            lines = [[(s[0], s[1]), (s[2], s[3])] for s in segs if s[4] == zz]
            ax.add_collection(LineCollection(lines, colors=[cmap(norm(zz))], linewidths=lw, capstyle="round"))
        fig.colorbar(matplotlib.cm.ScalarMappable(norm=norm, cmap=cmap), ax=ax, shrink=0.6, label="layer height Z (mm)")
    ax.set_xlim(min(xs) - 2, max(xs) + 2); ax.set_ylim(min(ys) - 2, max(ys) + 2)
    ax.set_aspect("equal"); ax.grid(True, linewidth=0.3); ax.set_xlabel("X (mm, bed)"); ax.set_ylabel("Y (mm, bed)")
    ax.set_title(title, fontsize=9)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    fig.tight_layout(); fig.savefig(out); plt.close(fig)
    return True


# ----------------------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stl", nargs="?")
    ap.add_argument("--printer", default="MK4S", help="short name (MK4S, MK4, MK3S, MINI, XL, XL2, XL5) or a bundle [printer:] name")
    ap.add_argument("--print", dest="print_", default=None, help="print preset of the bundle (default: the printer's 0.20mm SPEED)")
    ap.add_argument("--filament", default=None, help='filament preset, e.g. "Generic PLA @PG" (default: Prusament PETG)')
    ap.add_argument("--setting", action="append", default=[], help="key=value on top of the presets and the defaults")
    ap.add_argument("--bundle", default=None, help="PrusaResearch.ini (default: the installed one)")
    ap.add_argument("--fit", type=int, default=0, metavar="N", help="how many copies fit on one plate, up to N")
    ap.add_argument("--layer-view", type=float, default=None, metavar="Z")
    ap.add_argument("--top-view", type=float, default=None, metavar="Z")
    ap.add_argument("--out", default=None, help="folder for the figures and the JSON (default: docs/verification/export next to the STL's package)")
    ap.add_argument("--keep-gcode", default=None, metavar="PATH", help="also save the G-code here (never inside the package)")
    ap.add_argument("--list-printers", action="store_true")
    a = ap.parse_args(argv)

    bundle = a.bundle or next((b for b in BUNDLES if os.path.exists(b)), None)
    if not shutil.which("prusa-slicer") or not bundle:
        print("FAIL: prusa-slicer or its vendor bundle not found — bash scripts/install_openscad.sh --with-slicer")
        return 2
    if a.list_printers:
        names = sorted(n for k, n in load_bundle(bundle) if k == "printer" and not n.startswith("*"))
        print("\n".join(names)); return 0
    if not a.stl:
        ap.error("give the STL")
    preset = PRINTERS.get(a.printer.upper().replace(" ", "").replace("-", "").replace("+", ""))
    if not preset and not a.print_:   # e.g. a printer newer than the installed bundle (CORE One in PrusaSlicer 2.7)
        print(f"SKIP: no preset for printer {a.printer!r} here (short names: {', '.join(PRINTERS)}) — give --print and "
              "--filament with the bundle's printer name (--list-printers), or slice by hand in a current PrusaSlicer (T15)")
        return 3
    printer, print_, filament = preset if preset else (a.printer, None, None)
    print_ = a.print_ or print_
    filament = a.filament or filament or "Prusament PETG @PG"
    settings = dict(s.split("=", 1) for s in a.setting)
    try:
        cfg = compose(bundle, printer, print_, filament, settings)
    except (KeyError, ValueError) as e:
        print(f"FAIL: {e}"); return 2

    stl = os.path.abspath(a.stl)
    pkg = os.path.dirname(os.path.dirname(stl)) if os.path.basename(os.path.dirname(stl)) in ("stl", "view_only") else os.path.dirname(stl)
    out_dir = a.out or os.path.join(pkg, "docs", "verification", "export")
    stem = os.path.splitext(os.path.basename(stl))[0]
    tmp = tempfile.mkdtemp(prefix="slice_")
    try:
        ini = os.path.join(tmp, "profile.ini"); write_ini(cfg, ini)
        gcode = os.path.join(tmp, stem + ".gcode")
        ok, log = slice_stl(stl, ini, gcode)
        res = {"stl": a.stl, "printer": printer, "print": print_, "filament": filament,
               "settings": {k: cfg[k] for k in sorted(set(DEFAULTS) | set(settings)) if k in cfg},
               "sliced": ok, "warnings": warnings_of(log)}
        if not ok:
            print(f"FAIL slicing {a.stl}:\n  " + "\n  ".join(warnings_of(log) or log.strip().splitlines()[-5:]))
            res["log_tail"] = log.strip().splitlines()[-10:]
        else:
            res.update(footer(gcode))
            import trimesh
            part, b = sorted(trimesh.load(stl, force="mesh").extents[:2]), bed_box(cfg)
            bed = sorted((b[2] - b[0], b[3] - b[1]))
            too_big = part[0] > bed[0] + 0.01 or part[1] > bed[1] + 0.01
            if too_big:   # the slicer exports it without a word
                res["warnings"].insert(0, f"outside the bed: the part ({part[1]:.0f} x {part[0]:.0f} mm) is larger than the "
                                          f"bed of this printer ({bed[1]:g} x {bed[0]:g} mm)")
            print(f"{os.path.basename(a.stl)}: {res.get('grams', '?')} g, {res.get('time', '?')}  "
                  f"({printer} / {print_} / {filament}; {cfg['layer_height']} mm layers, {cfg['perimeters']} perimeters, "
                  f"{cfg['fill_density']} infill)")
            if printer.startswith("Original Prusa MK4 Input Shaper") and a.printer.upper() == "MK4S":
                print("  (MK4S estimated with the MK4 Input Shaper profile of PrusaSlicer 2.7 — same bed, similar speeds)")
            for w in res["warnings"]:
                print("  slicer:", w)
            if a.layer_view is not None or a.top_view is not None:
                zs = layer_heights(gcode_paths(gcode))
                if a.layer_view is not None and zs:
                    zl = min(zs, key=lambda zz: abs(zz - a.layer_view))
                    path = os.path.join(out_dir, f"{stem}_gcode_layer_z{zl:g}.png")
                    draw(gcode_paths(gcode, zl, zl), path, f"{stem} — G-code layer at Z {zl:g} mm "
                         f"({cfg['perimeters']} perimeters, {cfg['fill_density']} infill)")
                    res["layer_view"] = path; print("  layer view:", path)
                if a.top_view is not None:
                    segs = gcode_paths(gcode, a.top_view, None)
                    path = os.path.join(out_dir, f"{stem}_gcode_top_from_z{a.top_view:g}.png")
                    if draw(segs, path, f"{stem} — G-code from Z {a.top_view:g} mm up, seen from above (arcs included)", by="height"):
                        res["top_view"] = path; print("  top view:", path)
                    else:
                        print(f"  top view: no extrusion at or above Z {a.top_view:g} mm")
            if a.fit > 1:
                fit = 0 if too_big else fit_count(stl, ini, tmp, bed_box(cfg), a.fit)
                res["fit_per_plate"] = fit
                print(f"  {fit} cop{'y' if fit == 1 else 'ies'} fit on one plate (arranged by the slicer, tried up to {a.fit})")
        os.makedirs(out_dir, exist_ok=True)
        jpath = os.path.join(out_dir, f"{stem}_slice.json")
        json.dump(res, open(jpath, "w"), indent=1)
        if a.keep_gcode and ok:
            shutil.copy(gcode, a.keep_gcode)
        return 0 if ok else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
