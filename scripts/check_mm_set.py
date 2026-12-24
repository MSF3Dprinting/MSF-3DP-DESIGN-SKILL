#!/usr/bin/env python3
"""check_mm_set.py — check a multi-material colour set against its single-body version (MSF "3D Printing for All").

An item printed in several colours ships as a pair (references/compatibility-and-markings.md §9.3): one single-body
STL for colour changes by height on one toolhead, and one STL per colour, all in one shared frame, for a printer
with several toolheads. Each colour piece floats in that frame (only the lowest band touches the bed), so the
per-file print checks would fail it by design — check_stl.py --mm-piece checks a piece's mesh and size only, and
this script checks the set:
  - every piece is a closed solid with positive volume
  - the set sits on the bed (its lowest point at Z = 0)
  - no two pieces overlap (exact booleans with manifold3d; without it a point-sampling estimate)
  - the pieces together are the single body: the volumes match (default 0.5 %) and nothing of the body is left
    uncovered by the pieces (exact with manifold3d)
Print checks (overhangs, bridges, islands, sections) run on the single body with check_stl.py as usual.

Usage
  python3 check_mm_set.py stl/medal_red_v1.0.stl stl/medal_white_v1.0.stl --whole stl/medal_v1.0.stl
  python3 check_mm_set.py stl/flag_*.stl --whole stl/flag_v1.0.stl --json docs/verification/export/flag_mm_set.json
Exit code 1 when any check fails.
"""
import argparse
import itertools
import json
import os
import sys

import numpy as np

sys.dont_write_bytecode = True


def load(path):
    import trimesh
    return trimesh.load(path, force="mesh")


def to_manifold(mesh):
    import manifold3d
    m = manifold3d.Manifold(manifold3d.Mesh(vert_properties=np.asarray(mesh.vertices, dtype=np.float32),
                                            tri_verts=np.asarray(mesh.faces, dtype=np.uint32)))
    return m


def overlap_volume(a, b, ma=None, mb=None, samples=20000):
    """Volume shared by two pieces: exact with manifold3d, else estimated from points sampled inside a."""
    if ma is not None and mb is not None:
        return float((ma ^ mb).volume())
    lo = np.maximum(a.bounds[0], b.bounds[0]); hi = np.minimum(a.bounds[1], b.bounds[1])
    if np.any(hi <= lo):
        return 0.0
    import trimesh
    pts = trimesh.sample.volume_mesh(a, samples)
    if len(pts) == 0:
        return 0.0
    return float(b.contains(pts).mean() * a.volume)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pieces", nargs="+", help="one STL per colour, all in the same frame")
    ap.add_argument("--whole", default=None, help="the single-body STL of the same item")
    ap.add_argument("--vol-tol", type=float, default=0.5, help="allowed volume difference, %% (default 0.5)")
    ap.add_argument("--overlap-tol", type=float, default=0.01, help="allowed shared volume between two pieces, mm³")
    ap.add_argument("--json", default="")
    a = ap.parse_args(argv)
    try:
        import manifold3d  # noqa: F401
        exact = True
    except ImportError:
        exact = False
    res = {"pieces": [], "fail": [], "warn": [], "exact": exact}
    meshes = []
    for p in a.pieces:
        m = load(p)
        ok = bool(m.is_watertight) and m.volume > 0
        res["pieces"].append({"file": p, "watertight": bool(m.is_watertight), "volume": round(float(m.volume), 2) if m.is_watertight else None,
                              "min_z": round(float(m.bounds[0][2]), 3)})
        if not ok:
            res["fail"].append(f"{os.path.basename(p)}: not a closed solid with positive volume")
        meshes.append(m)
    mans = [to_manifold(m) if exact and m.is_watertight else None for m in meshes]
    lowest = min(float(m.bounds[0][2]) for m in meshes)
    res["set_min_z"] = round(lowest, 3)
    if abs(lowest) > 0.01:
        res["fail"].append(f"the set's lowest point is at Z = {lowest:.3f} mm, not on the bed")
    for (i, a_), (j, b_) in itertools.combinations(enumerate(meshes), 2):
        v = overlap_volume(a_, b_, mans[i], mans[j])
        if v > a.overlap_tol:
            res["fail"].append(f"{os.path.basename(a.pieces[i])} and {os.path.basename(a.pieces[j])} overlap by {v:.3f} mm³ "
                               "— the colours must share faces, not volume")
    total = sum(float(m.volume) for m in meshes if m.is_watertight)
    res["pieces_volume"] = round(total, 2)
    if a.whole:
        w = load(a.whole)
        res["whole"] = {"file": a.whole, "watertight": bool(w.is_watertight), "volume": round(float(w.volume), 2) if w.is_watertight else None}
        if not w.is_watertight:
            res["fail"].append(f"{os.path.basename(a.whole)}: not a closed solid")
        else:
            diff = 100.0 * (total - w.volume) / w.volume
            res["volume_difference_pct"] = round(diff, 3)
            if abs(diff) > a.vol_tol:
                res["fail"].append(f"the pieces hold {total:.1f} mm³, the single body {w.volume:.1f} mm³ ({diff:+.2f} %) — the pair "
                                   "does not match (a colour missing, a band height that differs, a sealed void)")
            if exact and all(m is not None for m in mans):
                u = mans[0]
                for m in mans[1:]:
                    u = u + m
                left = float((to_manifold(w) - u).volume())
                extra = float((u - to_manifold(w)).volume())
                res["uncovered_mm3"], res["outside_mm3"] = round(left, 3), round(extra, 3)
                if left > a.overlap_tol or extra > a.overlap_tol:
                    res["fail"].append(f"the pieces and the single body differ in place: {left:.3f} mm³ of the body not covered, "
                                       f"{extra:.3f} mm³ of the pieces outside it")
    else:
        res["warn"].append("no --whole given: the pair is not compared (export the single-body version too)")
    if not exact:
        res["warn"].append("manifold3d is not installed: overlaps estimated by sampling (pip install manifold3d)")
    res["ok"] = not res["fail"]
    for p in res["pieces"]:
        print(f"  piece {os.path.basename(p['file'])}: volume {p['volume']} mm³, lowest Z {p['min_z']}")
    if a.whole and "volume_difference_pct" in res:
        print(f"  pieces {res['pieces_volume']} mm³ against the single body {res['whole']['volume']} mm³ ({res['volume_difference_pct']:+.3f} %)")
    for wmsg in res["warn"]:
        print("  WARN:", wmsg)
    for f in res["fail"]:
        print("  FAIL:", f)
    print("  RESULT:", "PASS" if res["ok"] else "FAIL", f"— colour set of {len(meshes)} piece(s)")
    if a.json:
        os.makedirs(os.path.dirname(os.path.abspath(a.json)), exist_ok=True)
        json.dump(res, open(a.json, "w"), indent=1)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
