#!/usr/bin/env python3
"""check_stl.py — universal printability checks for any STL (MSF "3D Printing for All").

Works on any part: it reads only the mesh, never the design. Checks (workflow §10.1):
  T4  watertight / winding / volume / body count, closed voids counted apart from the bodies
      + zero-area faces counted in the file as shipped (before any repair; R15)
  T5  bounding box vs --max-size, or the build volume of --printer (default: the MSF 200 mm rule)
  T6  sits on Z = 0, bed-contact % of the footprint        T7  sloped overhangs (angle from vertical)
  T8  horizontal downward faces above the bed: ledges, bridges with their span from the supported edges,
      faces with nothing below; islands (material that starts in mid-air, traced layer by layer)
  T19 sections: piece count + wall thickness, flags inside classified zones recorded with their reason
  plus a size budget (triangles, file size) and a slender-part warning (brim ears)

Usage
  python3 check_stl.py part.stl [more.stl ...] [options]
  python3 check_stl.py part.stl --sections 5,12.5,30 --min-wall 1.6
  python3 check_stl.py part.stl --allow-bridges --json report.json
  python3 check_stl.py plate.stl --expect-bodies 2                # an "all parts" print plate
  python3 check_stl.py assembly.stl --view-only --expect-bodies 2  # assembled view: not a print file
  python3 check_stl.py part.stl --min-area 0.02                   # second overhang pass: small ledges, thin sheets
  python3 check_stl.py shelf.stl --printer XL                     # the brief names a bigger printer
  python3 check_stl.py holder.stl --zones holder_zones.json --variant holder   # classified exceptions (T19)

Options
  --limit 45          overhang limit, degrees from vertical (60 only where the brief allows it)
  --tol 0.05          angle tolerance (float32 STL rounding puts exact 45° faces at 45.02°)
  --min-area 0.5      ignore facets smaller than this (mm²) in the overhang report; run a second pass
                      with --min-area 0.02 to catch small ledges and thin sheets
  --sliver 0.001      facets below this area are CGAL slivers and always ignored
  --bed-tol 0.05      a vertex within this height of the lowest point counts as on the bed
  --max-size 200      maximum size per axis (mm) instead of the 200 mm rule; with --printer both must hold
  --printer MK4S      check the build volume of this printer (MK4S, MK4, MK3S, MINI, XL, XL2, XL5,
                      COREONE); the footprint may turn on the bed
  --expect-bodies 1   number of separate bodies the STL should contain
  --expect-voids 0    closed voids inside the bodies (sealed slits the design wants); any other count fails
  --min-wall 1.6      wall thickness the sections must reach (mm)
  --sections z,z,..   heights at which to slice and measure walls: numbers (mm), NN% of the height,
                      top-D (D mm below the top face), or "auto" = every 2.5 mm from 0.3 mm plus 0.3 mm
                      below the top; a groove or slot lower than 2.5 mm can lie between two cuts: add its
                      height (auto,8.3). Heights outside the part are named; without any other the check uses auto
  --view-only         the STL is an assembled view, not a print file: only T4 (watertight, winding,
                      bodies) runs; the size limit, print position, overhangs and bridges are skipped (the
                      parts are printed one by one, so the assembly may be larger than the bed)
  --allow-bridges     documented bridges up to 10 mm do not fail the check (they are still listed); a longer one
                      and a face with no material below any of its edges always fail
  --ledge 1.5         a horizontal downward region overhanging its supported edge by at most this (mm) is a
                      ledge (a chamfer step, a set-back edge): printable, listed only
  --no-islands        skip the island trace; --layer-h 0.2 sets its layer height
  --zones FILE        classified exception zones (JSON list of {"variant", "z": [z0, z1], "x", "y", "reason"};
                      only z is required): a wall flag inside a zone is recorded with its reason, not failed
  --variant NAMES     the names this STL answers to, comma-separated (variant name, part value), to pick zones
  --mm-piece          one colour piece of a multi-material set: mesh and size only (check_mm_set.py checks the set)
  --single-piece      a section with more than one piece is a failure (default: a warning, because
                      legs and separate walls legitimately give several pieces)
  --json FILE         also write the results as JSON
  --quiet             one summary line per file
Needs trimesh, numpy, scipy, shapely, rtree and networkx (sections). A section that cannot be computed is
a failure, never a silent pass. Exit code 1 when any check fails, so export.sh can stop.
"""
import argparse
import json
import math
import sys

import numpy as np

try:
    import trimesh
except ImportError:  # pragma: no cover
    sys.exit("check_stl.py needs trimesh:  pip install trimesh numpy scipy shapely rtree --break-system-packages")


# ----------------------------------------------------------------------------- helpers
def footprint_area(points_xy):
    """Area of the convex hull of the XY points (the part's footprint)."""
    try:
        from scipy.spatial import ConvexHull
        pts = np.unique(np.round(points_xy, 4), axis=0)
        if len(pts) < 3:
            return 0.0
        return float(ConvexHull(pts).volume)  # in 2D, .volume is the area
    except Exception:
        return 0.0


def wall_thickness(poly, max_probe=20.0, spacing=0.5, corner_ratio=4.0, parallel_deg=20.0, mask=None):
    """Thickness of a section polygon measured along inward normals at boundary samples.

    Returns (min_thickness, (x, y), n_samples). Universal: no assumption about the shape.
    Each sample sits on one boundary segment, away from both of its ends, and casts one ray along that segment's
    exact inward normal (shapely's orient(): exterior counter-clockwise, holes clockwise) to the first boundary it
    meets — exact ray-segment intersection (STRtree pairs, solved in numpy). A wall is material between two faces that are nearly parallel
    (within parallel_deg) or far apart along the outline: a hit on the same ring that is close to the sample along
    the ring (less than corner_ratio x the straight distance) on a face that meets the sample's face at a larger
    angle is a corner of the outline — a wedge tip, a grazing ray — and is left out. Knife edges sharper than
    parallel_deg still count. (Before v1.5 the normal came from a finite difference that could straddle a
    corner, and sharp corners read as 0.01-0.2 mm "walls".) mask(points) -> bool array keeps only some samples
    (the classified zones of the section check).
    """
    import shapely
    from shapely.geometry.polygon import orient

    poly = orient(poly, sign=1.0)
    rings = [poly.exterior] + list(poly.interiors)
    P, N, S, R = [], [], [], []
    A, E, SN, SR, SC = [], [], [], [], []           # every boundary segment: start, vector, inward normal, ring, start along ring
    ring_len = {}
    for ri, ring in enumerate(rings):
        c = np.asarray(ring.coords)[:, :2]
        seg = c[1:] - c[:-1]
        L = np.hypot(seg[:, 0], seg[:, 1])
        n_s = np.where(L > 1e-9, np.maximum(1, np.floor(L / spacing)), 0).astype(int)
        if n_s.sum() == 0:
            continue
        cum = np.concatenate([[0.0], np.cumsum(L)])
        ut = seg / np.where(L > 1e-12, L, 1.0)[:, None]
        ring_len[ri] = float(cum[-1])
        A.append(c[:-1]); E.append(seg); SN.append(np.stack([-ut[:, 1], ut[:, 0]], axis=1))
        SR.append(np.full(len(seg), ri)); SC.append(cum[:-1])
        k = np.repeat(np.arange(len(L)), n_s)                        # the segment of each sample
        j = np.concatenate([np.arange(m) for m in n_s if m > 0])     # its index along that segment
        t = (j + 0.5) / n_s[k]                                       # never on a segment end
        tang = seg[k] / L[k][:, None]
        P.append(c[k] + seg[k] * t[:, None])
        N.append(np.stack([-tang[:, 1], tang[:, 0]], axis=1))       # left normal = inward after orient()
        S.append(cum[k] + t * L[k])
        R.append(np.full(len(k), ri))
    if not P:
        return float("inf"), None, 0
    P, N, S, R = np.vstack(P), np.vstack(N), np.concatenate(S), np.concatenate(R)
    A, E, SN, SR, SC = np.vstack(A), np.vstack(E), np.vstack(SN), np.concatenate(SR), np.concatenate(SC)
    SL = np.hypot(E[:, 0], E[:, 1])
    if mask is not None:
        m = np.asarray(mask(P), bool)
        P, N, S, R = P[m], N[m], S[m], R[m]
        if len(P) == 0:
            return float("inf"), None, 0
    shapely.prepare(poly)
    keep = shapely.contains_xy(poly, P[:, 0] + N[:, 0] * 0.02, P[:, 1] + N[:, 1] * 0.02)
    P, N, S, R = P[keep], N[keep], S[keep], R[keep]
    if len(P) == 0:
        return float("inf"), None, 0
    # Each ray O + t·N (O = P + 0.01·N, 0 <= t <= max_probe - 0.01) against the segments A + u·E (0 <= u <= 1) it
    # crosses — the pairs come from an STRtree query, then t and u are solved in numpy: the nearest hit per ray, its
    # segment and where along the segment.
    O = P + N * 0.01
    t_hit = np.full(len(P), np.inf); g_hit = np.zeros(len(P), int); u_hit = np.zeros(len(P))
    tree = shapely.STRtree(shapely.linestrings(np.stack([A, A + E], axis=1)))
    ray_i, seg_i = tree.query(shapely.linestrings(np.stack([O, P + N * max_probe], axis=1)), predicate="intersects")
    if len(ray_i):
        o, dd, a, e = O[ray_i], N[ray_i], A[seg_i], E[seg_i]
        den = dd[:, 0] * e[:, 1] - dd[:, 1] * e[:, 0]
        w = a - o
        with np.errstate(divide="ignore", invalid="ignore"):
            tt = (w[:, 0] * e[:, 1] - w[:, 1] * e[:, 0]) / den
            uu = (w[:, 0] * dd[:, 1] - w[:, 1] * dd[:, 0]) / den
        ok = (np.abs(den) > 1e-12) & (tt >= -1e-9) & (uu >= -1e-9) & (uu <= 1 + 1e-9)   # parallel: its neighbour is hit
        ray_i, seg_i, tt, uu = ray_i[ok], seg_i[ok], np.maximum(tt[ok], 0.0), np.clip(uu[ok], 0, 1)
        order = np.lexsort((tt, ray_i))                              # by ray, nearest hit first
        first = order[np.unique(ray_i[order], return_index=True)[1]]
        t_hit[ray_i[first]], g_hit[ray_i[first]], u_hit[ray_i[first]] = tt[first], seg_i[first], uu[first]
    dist = np.full(len(P), np.inf)
    idx = np.nonzero(np.isfinite(t_hit))[0]
    if len(idx):
        d = t_hit[idx] + 0.01                                        # from the sample to its nearest hit
        g = g_hit[idx]
        on_ring = SR[g] == R[idx]
        along = np.abs(S[idx] - (SC[g] + u_hit[idx] * SL[g]))
        RL = np.array([ring_len.get(r, 0.0) for r in range(len(rings))])
        along = np.minimum(along, RL[R[idx]] - along)
        facing = (N[idx] * SN[g]).sum(axis=1)                       # -1 for parallel opposite faces
        corner = on_ring & (along < corner_ratio * d) & (facing > -np.cos(np.radians(parallel_deg)))
        dist[idx] = np.where(corner, np.inf, d)
    i = int(np.argmin(dist))
    if not np.isfinite(dist[i]):
        return float("inf"), None, len(P)
    return float(dist[i]), (round(float(P[i, 0]), 2), round(float(P[i, 1]), 2)), len(P)


def clear_plane(mesh, axis, at):
    """The place `at` of a section along an axis (0, 1, 2), moved a hair when corners of the mesh lie exactly on it: such
    a cut can lose pieces, fill holes and show walls of 0.02 mm. The larger side of a step in the part stays the one shown."""
    v = mesh.vertices[:, axis]
    step = 0.0007 if at < v.max() - 0.001 else -0.0007
    for _ in range(50):
        if np.abs(v - at).min() >= 1e-4:
            break
        at += step
    return at


def _in_zone(zone, P):
    m = np.ones(len(P), bool)
    for k, col in (("x", 0), ("y", 1)):
        if zone.get(k):
            m &= (P[:, col] >= zone[k][0] - 1e-6) & (P[:, col] <= zone[k][1] + 1e-6)
    return m


def section_report(mesh, z, min_wall, zones=()):
    """Slice at z: number of pieces, area, minimum wall thickness outside the classified zones, and each zone's own
    minimum with its reason. Any problem is returned as "error"."""
    try:
        import networkx  # noqa: F401  (trimesh needs it to close section polygons)
    except ImportError:
        return {"z": z, "error": "sections need the Python package networkx: pip install networkx (scripts/install_openscad.sh installs it)"}
    cut = clear_plane(mesh, 2, z)
    try:
        sec = mesh.section(plane_origin=[0, 0, cut], plane_normal=[0, 0, 1])
    except Exception as e:  # pragma: no cover
        return {"z": z, "error": str(e)}
    if sec is None:
        return {"z": z, "pieces": 0, "area": 0.0, "min_wall": None, "note": "no material at this height"}
    try:
        T = np.eye(4); T[2, 3] = -cut                # 3D -> 2D keeps part X and Y, so zones and locations need no transform
        planar, _ = sec.to_2D(to_2D=T)
        polys = planar.polygons_full
    except Exception as e:  # pragma: no cover
        return {"z": z, "error": f"section could not be closed: {e}"}
    polys = [p for p in polys if p.area > 0.01]
    if not polys:
        return {"z": z, "pieces": 0, "area": 0.0, "min_wall": None, "note": "no material at this height"}

    def worst_of(mask):
        w = (float("inf"), None)
        for p in polys:
            t, at, _ = wall_thickness(p, mask=mask)
            if t < w[0]:
                w = (t, at)
        return w
    outside = (lambda P: ~np.any([_in_zone(zn, P) for zn in zones], axis=0)) if zones else None
    worst = worst_of(outside)
    classified = []
    for zn in zones:
        t, at = worst_of(lambda P, zn=zn: _in_zone(zn, P))
        if at is not None and t < min_wall - 0.05:
            classified.append({"z": z, "min_wall": round(t, 2), "at": at, "reason": zn.get("reason", "(no reason given)"),
                               "zone": {k: zn[k] for k in ("variant", "x", "y", "z") if k in zn}})
    mw = None if worst[1] is None else round(worst[0], 2)
    return {
        "z": z,
        "pieces": len(polys),
        "area": round(sum(p.area for p in polys), 2),
        "min_wall": mw,
        "min_wall_at": worst[1],
        "wall_ok": (mw is None) or (mw >= min_wall - 0.05),
        "classified": classified,
    }


def section_heights(spec, height):
    """Parse --sections: numbers (mm), NN% of the height, top-D, or auto."""
    zs = []
    for tok in [t.strip() for t in spec.split(",") if t.strip()]:
        if tok == "auto":
            z = 0.3
            while z < height - 0.3:
                zs.append(round(z, 2)); z += 2.5
            zs.append(round(height - 0.3, 2))
        elif tok.endswith("%"):
            zs.append(round(height * float(tok[:-1]) / 100.0, 2))
        elif tok.startswith("top-"):
            zs.append(round(height - float(tok[4:]), 2))
        else:
            zs.append(float(tok))
    return sorted(set(z for z in zs if 0 < z < height))


# ----------------------------------------------------------------------------- sizes, zones, sections in XY
PRINTER_BEDS = {   # build volume X, Y, Z in mm — --printer (or CHECK printer=) replaces the 200 mm MSF rule
    "MK4S": (250, 210, 220), "MK4": (250, 210, 220), "MK3S": (250, 210, 210), "MINI": (180, 180, 180),
    "XL": (360, 360, 360), "XL2": (360, 360, 360), "XL5": (360, 360, 360), "COREONE": (250, 220, 270)}


def size_problem(size, max_size=None, printer=None):
    """None when the part fits, else the reason. A named printer always checks its build volume (the footprint may turn on
    the bed), max_size every axis (print_plate() writes one itself); with neither the MSF rule holds — 200 mm on every axis."""
    if max_size is not None and max(size) > max_size + 1e-6:
        return f"size {size} exceeds {max_size:g} mm on an axis — split the part"
    if printer:
        bed = PRINTER_BEDS.get(printer.upper().replace(" ", "").replace("-", "").replace("+", ""))
        if bed is None:
            return f"unknown printer {printer!r} — one of {', '.join(PRINTER_BEDS)}"
        fx, fy = sorted(size[:2]); bx, by = sorted(bed[:2])
        if fx <= bx + 1e-6 and fy <= by + 1e-6 and size[2] <= bed[2] + 1e-6:
            return None
        return f"size {size} does not fit the {printer} build volume {list(bed)} mm — split the part"
    return None if max_size is not None or max(size) <= 200 + 1e-6 else f"size {size} exceeds 200 mm on an axis (MSF rule) — split the part, or name the printer"


def load_zones(path, variant=None):
    """Classified exception zones (T19 record): [{"variant": "holder", "z": [z0, z1], "x": [x0, x1], "y": [y0, y1],
    "reason": "..."}]; variant, x and y are optional. A wall flag inside a zone is recorded with its reason, not failed.
    variant: the names this STL answers to, comma-separated — export.sh gives the variant name and its part value,
    sweep.py the part value, so a zone written for "holder" applies to every variant that exports the holder."""
    if not path:
        return []
    zones = json.load(open(path, encoding="utf-8"))
    names = {v.strip() for v in variant.split(",")} if isinstance(variant, str) else set(variant or ())
    return [z for z in zones if not z.get("variant") or z.get("variant") in names]


def xy_section(mesh, z):
    """The material at height z as one shapely geometry in part X/Y (None when there is none)."""
    from shapely.ops import unary_union
    z = clear_plane(mesh, 2, z)
    sec = mesh.section(plane_origin=[0, 0, z], plane_normal=[0, 0, 1])
    if sec is None:
        return None
    T = np.eye(4); T[2, 3] = -z                       # 3D -> 2D: drop Z, keep X and Y as they are
    planar, _ = sec.to_2D(to_2D=T)
    polys = [p for p in planar.polygons_full if p.area > 1e-6]
    return unary_union(polys) if polys else None


def bridge_regions(mesh, faces_by_z, min_area, ledge):
    """Horizontal downward faces, grouped by height, as regions with their overhang — the farthest distance from a
    point of the region to an edge that has material just below it, where the slicer anchors the bridge — and their
    span, twice that (a bridge anchored on both sides). A region whose overhang is at most `ledge` is a ledge — a
    chamfer step, a set-back edge — printable and only listed; before v1.5 the longest extent was the "span", and a
    0.4 mm step round a part read as a bridge across all of it."""
    import shapely
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    out = []
    for z, faces in faces_by_z:
        tris = [Polygon(t[:, :2]) for t in mesh.triangles[faces]]
        u = unary_union([t for t in tris if t.area > 1e-9])
        if u.is_empty:
            continue
        below = xy_section(mesh, z - 0.05)
        for reg in getattr(u, "geoms", [u]):
            if reg.area < min_area:
                continue
            ext = np.array(reg.bounds[2:]) - np.array(reg.bounds[:2])
            support = reg.boundary.intersection(below.buffer(0.05)) if below is not None else None
            if support is None or support.is_empty or support.length < 0.05:
                reach = float("inf")
            else:
                step = max(0.05, min(0.5, math.sqrt(reg.area) / 40))
                xs = np.arange(reg.bounds[0], reg.bounds[2] + step, step)
                ys = np.arange(reg.bounds[1], reg.bounds[3] + step, step)
                gx, gy = np.meshgrid(xs, ys)
                inside = shapely.contains_xy(reg, gx.ravel(), gy.ravel())
                bnd = shapely.line_interpolate_point(reg.boundary, np.arange(0, reg.boundary.length, step))
                pts = np.vstack([np.column_stack([gx.ravel()[inside], gy.ravel()[inside]]), shapely.get_coordinates(bnd)])
                reach = float(np.max(shapely.distance(shapely.points(pts), support)))
            c = reg.representative_point()
            finite = math.isfinite(reach)
            out.append({"z": round(float(z), 2), "area": round(reg.area, 2),
                        "overhang": round(reach, 2) if finite else None, "span": round(2 * reach, 2) if finite else None,
                        "xy_extent": [round(float(ext[0]), 1), round(float(ext[1]), 1)], "at": [round(c.x, 1), round(c.y, 1)],
                        "kind": "unsupported" if not finite else "ledge" if reach <= ledge else "bridge"})
    return out


def island_candidates(mesh, bed_z, bed_tol=0.05, flat_tol=1e-3):
    """Local lowest points of the solid above the bed — the only places an island can start. A plateau of vertices
    (neighbours less than flat_tol apart in Z are joined) is a local low point when no edge leaves it downwards; it
    counts when the material is above it (vertex normals pointing down on average: a pocket floor points up) and it
    is above the bed. Exact and fast (one pass over the edges), so the layer trace of find_islands runs only for a
    part that has one."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    z = np.asarray(mesh.vertices)[:, 2]
    e = np.asarray(mesh.edges_unique)
    if len(e) == 0:
        return []
    flat = np.abs(z[e[:, 0]] - z[e[:, 1]]) < flat_tol
    n = len(z)
    _, lab = connected_components(coo_matrix((np.ones(int(flat.sum())), (e[flat, 0], e[flat, 1])), shape=(n, n)),
                                  directed=False)
    a, b = e[~flat, 0], e[~flat, 1]
    falls = np.zeros(lab.max() + 1, bool)
    falls[lab[np.where(z[a] > z[b], a, b)]] = True             # the plateau of the higher end has a way down
    used = np.zeros(lab.max() + 1, bool); used[lab[np.unique(e)]] = True
    zmin = np.full(lab.max() + 1, np.inf); np.minimum.at(zmin, lab, z)
    nz = np.zeros(lab.max() + 1); cnt = np.zeros(lab.max() + 1)
    np.add.at(nz, lab, np.asarray(mesh.vertex_normals)[:, 2]); np.add.at(cnt, lab, 1)
    keep = used & ~falls & (zmin > bed_z + bed_tol) & (nz / np.maximum(cnt, 1) < 0.5)
    return [round(float(zz), 2) for zz in sorted(zmin[keep])]


def find_islands(mesh, layer_h=0.2, min_area=0.05):
    """Material that starts in mid-air: layer by layer, a region is grounded when it rests on grounded material of
    the layer below (the first layer is on the bed); a region that does not starts or continues an island — a
    downward-pointing edge, a feature hanging from above. Reported once per island at the layer where it starts,
    when it grows to min_area."""
    from shapely.ops import unary_union
    lo, hi = float(mesh.bounds[0][2]), float(mesh.bounds[1][2])
    zs = np.arange(lo + layer_h / 2, hi, layer_h)
    if len(zs) < 2:
        return []
    paths = mesh.section_multiplane(plane_origin=[0, 0, lo], plane_normal=[0, 0, 1], heights=list(zs - lo))
    grounded, floating, found = None, [], {}
    for k, (z, p) in enumerate(zip(zs, paths)):
        polys = [g for g in (p.polygons_full if p is not None else []) if g.area > 1e-6]
        to3d = np.asarray(p.metadata.get("to_3D", np.eye(4))) if p is not None else np.eye(4)
        if k == 0:
            grounded, floating = (unary_union(polys) if polys else None), []
            continue
        g_now, f_now = [], []
        for g in polys:
            if grounded is not None and g.intersection(grounded).area > 1e-6:
                g_now.append(g)
                continue
            start = next((st for fp, st in floating if g.intersects(fp)), None)
            if start is None:
                c = g.representative_point()
                xyz = to3d @ np.array([c.x, c.y, 0.0, 1.0])
                start = (round(float(z), 2), round(float(xyz[0]), 1), round(float(xyz[1]), 1))
            f_now.append((g, start))
            if g.area >= min_area:
                rec = found.setdefault(start, {"z": start[0], "at": [start[1], start[2]], "area": 0.0})
                rec["area"] = round(max(rec["area"], g.area), 2)
        grounded = unary_union(g_now) if g_now else None
        floating = f_now
    return sorted(found.values(), key=lambda d: d["z"])


# ----------------------------------------------------------------------------- main check
def check_file(path, limit=45.0, tol=0.05, min_area=0.5, sliver=0.001, bed_tol=0.05,
               max_size=None, expect_bodies=1, min_wall=1.6, sections=(), allow_bridges=False,
               single_piece=False, view_only=False, max_triangles=60000, max_mb=3.0,
               printer=None, expect_voids=0, islands=True, layer_h=0.2, ledge=1.5, zones=None, variant=None,
               mm_piece=False):
    """sections: a list of heights (mm) or a --sections string (see section_heights). zones: a zones file path or
    a list (load_zones). mm_piece: one colour of a multi-material set — its print checks run on the whole set."""
    import os
    r = {"file": path, "fail": [], "warn": []}
    raw = trimesh.load(path, force="mesh", process=False)   # the file as shipped: nothing merged or repaired
    if raw.is_empty or len(raw.faces) == 0:
        r["fail"].append("empty mesh")
        return r
    r["zero_area_faces"] = int((raw.area_faces < 1e-6).sum())
    mesh = trimesh.load(path, force="mesh")

    r["triangles"] = int(len(mesh.faces))
    lo, hi = mesh.bounds
    ext = hi - lo
    r["size"] = [round(float(v), 2) for v in ext]
    r["min_z"] = round(float(lo[2]), 3)
    r["watertight"] = bool(mesh.is_watertight)
    r["winding_consistent"] = bool(mesh.is_winding_consistent)
    r["volume"] = round(float(mesh.volume), 2) if mesh.is_watertight else None
    try:
        parts = mesh.split(only_watertight=False)
        voids = [q for q in parts if q.is_watertight and q.volume < 0]     # a sealed cavity: an inward-facing shell
        r["bodies"], r["voids"] = int(len(parts) - len(voids)), int(len(voids))
    except Exception:
        r["bodies"], r["voids"] = None, None

    # T4
    if not r["watertight"]:
        r["fail"].append("not watertight (open edges or duplicated faces — check boolean hygiene, T4)")
    if r["bodies"] is not None and r["bodies"] != expect_bodies:
        r["fail"].append(f"{r['bodies']} bodies, expected {expect_bodies} (stray specks or a detached feature)")
    if r["voids"] is not None and r["voids"] > expect_voids:
        r["fail"].append(f"{r['voids']} sealed internal void(s), expected {expect_voids} — a closed cavity holds fluid and "
                         "escapes cleaning (§8.1); only designed slits are announced (CHECK expect_voids=N)")
    elif r["voids"] is not None and r["voids"] < expect_voids:
        r["fail"].append(f"{r['voids']} sealed internal void(s), expected {expect_voids} — a designed slit is open to the "
                         "outside or missing (a slit that should stay sealed broke through, or was not built)")
    if r["volume"] is not None and r["volume"] <= 0:
        r["fail"].append("volume is not positive (inverted faces)")
    if r["watertight"] and not r["winding_consistent"]:
        r["fail"].append("inconsistent winding: some faces point inward (flipped faces — check polyhedron() point order, T4)")

    # size budget: big meshes make slow checks and heavy field packages
    r["file_mb"] = round(os.path.getsize(path) / 1e6, 2)
    if r["triangles"] > max_triangles or r["file_mb"] > max_mb:
        r["warn"].append(f"{r['triangles']} triangles / {r['file_mb']} MB — above the budget of {max_triangles} triangles / {max_mb} MB per part; lower $fn / slices")

    if r["zero_area_faces"]:
        r["warn"].append(f"{r['zero_area_faces']} zero-area face(s) in the file as shipped — coincident or tangent faces; "
                         "boolean hygiene (references/openscad-environment.md §6.2) if they appear at the defaults")

    if view_only:   # an assembled view is for looking at, not for printing: no size limit, no print-position checks
        r.update(view_only=True, sections=[], bridges=[], islands=[], worst_overhang_deg=None)
        r["ok"] = not r["fail"]
        return r

    # T5
    sp = size_problem(r["size"], max_size, printer)
    if sp:
        r["fail"].append(sp)
    if mm_piece:    # one colour of a multi-material set floats in the set's frame: check_mm_set.py checks the set
        r.update(mm_piece=True, sections=[], bridges=[], islands=[], worst_overhang_deg=None)
        r["ok"] = not r["fail"]
        return r

    # T6 — print position and bed contact
    if abs(r["min_z"]) > 0.01:
        r["fail"].append(f"lowest point at Z = {r['min_z']} mm, not on the bed (export in print position on Z = 0)")
    normals = mesh.face_normals
    areas = mesh.area_faces
    vz = mesh.vertices[:, 2]
    face_min_z = vz[mesh.faces].min(axis=1)
    face_max_z = vz[mesh.faces].max(axis=1)
    on_bed = (face_max_z <= lo[2] + bed_tol) & (normals[:, 2] < -0.99)
    contact = float(areas[on_bed].sum())
    foot = footprint_area(mesh.vertices[:, :2])
    r["bed_contact_area"] = round(contact, 1)
    r["footprint_area"] = round(foot, 1)
    r["bed_contact_pct"] = round(100.0 * contact / foot, 1) if foot > 0 else None
    # slender part: height against the narrowest width of the bed contact (a thin tower tips or lifts)
    short_side = None
    try:
        from shapely.geometry import Polygon
        from shapely.ops import unary_union
        tris = [Polygon(t) for t in mesh.triangles[on_bed][:, :, :2] if Polygon(t).area > 1e-9]
        if tris:
            rect = unary_union(tris).minimum_rotated_rectangle
            xs, ys = rect.exterior.coords.xy
            sides = [math.hypot(xs[i + 1] - xs[i], ys[i + 1] - ys[i]) for i in range(2)]
            short_side = round(min(sides), 1)
    except Exception:
        pass
    r["bed_contact_min_width"] = short_side
    if (r["bed_contact_pct"] is not None and r["bed_contact_pct"] < 15 and ext[2] > 40) or \
       (short_side is not None and ext[2] > 20 and ext[2] > 3 * short_side):
        r["warn"].append(f"slender or small bed contact (height {r['size'][2]} mm on a contact {short_side} mm wide, "
                         f"{r['bed_contact_pct']} % of the footprint) — add brim ears (brim_ear_d) or widen the base")

    # T7 / T8 — downward-facing facets above the bed
    down = (normals[:, 2] < -1e-6) & ~on_bed & (areas >= sliver)
    angle = np.degrees(np.arcsin(np.clip(-normals[:, 2], 0, 1)))  # angle of the face from vertical
    sloped = down & (angle < 89.9)
    horizontal = down & (angle >= 89.9)
    sig = sloped & (areas >= min_area)
    small = sloped & ~sig & (angle > limit + tol)   # a ball, a ring or a thread has facets below min_area: those on one surface that faces down count together
    if float(areas[small].sum()) >= 2.0:            # (the small undersides of all parts on a plate do not add up)
        pairs = mesh.face_adjacency
        patch = trimesh.graph.connected_component_labels(pairs[down[pairs].all(axis=1)], node_count=len(areas))
        sig |= small & (np.bincount(patch, weights=areas * small)[patch] >= 2.0)
    if sig.any():
        i = int(np.argmax(np.where(sig, angle, -1)))
        worst = float(angle[i])
        c = mesh.triangles_center[i]
        r["worst_overhang_deg"] = round(worst, 2)
        r["worst_overhang_at"] = [round(float(v), 1) for v in c]
        over = sig & (angle > limit + tol)
        r["overhang_facets_over_limit"] = int(over.sum())
        r["overhang_area_over_limit"] = round(float(areas[over].sum()), 2)
        if over.any():
            r["fail"].append(f"sloped overhang {worst:.1f}° from vertical at {r['worst_overhang_at']} (limit {limit}°), "
                             f"{int(over.sum())} facets / {r['overhang_area_over_limit']} mm²")
    else:
        r["worst_overhang_deg"] = 0.0
        r["overhang_facets_over_limit"] = 0
        r["overhang_area_over_limit"] = 0.0

    groups = []
    if horizontal.any():
        idx = np.where(horizontal)[0]
        zs = np.round(face_min_z[idx] / 0.05) * 0.05
        groups = [(float(z), idx[zs == z]) for z in np.unique(zs) if float(areas[idx[zs == z]].sum()) >= min_area]
    regions = bridge_regions(mesh, groups, min_area, ledge) if groups else []
    r["ledges"] = [b for b in regions if b["kind"] == "ledge"]
    r["bridges"] = [b for b in regions if b["kind"] != "ledge"]
    floating = [b for b in regions if b["kind"] == "unsupported"]
    real = [b for b in regions if b["kind"] == "bridge"]
    if floating:
        r["fail"].append(f"{len(floating)} horizontal downward face(s) with no material below any edge, e.g. Z {floating[0]['z']} at "
                         f"{floating[0]['at']} — it would print in mid-air (T8)")
    if real:
        longest = max(b["span"] for b in real)
        msg = (f"{len(real)} bridge(s) above the bed, longest span {longest} mm (from the supported edges)"
               + (" — over the 10 mm limit" if longest > 10 else ""))
        if allow_bridges and longest <= 10:
            r["warn"].append(msg + " — accepted (--allow-bridges); document them in the README")
        else:
            r["fail"].append(msg + (" — --allow-bridges accepts up to 10 mm (T8)" if allow_bridges
                             else " — avoid, or document and re-run with --allow-bridges"))
    if r["ledges"]:
        r["warn"].append(f"{len(r['ledges'])} ledge(s) overhanging at most {ledge:g} mm (chamfer steps, set-back edges): printable, listed only")

    # islands — a layer region that touches nothing below (T7 / T8 miss a downward-pointing edge)
    r["islands"] = find_islands(mesh, layer_h) if islands and island_candidates(mesh, float(lo[2]), bed_tol) else []
    if r["islands"]:
        i0 = r["islands"][0]
        r["fail"].append(f"{len(r['islands'])} island(s): material that starts in mid-air, first at Z {i0['z']} near {i0['at']} "
                         f"({i0['area']} mm²) — a downward-pointing edge or a hanging feature; chamfer it from below or turn the part")

    # T19 — sections, with the classified exception zones
    zone_list = load_zones(zones, variant) if isinstance(zones, str) else (zones or [])
    if isinstance(sections, str):
        asked, height = [t.strip() for t in sections.split(",") if t.strip()], float(hi[2] - lo[2])
        outside = [t for t in asked if not section_heights(t, height)]
        sections = section_heights(sections, height)
        if outside:   # a low variant: never a PASS without a measured wall
            r["warn"].append(f"section height(s) {', '.join(outside)} lie outside the part ({height:.2f} mm high)"
                             + ("" if sections else ": measured at the automatic heights instead"))
            sections = sections or section_heights("auto", height)
    secs, classified = [], []
    for z in sections:
        here = [zn for zn in zone_list if not zn.get("z") or zn["z"][0] - 1e-6 <= z <= zn["z"][1] + 1e-6]
        s = section_report(mesh, float(z), min_wall, here)
        secs.append(s)
        if "error" in s:
            r["fail"].append(f"section at Z = {z}: {s['error']}")
            continue
        if s.get("pieces") == 0:
            r["warn"].append(f"section at Z = {z}: no material at this height — check the section heights")
        if s.get("pieces", 1) > 1:
            msg = f"section at Z = {z}: {s['pieces']} separate pieces — expected if the part has several legs or walls here, a defect if the zone should be one piece"
            (r["fail"] if single_piece else r["warn"]).append(msg)
        if s.get("min_wall") is not None and not s.get("wall_ok", True):
            r["fail"].append(f"section at Z = {z}: wall {s['min_wall']} mm at {s['min_wall_at']} is below {min_wall} mm")
        for c in s.get("classified", []):
            classified.append(c)
            r["warn"].append(f"section at Z = {z}: wall {c['min_wall']} mm in a classified zone — {c['reason']}")
    r["sections"] = secs
    r["classified"] = classified
    r["ok"] = not r["fail"]
    return r


def print_report(r, quiet=False):
    name = r["file"]
    if quiet:
        status = "PASS" if r.get("ok") else "FAIL"
        extra = "" if r.get("ok") else " — " + "; ".join(r["fail"])
        print(f"{status}  {name}{extra}")
        return
    print(f"=== {name}")
    if "triangles" not in r:
        print("  FAIL:", "; ".join(r["fail"]))
        return
    print(f"  triangles {r['triangles']}   size X/Y/Z {r['size']} mm   min Z {r['min_z']}")
    print(f"  watertight {r['watertight']}   winding {r['winding_consistent']}   bodies {r['bodies']}   voids {r.get('voids')}   "
          f"volume {r['volume']} mm³   zero-area faces {r.get('zero_area_faces', 0)}")
    if r.get("view_only") or r.get("mm_piece"):
        print("  " + ("assembled view (--view-only): size limit," if r.get("view_only") else
                      "colour piece of a multi-material set (--mm-piece): checked as a set by check_mm_set.py;")
              + " print position, overhang, bridge, island and section checks skipped")
        for w in r["warn"]:
            print("  WARN:", w)
        for f in r["fail"]:
            print("  FAIL:", f)
        print("  RESULT:", "PASS" if r["ok"] else "FAIL")
        return
    print(f"  bed contact {r['bed_contact_area']} mm² = {r['bed_contact_pct']} % of the convex footprint {r['footprint_area']} mm²")
    print(f"  worst sloped overhang {r['worst_overhang_deg']}° from vertical at {r.get('worst_overhang_at')}   "
          f"facets over limit {r['overhang_facets_over_limit']} ({r['overhang_area_over_limit']} mm²)")
    if r["bridges"] or r.get("ledges"):
        for b in r["bridges"] + r.get("ledges", []):
            span = ("nothing below" if b["span"] is None else
                    f"overhang {b['overhang']} mm" if b["kind"] == "ledge" else f"span {b['span']} mm")
            print(f"  {b['kind']} at Z {b['z']}: {span}, area {b['area']} mm², XY extent {b['xy_extent']} mm, near {b['at']}")
    else:
        print("  horizontal downward faces above the bed: none")
    print(f"  islands (material starting in mid-air): {len(r.get('islands', [])) or 'none'}")
    for s in r["sections"]:
        if "error" in s:
            print(f"  section Z {s['z']}: {s['error']}")
        elif s["pieces"] == 0:
            print(f"  section Z {s['z']}: no material")
        else:
            print(f"  section Z {s['z']}: {s['pieces']} piece(s), area {s['area']} mm², min wall {s['min_wall']} mm at {s['min_wall_at']}")
    for w in r["warn"]:
        print("  WARN:", w)
    for f in r["fail"]:
        print("  FAIL:", f)
    print("  RESULT:", "PASS" if r["ok"] else "FAIL")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stl", nargs="+")
    ap.add_argument("--limit", type=float, default=45.0)
    ap.add_argument("--tol", type=float, default=0.05)
    ap.add_argument("--min-area", type=float, default=0.5)
    ap.add_argument("--sliver", type=float, default=0.001)
    ap.add_argument("--bed-tol", type=float, default=0.05)
    ap.add_argument("--max-size", type=float, default=None, help="size limit per axis, mm (default: the printer's volume, else 200)")
    ap.add_argument("--printer", default=None, help=f"build volume of a named printer: {', '.join(PRINTER_BEDS)}")
    ap.add_argument("--expect-bodies", type=int, default=1)
    ap.add_argument("--expect-voids", type=int, default=0, help="designed sealed cavities (slits) the part may hold")
    ap.add_argument("--min-wall", type=float, default=1.6)
    ap.add_argument("--sections", type=str, default="")
    ap.add_argument("--zones", default=None, help="classified exception zones (JSON) for the section check")
    ap.add_argument("--variant", default=None, help="variant name, to pick its zones")
    ap.add_argument("--allow-bridges", action="store_true")
    ap.add_argument("--ledge", type=float, default=1.5, help="a horizontal downward region overhanging at most this (mm) is a ledge")
    ap.add_argument("--no-islands", action="store_true", help="skip the island test")
    ap.add_argument("--layer-h", type=float, default=0.2)
    ap.add_argument("--single-piece", action="store_true", help="fail when a section has more than one piece")
    ap.add_argument("--view-only", action="store_true", help="assembled view: only watertightness, winding and bodies (no size limit)")
    ap.add_argument("--mm-piece", action="store_true", help="one colour of a multi-material set: mesh and size only")
    ap.add_argument("--max-triangles", type=int, default=60000)
    ap.add_argument("--max-mb", type=float, default=3.0)
    ap.add_argument("--json", type=str, default="")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    sections = a.sections   # parsed per file: auto / % / top- depend on the part height
    results = []
    for path in a.stl:
        try:
            r = check_file(path, limit=a.limit, tol=a.tol, min_area=a.min_area, sliver=a.sliver, bed_tol=a.bed_tol,
                           max_size=a.max_size, expect_bodies=a.expect_bodies, min_wall=a.min_wall, sections=sections,
                           allow_bridges=a.allow_bridges, single_piece=a.single_piece, view_only=a.view_only,
                           max_triangles=a.max_triangles, max_mb=a.max_mb, printer=a.printer, expect_voids=a.expect_voids,
                           islands=not a.no_islands, layer_h=a.layer_h, ledge=a.ledge, zones=a.zones, variant=a.variant,
                           mm_piece=a.mm_piece)
        except Exception as e:
            r = {"file": path, "fail": [f"could not check: {e}"], "warn": [], "ok": False}
        results.append(r)
        print_report(r, a.quiet)
    if a.json:
        with open(a.json, "w") as f:
            json.dump(results, f, indent=2)
    return 0 if all(r.get("ok") for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
