#!/usr/bin/env python3
"""lint_customizer.py — check a .scad file against the MSF Customizer rules (MSF "3D Printing for All").

Two modes, chosen by the file:
  Customizer file (name ends in _customizer.scad, or --customizer): the one-file version that goes to the
    OpenSCAD Customizer and the MSF customizer catalogue.
  Working file (anything else, or --working): the file the designer edits (includes common.scad, helpers.scad).

Checks (T25)
  header     Customizer file: the first five lines are exactly
               // @name: ...  // @description: ...  // @category: ...  // @credit: ...  // @license: ...
             in this order, with a value, nothing else. Extra @ lines that the customizer site knows, such as
             // @hidden: true,  are accepted directly below the five (named in a NOTE) and nowhere else.
             Working file: no @ lines at all — the header belongs only in the Customizer file.
  one file   Customizer file: no include <> / use <>; a /* [Hidden] */ group with `facets`.
  help text  every parameter has its help text on the line above (the Customizer shows it as the label);
             after the value only the widget spec, e.g.  wall_t = 2.7; // [1.8:0.45:4.5]  — text after the spec
             turns a slider or menu into a plain box.
  numbers    every number is a slider  // [min:max]  or  // [min:step:max],  or a menu of values  // [3:M3, 6:M6].
  site       what the MSF customizer site refuses or corrects without a word (§7.8), read from the text of the file:
             a call that reads another file (import, surface, ...; the context scene may, it never goes to the site);
             no setting at all; a setting, or a value under [Hidden], that is set twice at the top level, or a module or
             function that is defined twice (often a name of common.scad or helpers.scad); a slider of one number, with
             its minimum not below its maximum or a step of 0 or less; a formula behind a slider or menu; a default
             outside its slider, not on a step of it, or not in its menu; a default text longer than its limit, a header
             value over 300 letters; the [Preview] group in a Customizer file; the name of a setting (wall_t) in the text of
             an assert(), which visitors read.
  choices    a text parameter the model compares with fixed words (part == "wing") must be a menu
             // [body:Body, wing:Wing, flap:Flap]  — the user clicks, never types a fixed value.
             Free text (the text on a keychain, a label) stays a text box, also when compared with "".
  vectors    no vector parameters (the Customizer shows spin boxes): one slider per value, the vector is built
             in the derived values.
  labels     no comma inside a menu label: OpenSCAD splits the menu at every comma, so  [key:Key, top drop]
             gives a bogus option "top drop". Every option is value:label, or none is.
  parts      a `part` menu with two or more components also offers  all  (all parts on one print plate) and
             assembly  (the assembled view). A coupon next to a single part is not a second component.
  literals   working file: the parameter block, [Hidden] included, holds one literal assignment per line
             (computed and $preview-dependent values go to the derived values) — flatten_scad.py refuses
             anything else, so the lint says it while you edit.
  2021.01    the file opens in OpenSCAD 2021.01 (the language level of every delivered .scad, §6.1): openscad-fast
             accepts newer syntax silently, so the native binary parses the file (echo export).
Help text, vectors, missing widgets and the `part` menu are read from OpenSCAD's own parameter export (openscad-fast
--export-format param); it corrects a wrong slider, menu or default silently, so those are read from the file.

Usage
  python3 lint_customizer.py part_customizer.scad        # Customizer file (exit 1 on any FAIL)
  python3 lint_customizer.py part.scad                    # working file
  python3 lint_customizer.py part.scad --fix              # move help text written after a spec to the line above
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HEADER_KEYS = ["name", "description", "category", "credit", "license"]
HEADER_LINE = re.compile(r'^// @(name|description|category|credit|license): (\S.*\S|\S)$')
ANY_AT = re.compile(r'^\s*//\s*@([A-Za-z]+)\s*:')
INCLUDE = re.compile(r'^\s*(include|use)\s*<')
GROUP = re.compile(r'^\s*/\*(?:(?![\w/])[^\[])*\[([^\]]+)\](?:(?!\*/).)*\*/\s*(?:/\*(?:(?!\*/).)*\*/\s*)*(?://.*)?$')
END = re.compile(r'^\s*(//\s*=+\s*derived|module\s|function\s)', re.I)
ASSIGN = re.compile(r'^(\s*)([A-Za-z_]\w*)\s*=\s*((?:"(?:[^"\\]|\\.)*"|[^;"])+?)\s*;\s*(?://\s*(.*))?$')
SPEC_THEN_TEXT = re.compile(r'^(\[[^\]]*\])\s*(\S.*)$')
NUMBER = re.compile(r'[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?')
READS_FILE = re.compile(r'\b(import(?:_stl|_off|_dxf)?|surface|dxf_(?:cross|dim|linear_extrude|rotate_extrude))\s*\(')


def pick_openscad(explicit):
    if explicit:
        return explicit
    fast = os.path.join(os.path.dirname(os.path.abspath(__file__)), "openscad-fast")
    if os.path.exists(fast):
        try:
            if subprocess.run(["bash", fast, "--version"], capture_output=True, timeout=60).returncode == 0:
                return fast
        except Exception:
            pass
    return None   # the native 2021.01 build has no parameter export


def param_export(openscad, scad):
    tmp = tempfile.mkdtemp(prefix="lint_")
    out = os.path.join(tmp, "p.param")
    try:
        p = subprocess.run(["bash", openscad, "-o", out, "--export-format", "param", scad] if openscad.endswith("openscad-fast")
                           else [openscad, "-o", out, "--export-format", "param", scad], capture_output=True, text=True, timeout=300)
        if p.returncode != 0 or not os.path.exists(out):
            return None, (p.stdout + p.stderr)[-400:]
        return json.load(open(out)), ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def ends(line, code):
    """The settings end at the derived values or the first module or function; a word in a /* comment */ does not count."""
    return END.match(line) and (code.strip() or line.lstrip().startswith("//"))


def param_lines(lines):
    """{name: (index, spec, trailing text, value, group)} of the Customizer block (Hidden excluded)."""
    res, group, code = {}, "", code_only("\n".join(lines)).split("\n")
    for i, ln in enumerate(lines):
        if ends(ln, code[i]):
            break
        g = GROUP.match(ln)
        if g:
            group = g.group(1).strip()
            continue
        m = ASSIGN.match(ln)
        if not m or not code[i].strip() or group.lower() == "hidden" or m.group(2) in res:
            continue
        comment = (m.group(4) or "").strip()
        st = SPEC_THEN_TEXT.match(comment)
        spec, text = (st.group(1), st.group(2)) if st else ((comment, "") if comment.startswith("[") else ("", comment))
        res[m.group(2)] = (i, spec, text, m.group(3).strip(), group)
    return res


def code_only(src):
    """The source with its comments and texts blanked; every character keeps its place."""
    return re.sub(r'"(?:[^"\\]|\\.)*"|//[^\n]*|/\*.*?(?:\*/|\Z)', lambda m: re.sub(r'[^\n]', ' ', m.group()), src, flags=re.S)


VALUE = r'(?<!\$)\b([A-Za-z_]\w*)\s*=(?!=)'
DEFINITION = r'\b((?:module|function)\s+[A-Za-z_]\w*)'


def set_at_top(code, what=VALUE):
    """{name: [line numbers]} of every value that is set (or every module and function that is defined) outside all brackets."""
    found, depth = {}, 0
    for m in re.finditer(r'[\[({]|[\])}]|' + what, code):
        if not m.group(1):
            depth += 1 if m.group() in "[({" else -1
        elif depth == 0:
            found.setdefault(" ".join(m.group(1).split()), []).append(code.count("\n", 0, m.start()) + 1)
    return found


def names_set(files):
    """Every name that these files, and the files they read with include <> or use <>, set at their top level: the names a -D
    value reaches. The argument of a module is none of them."""
    known, todo, seen = set(), list(files), set()
    while todo:
        path = os.path.abspath(todo.pop())
        if path in seen or not os.path.isfile(path):
            continue
        seen.add(path)
        src = open(path, encoding="utf-8", errors="replace").read()
        known |= set(set_at_top(code_only(src)))
        todo += [os.path.join(os.path.dirname(path), f) for f in re.findall(r'^\s*(?:include|use)\s*<([^>]+)>', src, re.M)]
    return known


def widget_problem(value, spec):
    """What the site would correct without a word in a setting with a slider or menu, or None."""
    text = re.fullmatch(r'"((?:[^"\\]|\\.)*)"', value)
    if value.startswith("["):
        return None   # a vector: reported below
    if not (text or NUMBER.fullmatch(value) or value in ("true", "false")):
        return f"the value {value} is a formula — the site offers plain values only"
    ends = [e.strip() for e in spec[1:-1].split(":")]
    if NUMBER.fullmatch(value) and len(ends) <= 3 and all(NUMBER.fullmatch(e) for e in ends):   # a slider
        if len(ends) == 1:
            return f"a slider needs two ends: write // [0:{ends[0]}] (the site makes {spec} a menu with one entry)"
        low, high, step, v = float(ends[0]), float(ends[-1]), float(ends[1]) if len(ends) == 3 else 1, float(value)
        if low >= high:
            return f"the minimum of the slider {spec} is not below its maximum"
        if step <= 0:
            return f"the step of the slider {spec} must be larger than 0"
        if not low <= v <= high:
            return f"the default {value} is outside the slider {spec}"
        if abs((v - low) / step - round((v - low) / step)) > 1e-6:
            return f"the default {value} is not on a step of the slider {spec}" + ("" if len(ends) == 3 else " (no step means steps of 1)")
        return None
    entries = [e.split(":", 1)[0].strip().strip('"') for e in spec[1:-1].split(",") if e.strip()]
    short = text.group(1) if text else value
    if NUMBER.fullmatch(value):   # the site shortens the default (2.50 to 2.5, .8 to 0.8, but 6.0 stays 6.0), never the menu
        short = str(float(value) if "." in value or not float(value).is_integer() else int(float(value)))
    if short not in entries:
        return (f"the default {value} is not in the menu {spec} — the site looks there for the text {short} and would take the first "
                "entry; write both the same, short way:  2.5; // [0.8, 2, 2.5]")
    return None


def assert_texts(src, code):
    """(line number, text) of every quoted text in the message of an assert()."""
    for m in re.finditer(r'\bassert\s*\(', code):
        depth, comma, k = 1, None, m.end()
        while k < len(code) and depth:
            depth += (code[k] in "([{") - (code[k] in ")]}")
            if code[k] == "," and depth == 1 and comma is None:
                comma = k
            k += 1
        for t in re.finditer(r'"((?:[^"\\]|\\.)*)"', src[comma:k] if comma else ""):
            yield src.count("\n", 0, comma + t.start()) + 1, t.group(1)


RANGE_SPEC = re.compile(r'^\[\s*-?[\d.]+\s*(:\s*-?[\d.]+\s*){1,2}\]$')


def block_literal_problems(lines):
    """(line number, message) for every parameter-block line that flatten_scad.py would refuse: two assignments
    on one line, or a value that is not a literal ([Hidden] included; `$` variables are exempt)."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from flatten_scad import is_literal
    out, in_comment = [], False
    for k, ln in enumerate(lines, start=1):
        st = ln.strip()
        if in_comment:
            in_comment = "*/" not in st
            continue
        if END.match(ln):
            break
        if st.startswith("/*") and not GROUP.match(ln):   # a block comment (the design summary), not a group header
            in_comment = "*/" not in st
            continue
        code = re.match(r'(?:"(?:[^"\\]|\\.)*"|/(?!/)|[^"/])*', ln).group().strip()   # up to the comment; "//" in a text is none
        if not re.match(r'^\$?[A-Za-z_]\w*\s*=(?!=)', code):
            continue
        stmts = [x.strip() for x in re.findall(r'(?:"(?:[^"\\]|\\.)*"|[^;"])+', code) if x.strip()]
        if len(stmts) > 1:
            out.append((k, f"{code!r} — one assignment per line in the parameter block (flatten_scad.py reads one per line)"))
            continue
        m = re.match(r'^(\$?[A-Za-z_]\w*)\s*=\s*(.+)$', stmts[0]) if stmts else None
        if m and not m.group(1).startswith("$") and not is_literal(m.group(2)):
            hint = ("a $preview-dependent value goes to the derived values (after // ===== Derived values =====)"
                    if "$preview" in m.group(2) else
                    "the parameter block holds literals only ([Hidden] too); compute it in the derived values")
            out.append((k, f"{m.group(1)} = {m.group(2)} — {hint}"))
    return out


def compared_words(src, name):
    words = set(re.findall(rf'\b{name}\s*[!=]=\s*"([^"]*)"', src)) | set(re.findall(rf'"([^"]*)"\s*[!=]=\s*{name}\b', src))
    return sorted(words - {""})   # "" only asks whether there is a text


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scad")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--customizer", action="store_true", help="treat the file as the one-file Customizer version")
    mode.add_argument("--working", action="store_true", help="treat the file as a working file")
    ap.add_argument("--fix", action="store_true", help="move help text written after a widget spec to the line above")
    ap.add_argument("--openscad", default=None)
    a = ap.parse_args(argv)
    customizer = a.customizer or (not a.working and a.scad.endswith("_customizer.scad"))
    lines = open(a.scad, encoding="utf-8").read().splitlines()
    src = "\n".join(lines)
    fails, notes = [], []
    if b"\r" in open(a.scad, "rb").read():
        fails.append("Windows line ends: OpenSCAD then reads no slider and no menu — change them first:  sed -i 's/\\r$//' " + f'"{a.scad}"')

    # header
    if customizer:
        for k, key in enumerate(HEADER_KEYS):
            ln = lines[k] if k < len(lines) else ""
            m = HEADER_LINE.match(ln)
            if not m or m.group(1) != key:
                fails.append(f"header line {k + 1} must be  // @{key}: <value>  — found: {ln!r}")
            elif len(m.group(2)) > 300:
                fails.append(f"header line {k + 1}: @{key} has {len(m.group(2))} letters — the site cuts it at 300")
        extra = 5
        while extra < len(lines) and ANY_AT.match(lines[extra]) and ANY_AT.match(lines[extra]).group(1).lower() not in HEADER_KEYS:
            extra += 1
        if extra > 5:
            notes.append(f"extra @ lines below the header, kept from the site: {'; '.join(ln.strip() for ln in lines[5:extra])}")
        for k, ln in enumerate(lines[extra:], start=extra + 1):
            if ANY_AT.match(ln):
                fails.append(f"line {k}: an @ line in the wrong place — the header is five lines; an extra one, such as "
                             f"// @hidden: true, stands directly below them: {ln.strip()!r}")
        for k, ln in enumerate(lines, start=1):
            if INCLUDE.match(ln):
                fails.append(f"line {k}: {ln.strip()} — the Customizer file must be one file (flatten_scad.py)")
        if not re.search(r'/\*\s*\[Hidden\]\s*\*/', src) or not re.search(r'^\s*facets\s*=', src, re.M):
            fails.append("no /* [Hidden] */ group with `facets` — regenerate the file with flatten_scad.py")
    else:
        for k, ln in enumerate(lines, start=1):
            if ANY_AT.match(ln):
                fails.append(f"line {k}: {ln.strip()!r} — the @ header belongs only in the Customizer file (flatten_scad.py writes it)")

    # help text above, spec alone after the value
    plines = param_lines(lines)
    for name, (i, spec, text, value, group) in plines.items():
        if spec.startswith("[") and "," in spec and not RANGE_SPEC.match(spec):
            items = [it.strip() for it in spec[1:-1].split(",") if it.strip()]
            with_label = [":" in it for it in items]
            if any(with_label) and not all(with_label):
                stray = [it for it, w in zip(items, with_label) if not w]
                fails.append(f"{name} (line {i + 1}): a comma inside a menu label splits the menu — {', '.join(repr(x) for x in stray)} "
                             "would become an option of its own; write every option as value:label and use ' - ' or '/' inside a label")
    if not customizer:
        for k, problem in block_literal_problems(lines):
            fails.append(f"line {k}: {problem}")
    fixes = []
    for name, (i, spec, text, value, group) in plines.items():
        if spec and text:
            fails.append(f"{name} (line {i + 1}): text after the widget spec {spec} turns the widget into a plain box — "
                         "put the help text on the line above")
            above = lines[i - 1].strip() if i > 0 else ""
            if not above.startswith("//") or above.startswith("// ="):
                fixes.append((i, text, spec))
    if a.fix and fixes:
        for i, text, spec in sorted(fixes, reverse=True):
            m = ASSIGN.match(lines[i])
            lines[i] = f"{m.group(1)}{m.group(2)} = {m.group(3).strip()}; // {spec}"
            lines.insert(i, f"{m.group(1)}// {text}")
        open(a.scad, "w", encoding="utf-8").write("\n".join(lines) + "\n")
        print(f"fixed {len(fixes)} parameter(s): help text moved above — run the check again")
        return 0

    # what the customizer site refuses, or corrects without a word (the context scene never goes there)
    if not os.path.basename(a.scad).endswith(("_context.scad", "context_scene.scad")):
        code = code_only(src)
        for m in READS_FILE.finditer(code):
            fails.append(f"line {code.count(chr(10), 0, m.start()) + 1}: {m.group(1)}() reads another file and the site refuses the "
                         "whole model — draw a ghost from simple shapes")
        if not any(NUMBER.fullmatch(v) or v in ("true", "false") or v.startswith('"') for _, _, _, v, g in plines.values()
                   if g.lower() != "preview"):
            fails.append("no setting at all: the site has nothing to offer")
        top = set_at_top(code)
        end = next((k for k, (ln, c) in enumerate(zip(lines, code.split("\n")), start=1) if ends(ln, c)), len(lines) + 1)
        for k, ln in enumerate(lines[:end - 1], start=1):
            if not GROUP.match(ln) and re.match(r'^\s*/\*(?:(?![\w/])[^\[])*\[[^\]]+\].*?\*/', ln):
                fails.append(f"line {k}: a group comment stands on a line of its own — the site skips what follows it on the line")
        once = {name for name, ks in top.items() if ks[0] < end}   # the settings and the values under [Hidden]
        defs = set_at_top(code, DEFINITION)
        once |= set(defs)
        places = {name: [f"line {k}" for k in ks] for name, ks in {**top, **defs}.items()}
        for lib in dict.fromkeys(re.findall(r'^\s*include\s*<([^>]+)>', src, re.M)):   # flatten_scad.py puts its values under [Hidden]
            path = os.path.join(os.path.dirname(os.path.abspath(a.scad)), lib)
            lib_code = code_only(open(path, encoding="utf-8").read()) if os.path.exists(path) else ""
            for name in [*set_at_top(lib_code), *set_at_top(lib_code, DEFINITION)]:
                places.setdefault(name, []).append(lib)
                once.add(name)
        for name, where in places.items():
            if name in once and len(where) > 1:
                fails.append(f"{name}: {'defined' if ' ' in name else 'set'} more than once ({', '.join(where)}) — the last one wins, and the "
                             "Customizer file puts the values of a library after the settings and its modules at the end: choose another name; "
                             "for another value than the library's, change it in the part's own common.scad")
        for name, (i, spec, text, value, group) in plines.items():
            problem = widget_problem(value, spec) if spec else None
            if problem and (customizer or "formula" not in problem):   # the working file: reported above
                fails.append(f"{name} (line {i + 1}): {problem}")
            if value.startswith('"') and not spec:   # a free text: the site cuts the default at its limit, 120 letters at most
                n, limit = len(re.sub(r'\\.', "x", value[1:-1])), min(120, int((re.match(r'\d+(?=\s|$)', text) or ["120"])[0]))
                if n > limit:
                    fails.append(f"{name} (line {i + 1}): the default has {n} letters, its limit is {limit} — the site cuts it off there")
            if customizer and group.lower() == "preview":
                fails.append(f"{name} (line {i + 1}): the [Preview] group does nothing on the site — regenerate the file with flatten_scad.py")
        for k, text in assert_texts(src, code):
            for name in plines:
                if "_" in name and re.search(rf"\b{name}\b", text):
                    fails.append(f"line {k}: visitors read the text of an assert() — write "
                                 f"\"{name.replace('_', ' ').strip().capitalize()}\", not {name}")

    # widgets as the Customizer sees them
    osc = pick_openscad(a.openscad)
    params = None
    if osc:
        data, err = param_export(osc, a.scad)
        if data is None:
            fails.append(f"OpenSCAD could not read the parameters: {err.strip()}")
        else:
            params = data.get("parameters", [])
    else:
        notes.append("openscad-fast is not installed: widget checks skipped (install_openscad.sh)")
    if params is not None:
        below = [p.get("name") for p in params if p.get("name") not in plines] if customizer else []
        if below:
            fails.append(f"{', '.join(below)}: OpenSCAD and the site offer this, but sweep.py and this check read no setting there: it stands "
                         "below the first module or function (in the working file, move it up to the other settings), or a /* comment */ on "
                         "one line ended the [Hidden] group (write that comment with //)")
        for p in params:
            name, t = p.get("name"), p.get("type")
            if name not in plines:
                continue   # a parameter of an included library (the working file's Customizer does not list those)
            if not p.get("caption"):
                fails.append(f"{name}: no help text on the line above")
            init = p.get("initial")
            if isinstance(init, list):
                fails.append(f"{name}: a vector shows as spin boxes — use one slider per value and build the vector in the derived values")
                continue
            if t == "number" and not p.get("options") and ("min" not in p or "max" not in p):
                fails.append(f"{name}: a number without a slider or menu — add  // [min:step:max]  or  // [3:M3, 6:M6]")
            if t == "string" and not p.get("options"):
                words = compared_words(src, name)
                if words:
                    fails.append(f"{name}: the model compares it with fixed values ({', '.join(repr(w) for w in words)}) — make it a menu "
                                 f"// [{', '.join(w + ':' + w.capitalize() for w in words)}]")
                else:
                    notes.append(f"{name}: free text box (fine for custom text such as a label; a fixed set of values needs a menu)")
            if name == "part" and p.get("options"):
                vals = [str(o.get("value")) for o in p["options"]]
                comps = [v for v in vals if v not in ("all", "assembly") and not v.startswith("coupon")]
                if len(comps) >= 2:
                    for need, what in (("all", "all parts on one print plate"), ("assembly", "the assembled view")):
                        if need not in vals:
                            fails.append(f"part: {len(comps)} components but no `{need}` option ({what})")

    # language level: the native 2021.01 binary must open the file (quick echo export, no geometry)
    native = shutil.which("openscad")
    if native:
        try:
            ver = subprocess.run([native, "--version"], capture_output=True, text=True, timeout=60)
            if "2021.01" in (ver.stdout + ver.stderr):
                tmp = tempfile.mkdtemp(prefix="lint21_")
                try:
                    echo = os.path.join(tmp, "x.echo")
                    p = subprocess.run([native, "-o", echo, "--export-format", "echo", os.path.abspath(a.scad)],
                                       capture_output=True, text=True, timeout=300, cwd=os.path.dirname(os.path.abspath(a.scad)))
                    out21 = p.stdout + p.stderr + (open(echo, encoding="utf-8", errors="replace").read() if os.path.exists(echo) else "")
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
                errs = [l for l in out21.splitlines()
                        if "ERROR" in l or "Parser error" in l or "unknown function" in l or "unknown module" in l]
                if p.returncode != 0 or errs:
                    fails.append("does not open in OpenSCAD 2021.01 (the language level of every delivered file): "
                                 + ("; ".join(errs[:2]) or f"exit {p.returncode}"))
        except Exception as e:  # pragma: no cover
            notes.append(f"OpenSCAD 2021.01 parse check skipped: {e}")
    else:
        notes.append("native openscad 2021.01 not installed: language-level check skipped")

    kind = "Customizer file" if customizer else "working file"
    for n in notes:
        print("NOTE", n)
    for f in fails:
        print("FAIL", f)
    print(("PASS" if not fails else "FAIL") + f"  {a.scad} ({kind}, {len(plines)} parameters)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
