#!/usr/bin/env python3
"""section_from_stl.py — a section drawing straight from the exported STL (MSF "3D Printing for All").

Cuts the mesh with a plane and draws the cut faces filled, on a millimetre grid, with the thinnest wall
marked. Exact (it is the STL that will be printed), fast (no OpenSCAD render), and the picture the README,
the design review and the structural review (T24) need: where the material is, where it is thin, how the
layers run. Z cuts are plan views (the layers lie in the picture); X and Y cuts are side views (layers
horizontal — the build direction points up the page).

Several STLs in one picture (an assembled view, a mold with its core) get one colour each and a legend; the
outline and the holes of every cut are oriented before drawing, so holes stay open whatever order the mesh gives.
--window shows a close-up — one for each point the requester raised (design review, §2.3).

Usage
  python3 section_from_stl.py part.stl --z 10 --out img/part_section_z10.png
  python3 section_from_stl.py part.stl --x 0  --out img/part_section_x0.png --title "Through the tab"
  python3 section_from_stl.py part.stl --y 5  --min-wall 1.6
  python3 section_from_stl.py stl/view_only/mold_assembly_v1.0.stl stl/core_v1.0.stl --x 0 --labels mold,core
  python3 section_from_stl.py part.stl --y 0 --window=-20,-8,50,64 --out img/part_closeup_lip.png   (with "=" for negative values)
Exit code 1 when the plane misses every part.
"""
import argparse
import os
import sys

import numpy as np

sys.dont_write_bytecode = True


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stl", nargs="+")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--z", type=float); g.add_argument("--x", type=float); g.add_argument("--y", type=float)
    ap.add_argument("--out", default=None, help="default: <stl stem>_section_<axis><value>.png next to the STL")
    ap.add_argument("--title", default="")
    ap.add_argument("--min-wall", type=float, default=1.6, help="walls thinner than this are marked red")
    ap.add_argument("--labels", default="", help="comma list of names for the legend, one per STL")
    ap.add_argument("--window", default="", help="close-up: h0,h1,v0,v1 in the picture axes, mm; write --window=-20,-8,50,64 for negative values")
    a = ap.parse_args(argv)

    import trimesh
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.path import Path
    from matplotlib.patches import PathPatch

    axis, val = [(k, getattr(a, k)) for k in ("z", "x", "y") if getattr(a, k) is not None][0]
    normal = {"x": [1, 0, 0], "y": [0, 1, 0], "z": [0, 0, 1]}[axis]
    origin = [val if axis == "x" else 0, val if axis == "y" else 0, val if axis == "z" else 0]
    view = {"z": (0, 1, "X (mm)", "Y (mm)"), "y": (0, 2, "X (mm)", "Z (mm) — build direction"),
            "x": (1, 2, "Y (mm)", "Z (mm) — build direction")}[axis]
    from shapely.geometry.polygon import orient
    colours = ["#d9d9d9", "#9ecae1", "#fdd0a2", "#c7e9c0", "#dadaeb", "#fcbba1"]
    labels = [x.strip() for x in a.labels.split(",")] if a.labels else [os.path.basename(f) for f in a.stl]

    fig, ax = plt.subplots(figsize=(8, 8), dpi=150)
    thin = None
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from check_stl import wall_thickness
    drawn = 0
    for k, path in enumerate(a.stl):
        mesh = trimesh.load(path, force="mesh")
        sec = mesh.section(plane_origin=origin, plane_normal=normal)
        if sec is None:
            print(f"no material of {os.path.basename(path)} at {axis} = {val} mm (it spans {np.round(mesh.bounds, 1).tolist()})")
            continue
        planar, to_3d = sec.to_2D()
        to_3d = np.asarray(to_3d)

        def proj(coords, to_3d=to_3d):
            c = np.asarray(coords)
            p3 = (to_3d @ np.column_stack([c, np.zeros(len(c)), np.ones(len(c))]).T).T[:, :3]
            return p3[:, [view[0], view[1]]]

        first = True
        for poly in planar.polygons_full:
            if poly.area < 0.01:
                continue
            poly = orient(poly, sign=1.0)       # outline counter-clockwise, holes clockwise: holes stay open
            rings = [proj(poly.exterior.coords)] + [proj(r.coords) for r in poly.interiors]
            verts = np.vstack(rings)
            codes = np.concatenate([[Path.MOVETO] + [Path.LINETO] * (len(r) - 2) + [Path.CLOSEPOLY] for r in rings])
            ax.add_patch(PathPatch(Path(verts, codes), facecolor=colours[k % len(colours)], edgecolor="black", linewidth=1.2,
                                   label=labels[k] if first and len(a.stl) > 1 and k < len(labels) else None))
            first = False
            drawn += 1
            t, at, _ = wall_thickness(poly)
            if at is not None and (thin is None or t < thin[0]):
                thin = (t, proj([at])[0])
    if drawn == 0:
        plt.close(fig)
        return 1
    ax.set_aspect("equal"); ax.autoscale_view(); ax.grid(True, linewidth=0.3)
    if a.window:
        h0, h1, v0, v1 = (float(x) for x in a.window.split(","))
        ax.set_xlim(h0, h1); ax.set_ylim(v0, v1)
    if len(a.stl) > 1:
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.08), ncol=3, fontsize=8, frameon=False)
    ax.set_xlabel(view[2]); ax.set_ylabel(view[3])
    if thin:
        colour = "red" if thin[0] < a.min_wall - 0.05 else "tab:blue"
        ax.plot(*thin[1], "o", color=colour, markersize=8)
        ax.annotate(f"thinnest wall {thin[0]:.2f} mm", thin[1], textcoords="offset points", xytext=(10, 10), color=colour)
    ax.set_title(a.title or f"{', '.join(os.path.basename(f) for f in a.stl)} — section at {axis.upper()} = {val:g} mm (cut faces filled)")
    out = a.out or os.path.splitext(a.stl[0])[0] + f"_section_{axis}{val:g}.png"
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    fig.savefig(out, bbox_inches="tight", metadata={"Software": None})
    print(f"section written to {out}" + (f" — thinnest wall {thin[0]:.2f} mm" if thin else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
