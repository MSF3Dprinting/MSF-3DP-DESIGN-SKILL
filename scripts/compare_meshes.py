#!/usr/bin/env python3
"""compare_meshes.py — are two exports the same mesh? (MSF "3D Printing for All")

A change that only touches documentation, Customizer widgets or comments must not change a single triangle.
When every exported STL is identical to the verified version, the earlier sweep and checks carry over
(references/verification.md) — no need to run them again. Triangles are compared after sorting (vertex
order and face order do not matter), with a tolerance of 1e-4 mm.
When the triangles differ but the solid does not — same volume, area and bounds, and every vertex and face
centre of each mesh lies on the other's surface (within 0.001 mm) — the pair is reported as SAME geometry,
different triangulation (an engine or a boolean order re-split coplanar faces): the sweep and the geometric
checks carry over; run check_stl.py on that file again (seconds) for watertightness, bodies and specks.

Usage
  python3 compare_meshes.py old.stl new.stl
  python3 compare_meshes.py old_stl/ new_stl/        # every .stl present in both folders
Exit code 0 when every pair is identical or the same geometry, 1 otherwise.
"""
import argparse
import os
import sys

import numpy as np


def canonical(path):
    import trimesh
    m = trimesh.load(path, force="mesh", process=False)
    tris = np.round(m.triangles.astype(np.float64), 4)                 # (n, 3, 3)
    # sort the three vertices inside each triangle, then the triangles
    tris = np.array([t[np.lexsort(t.T[::-1])] for t in tris])
    flat = tris.reshape(len(tris), -1)
    flat = flat[np.lexsort(flat.T[::-1])]
    return m, flat


def surface_distance(pa, pb):
    """Largest distance from the vertices and face centres of each mesh to the surface of the other."""
    from trimesh.proximity import closest_point
    d = 0.0
    for m, other in ((pa, pb), (pb, pa)):
        pts = np.vstack([m.vertices, m.triangles_center])
        _, dist, _ = closest_point(other, pts)
        d = max(d, float(np.max(dist)))
    return d


def compare(a, b, tol=1e-3):
    """Returns (verdict, message): "identical", "geometry" (same solid, other triangles) or "different"."""
    ma, fa = canonical(a)
    mb, fb = canonical(b)
    if fa.shape == fb.shape and np.allclose(fa, fb, atol=1e-4):
        return "identical", f"identical ({len(fa)} triangles)"
    import trimesh
    pa, pb = trimesh.load(a, force="mesh"), trimesh.load(b, force="mesh")   # merged vertices, for the volume
    va = pa.volume if pa.is_watertight else float("nan")
    vb = pb.volume if pb.is_watertight else float("nan")
    facts = (f"triangles {len(fa)} vs {len(fb)}, volume {va:.2f} vs {vb:.2f} mm³, "
             f"size {np.round(ma.extents, 2)} vs {np.round(mb.extents, 2)}")
    same_solid = (pa.is_watertight and pb.is_watertight
                  and abs(va - vb) <= max(1e-4, 1e-6 * abs(va))
                  and abs(pa.area - pb.area) <= max(1e-4, 1e-6 * pa.area)
                  and float(np.max(np.abs(pa.bounds - pb.bounds))) <= tol)
    if same_solid:
        d = surface_distance(pa, pb)
        if d <= tol:
            return "geometry", (f"same geometry, different triangulation ({facts}, surface distance {d:.1g} mm) — the "
                                "checks carry over; run check_stl.py on this file again for watertightness and specks")
    return "different", "different: " + facts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("a"); ap.add_argument("b")
    x = ap.parse_args(argv)
    if os.path.isdir(x.a) and os.path.isdir(x.b):
        names = sorted(set(f for f in os.listdir(x.a) if f.lower().endswith(".stl")) & set(os.listdir(x.b)))
        only = sorted(set(f for f in os.listdir(x.a) + os.listdir(x.b) if f.lower().endswith(".stl")) - set(names))
        pairs = [(os.path.join(x.a, n), os.path.join(x.b, n)) for n in names]
    else:
        missing = [p for p in (x.a, x.b) if not os.path.isfile(p)]
        if missing:
            print("FAIL: not found (give two STL files or two folders): " + ", ".join(missing))
            return 1
        pairs, only = [(x.a, x.b)], []
    ok, retri = True, []
    for pa, pb in pairs:
        verdict, msg = compare(pa, pb)
        ok &= verdict != "different"
        if verdict == "geometry":
            retri.append(os.path.basename(pb))
        print(("DIFF  " if verdict == "different" else "SAME  ") + os.path.basename(pb) + "  " + msg)
    for n in only:
        ok = False
        print(f"ONLY  {n} is in one folder only")
    if not ok:
        print("RESULT: meshes changed — run the checks again")
    elif retri:
        print(f"RESULT: same geometry — earlier checks carry over; {len(retri)} file(s) re-triangulated: run check_stl.py on "
              f"{', '.join(retri)} again")
    else:
        print("RESULT: all identical — earlier checks carry over")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
