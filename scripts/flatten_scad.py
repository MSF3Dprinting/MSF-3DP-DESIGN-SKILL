#!/usr/bin/env python3
"""flatten_scad.py — one-file Customizer version of a part (MSF customizer standard).

The working file uses  include <common.scad>  and  include <helpers.scad>.  The catalogue and the
OpenSCAD Customizer want ONE file: header comments, then the adjustable values (literals, grouped),
then everything else hidden. This script produces that file from the working file and verifies that
both export the same geometry.

Layout of the output
  // @name: <title>                                                    the Customizer header: exactly these five
  // @description: <what the part is for and what equipment it fits>   lines, in this order, first in the file,
  // @category: <catalogue tab>                                          nothing else on them (MSF customizer
  // @credit: <who made the model, or where it came from>                standard; the file is refused without them)
  // @license: <the real licence: MIT for new MSF designs>
  (extra @ lines of the existing Customizer file, such as  // @hidden: true;  a new model has none)
  (blank line, then a provenance comment)
  the working file's own header comment (design summary)
  the working file's Customizer parameters, groups kept, in their original order
  /* [Hidden] */
  facets = <n>;  the working file's [Preview] group (it does nothing on the site) and the values of every included
  library (group headers turned into plain comments)
  the working file's derived values, validation, modules and build
  the modules and functions of every included library

The header lives ONLY in the Customizer file. The first run takes the five values from the command line;
every later run reuses the header of the existing output file, so `export.sh` can regenerate it. The @ lines may
stand there in any order, spelling and place, as the site reads them; the extra ones go directly below the five.
A value given on the command line replaces the stored one. @license defaults to MIT for a new file (new MSF designs);
an adapted design keeps its source's licence (--license). Any @ lines in the working file are dropped with a note.
Without all five values, or with an @ line it cannot read, nothing is written and the exit code is 2.

Rules the working file must follow (they are checked, and lint_customizer.py says so while you edit): the
parameter block, [Hidden] included, holds one assignment per line and literal values only (no expressions,
no references to other variables, no $preview ? : — the Customizer cannot show those, and the flattened file
moves the lines; computed and preview-dependent values go to the derived values); the parameter block ends at
the line  // ===== Derived values =====  (or at the first module / function); includes are relative.

Usage
  python3 flatten_scad.py part.scad --out part_customizer.scad --name "Wall pocket" \
      --description "Open box fixed to a wall that holds one handheld device" --category "General" \
      --credit "MSF 3D Printing for All" --license MIT
  python3 flatten_scad.py part.scad --out part_customizer.scad --verify        # reuses the header; renders both and compares
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

INCLUDE_RE = re.compile(r'^\s*(include|use)\s*<([^>]+)>\s*;?\s*$')
ASSIGN_RE = re.compile(r'^\s*(\$?[A-Za-z_]\w*)\s*=\s*((?:"(?:[^"\\]|\\.)*"|[^"])+?)\s*;\s*(//.*)?$')
GROUP_RE = re.compile(r'^\s*/\*(?:(?![\w/])[^\[])*\[([^\]]+)\](?:(?!\*/).)*\*/\s*(?:/\*(?:(?!\*/).)*\*/\s*)*(?://.*)?$')
DEF_RE = re.compile(r'^\s*(module|function)\s+[A-Za-z_]\w*')
NUM_RE = re.compile(r'^-?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$')
HEADER_KEYS = ["name", "description", "category", "credit", "license"]
ANY_AT_RE = re.compile(r'^\s*//\s*@([A-Za-z]+)\s*:\s*(.*?)\s*$')
DEFAULT_LICENSE = "MIT"

sys.dont_write_bytecode = True   # no __pycache__ next to the scripts (it breaks `cp scripts/* tools/`)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # the other scripts, also with python3 -I


def read_header(path):
    """({key: value} of every @ line of an existing Customizer file, [@ lines that cannot be read]). Like the site it
    takes them in any order, spelling and place; the last of two lines with the same key counts."""
    vals, unread, top = {}, [], True
    for no, ln in enumerate(read(path) if path and os.path.exists(path) else [], start=1):
        ln = ln.replace("\ufeff", "")                           # a byte order mark at the start of the file
        top = top and re.match(r'\s*(//|$)', ln) is not None    # still in the comment lines at the top
        m = ANY_AT_RE.match(ln)
        if m and m.group(2):
            key, value = m.group(1).lower(), m.group(2)
            vals[key] = "true" if key == "hidden" and value.lower() in ("true", "yes", "1", "on") else value
        elif m or (top and re.match(r'\s*//\s*@\s*[A-Za-z]', ln)):
            unread.append(f"line {no}: {ln.strip()}")
    return vals, unread


DERIVED_RE = re.compile(r'^\s*//\s*=+\s*derived', re.I)
FN_EXPORT_RE = re.compile(r'^(?:\s*fn_export|facets|\$fn)\s*=\s*(?:\$preview\s*\?\s*\d+\s*:\s*)?(\d+)\s*;', re.M)


def is_literal(v):
    """A value the Customizer can show: a number, true/false, a quoted string, or a vector of literals."""
    v = v.strip()
    if NUM_RE.match(v) or v in ("true", "false") or re.fullmatch(r'"(?:[^"\\]|\\.)*"', v):
        return True
    if v.startswith("[") and v.endswith("]"):
        items, depth, cur, quoted = [], 0, "", False
        for ch in v[1:-1]:
            if ch == '"':
                quoted = not quoted
            if not quoted and ch in "[":
                depth += 1
            if not quoted and ch in "]":
                depth -= 1
            if ch == "," and depth == 0 and not quoted:
                items.append(cur); cur = ""
            else:
                cur += ch
        if cur.strip():
            items.append(cur)
        return all(is_literal(i) for i in items)
    return False


def read(path):
    return open(path, encoding='utf-8-sig').read().splitlines()   # without the mark that Windows can put at the start


def split_library(lines):
    """Split a library into (value lines, code lines). Group headers become comments; the version
    check, echo() and blank runs are dropped from the value block, an assert() that checks a setting stays in it;
    modules/functions/other statements go to code."""
    values, code, pending = [], [], []
    in_block = 0  # inside a module/function body (brace depth)
    goes_on = None   # where the next lines of an unfinished statement go (a table, a header over several lines): up to its ";" or "{"
    # a /* comment */ that shares a line with a statement goes: its lines would be torn apart, and on one line it ends the [Hidden] group
    lines = re.sub(r'(?ms)^[ \t]*/\*(?:(?!\*/).)*\*/[ \t]*$|"(?:[^"\\]|\\.)*"|//[^\n]*|(/\*.*?\*/)', lambda m: " " if m.group(1) else m.group(), "\n".join(lines)).split("\n")
    from lint_customizer import code_only
    text, depth = "", 0
    for ch in code_only("\n".join(lines)):   # the ";" inside for (a; b; c) ends no statement
        depth += (ch in "([") - (ch in ")]"); text += " " if ch == ";" and depth > 0 else ch
    for ln, live in zip(lines, text.split("\n")):   # live: without comments and texts
        s = ln.strip()
        if in_block > 0 or goes_on is not None:
            (code if goes_on is None else goes_on).append(ln); in_block += live.count('{') - live.count('}')
            goes_on = None if '{' in live or ';' in live else goes_on
            continue
        if DEF_RE.match(live):
            code.extend(pending); pending = []
            code.append(ln); in_block += live.count('{') - live.count('}')
            goes_on = None if '{' in live or ';' in live else code
            continue
        if GROUP_RE.match(ln):
            values.extend(pending); pending = []   # keep the comments that precede a group header in front of it
            values.append(f"// -- {GROUP_RE.match(ln).group(1)} --"); continue
        if re.match(r'\s*(assert|echo)\s*\(', live):   # a guard of the settings stays, before the part; the version check and echo() go
            to = values if re.match(r'\s*assert\s*\((?!\s*version)', live) else []
            to.append(ln); goes_on = None if ';' in live else to
            continue
        if re.match(r'\s*\$?[A-Za-z_]\w*\s*=(?!=)', live):   # an example in a /* comment */ sets nothing
            values.extend(pending); pending = []; values.append(ln)
            goes_on = None if ';' in live else values
            continue
        if s.startswith('//') or s == '':
            pending.append(ln); continue
        code.append(ln)  # anything else goes with the code: a top-level call, the "else {" of a module without braces
        in_block += live.count('{') - live.count('}')
        goes_on = None if '{' in live or ';' in live or not live.strip() else code
    return [v for v in values if not re.match(r'\s*/\*.*\*/\s*$', v)], code   # nor one on a line of its own in a table


def split_preview(params):
    """(the parameter lines without the [Preview] group, the lines of that group with a plain comment as its header)"""
    offered, preview, inside = [], [], False
    for ln in params:
        g = GROUP_RE.match(ln)
        if g:
            inside = g.group(1).strip().lower() == "preview"
            ln = "// -- Preview --" if inside else ln
        (preview if inside else offered).append(ln)
    return offered, preview


def flatten(main_path, header, facets):
    """header: the five values, all present (checked by the caller), and the extra @ lines."""
    from lint_customizer import code_only, set_at_top
    base = os.path.dirname(os.path.abspath(main_path))
    lines = read(main_path)
    code = code_only("\n".join(lines)).split("\n")   # without comments and texts
    # 1. header comment block (before the first include / group / assignment)
    header_lines, i = [], 0
    while i < len(lines) and not INCLUDE_RE.match(lines[i]) and not GROUP_RE.match(lines[i]) and not ASSIGN_RE.match(lines[i]):
        header_lines.append(lines[i]); i += 1
    # 2. includes (in order) and the parameter block up to the derived-values marker
    includes, params, rest, param_no = [], [], [], []
    stage = 'params'
    for no, ln in enumerate(lines[i:], start=i + 1):
        m = INCLUDE_RE.match(ln)
        if m and stage == 'params':
            includes.append((m.group(1), m.group(2))); continue
        if stage == 'params' and (DERIVED_RE.match(ln) or DEF_RE.match(ln) and code[no - 1].strip()):
            stage = 'rest'
        if stage == 'params':
            params.append(ln); param_no.append(no)
        else:
            rest.append(ln)
    # strip old catalogue headers from the header block (they are re-emitted from the arguments)
    keep = [ln for ln in header_lines if not ANY_AT_RE.match(ln)]
    dropped = len(header_lines) - len(keep)
    # 3. check the parameters are literals
    problems = []
    for no, ln in zip(param_no, params):
        m = ASSIGN_RE.match(ln)
        if not m or not code[no - 1].strip() or is_literal(m.group(2)):
            continue
        if m.group(1).startswith('$') and ';' not in m.group(2) and (
                m.group(1) != '$fn' or re.match(r'facets$|\$preview\s*\?', m.group(2))):
            continue
        v = m.group(2).strip()
        if ';' in v:
            why = "two assignments on one line — write one assignment per line in the parameter block"
        elif '$preview' in v:
            why = "a $preview-dependent value — it goes to the derived values (after // ===== Derived values =====)"
        else:
            why = ("not a literal — the parameter block ([Hidden] included) holds literals only; compute it in the "
                   "derived values (the Customizer cannot show an expression)")
        problems.append(f"line {no}: {m.group(1)} = {v}  <- {why}")
    # 4. libraries
    lib_values, lib_code = [], []
    seen = set()
    for kind, inc in includes:
        p = os.path.join(base, inc)
        if not os.path.exists(p):
            problems.append(f"{kind} <{inc}> not found next to the file")
            continue
        if inc in seen:
            continue
        seen.add(inc)
        v, c = split_library(read(p))
        if kind == 'include':   # include brings values and modules; use brings modules and functions only
            lib_values += [f"// ---- from {inc} ----"] + v
        elif set_at_top(code_only("\n".join(v))):   # its modules would miss them in the one file
            problems.append(f"use <{inc}>: the library sets values of its own, which the one file would not have — write include <{inc}>")
        lib_code += [f"// ---- modules from {inc} ({kind}) ----"] + c
    notes = [f"NOTE: {dropped} @ line(s) in {os.path.basename(main_path)} dropped — the header belongs only in the Customizer file"] if dropped else []
    own = r'(%s)\s*=\s*(\$preview\s*\?\s*\d+\s*:\s*)?(\d+|facets)\s*;(?!\s*//\s*\[).*$'   # facets and $fn are written below
    params = [re.sub(r'^\s*' + own % r'facets|\$fn', r'// (\1 is set below)', ln) for ln in params]
    rest = [re.sub('^' + own % 'facets', '// (facets is set above)', ln) for ln in rest]
    offered, preview = split_preview(params)
    out = [f"// @{k}: {header[k]}" for k in HEADER_KEYS + [k for k in header if k not in HEADER_KEYS]] + ["",
           f"// One-file Customizer version generated by flatten_scad.py on {time.strftime('%Y-%m-%d')} from {os.path.basename(main_path)} — edit the working file, not this one",
           ""] + keep + offered + ["", "/* [Hidden] */", f"facets = {facets};   // smoothness of curves (lower = faster)", "$fn = facets;", ""] \
          + preview + lib_values + ["", "// ===== part (derived values, validation, modules, build) ====="] + rest + [""] + lib_code + [""]
    # the library's own $fn line would override facets: neutralise it (an indented one belongs to a module and stays)
    out = [re.sub(r'^\$fn\s*=\s*\$preview.*$', '// ($fn set by facets above)', l) for l in out]
    return "\n".join(out), problems, notes


def export(openscad, scad, stl):
    cmd = [openscad, '-o', stl, '--export-format', 'binstl', scad]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except FileNotFoundError:
        return False, f"OpenSCAD binary not found: {openscad}"
    except subprocess.TimeoutExpired:
        return False, "timeout after 600 s"
    from sweep import broken
    bad = next((ln for ln in (p.stdout + p.stderr).splitlines() if broken(ln)), None)
    if bad:   # OpenSCAD writes a file all the same
        return False, "broken render: " + bad
    return p.returncode == 0 and os.path.exists(stl) and os.path.getsize(stl) > 84, (p.stdout + p.stderr)[-400:]


def default_facets(main_path):
    """The flat file's facets equal the working file's export resolution (fn_export), so both give one mesh."""
    base = os.path.dirname(os.path.abspath(main_path))
    texts = [open(main_path, encoding='utf-8').read()]
    for ln in read(main_path):
        m = INCLUDE_RE.match(ln)
        if m and m.group(1) == 'include' and os.path.exists(os.path.join(base, m.group(2))):   # use brings no values
            texts.append(open(os.path.join(base, m.group(2)), encoding='utf-8').read())
    for t in texts:
        m = FN_EXPORT_RE.search(t)
        if m:
            return int(m.group(1))
    return 96


def pick_openscad(explicit):
    """openscad-fast when it actually runs, else the native binary."""
    if explicit:
        return explicit
    fast = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'openscad-fast')
    if os.path.exists(fast):
        try:
            if subprocess.run(['bash', fast, '--version'], capture_output=True, timeout=60).returncode == 0:
                os.chmod(fast, 0o755)
                return fast
        except Exception:
            pass
    return shutil.which('openscad') or 'openscad'


def compare(a, b):
    import trimesh
    ma, mb = trimesh.load(a, force='mesh'), trimesh.load(b, force='mesh')
    va = ma.volume if ma.is_watertight else float('nan'); vb = mb.volume if mb.is_watertight else float('nan')
    ea, eb = ma.extents, mb.extents
    same = abs(va - vb) < max(0.5, 0.002 * abs(va)) and max(abs(ea - eb)) < 0.01
    note = ""
    if same:   # a hole in another place changes neither the volume, nor the size, nor the number of triangles
        from compare_meshes import compare as compare_solids
        verdict = compare_solids(a, b)[0]   # "geometry": OpenSCAD 2026.08.01 cuts some models differently in every run
        same, note = verdict != "different", " (same geometry, different triangulation)" if verdict == "geometry" else ""
    if not same and ma.is_watertight and mb.is_watertight:
        note = " — a name that a library sets or defines too (lint_customizer.py lists them), or another resolution (--facets)"
    return same, f"volume {va:.1f} vs {vb:.1f} mm3, size {ea.round(2)} vs {eb.round(2)}, triangles {len(ma.faces)} vs {len(mb.faces)}" + note


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('scad')
    ap.add_argument('--out', help='default: <name>_customizer.scad next to the input')
    ap.add_argument('--name'); ap.add_argument('--description'); ap.add_argument('--category'); ap.add_argument('--credit')
    ap.add_argument('--license', help=f"the real licence of the design (default {DEFAULT_LICENSE} for new MSF designs)")
    ap.add_argument('--facets', type=int, default=None, help="default: the working file's fn_export (96 in common.scad)")
    ap.add_argument('--verify', action='store_true', help='export both files and compare the geometry')
    ap.add_argument('--openscad', default=None)
    a = ap.parse_args(argv)
    out = a.out or os.path.splitext(a.scad)[0] + '_customizer.scad'
    facets = a.facets or default_facets(a.scad)
    header, unread = read_header(out)                           # the stored header of the existing Customizer file
    if unread:
        print(f"FAIL header: cannot read {'; '.join(unread)} in {out} — write it as  // @key: value  or delete it. Nothing written.")
        return 2
    for k in HEADER_KEYS:
        v = getattr(a, k)
        if v is not None:
            v = " ".join(str(v).split())                        # one line, no stray spaces
            if header.get(k) and header[k] != v:
                print(f"NOTE: @{k} was {header[k]!r} in {out}, now {v!r}")
            header[k] = v
    if not os.path.exists(out):                                 # an existing file without a licence line: ask, never guess
        header.setdefault("license", DEFAULT_LICENSE)
    missing = [k for k in HEADER_KEYS if not header.get(k)]
    if missing:
        print(f"FAIL header: no value for {', '.join('@' + k for k in missing)} — give "
              + " ".join(f'--{k} "..."' for k in missing) + f"; later runs reuse the header stored in {out}. Nothing written.")
        return 2
    text, problems, notes = flatten(a.scad, header, facets)
    now = {l.strip() for l in text.splitlines()}
    notes += [f"NOTE: not taken over, the site does not read it either: {l.strip()}" for l in (read(out) if os.path.exists(out) else [])
              if re.match(r'\s*//+\s*@\s*[A-Za-z]', l) and not ANY_AT_RE.match(l) and l.strip() not in now]
    for n in notes:
        print(n)
    open(out, 'w', encoding='utf-8').write(text)
    print(f"written {out} ({text.count(chr(10))} lines)")
    for p in problems:
        print("FAIL", p)
    if a.verify:
        osc = pick_openscad(a.openscad)
        tmp = tempfile.mkdtemp(prefix='flatten_')
        try:
            sa, sb = os.path.join(tmp, 'working.stl'), os.path.join(tmp, 'flat.stl')
            ok1, m1 = export(osc, a.scad, sa); ok2, m2 = export(osc, out, sb)
            if not (ok1 and ok2):
                print(f"FAIL render ({os.path.basename(osc)}):", m1 if not ok1 else m2); return 1
            from stl_clean import clean                         # as export.sh does: specks of no size are no difference
            clean(sa); clean(sb)
            same, msg = compare(sa, sb)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        print(("PASS identical geometry — " if same else "FAIL geometry differs — ") + msg + f"  ({os.path.basename(osc)})")
        return 0 if (same and not problems) else 1
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
