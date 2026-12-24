#!/usr/bin/env python3
"""sweep.py — parameter sweep for any Customizer-ready OpenSCAD file (MSF "3D Printing for All").

Reads the Customizer parameters of a .scad file — the block before `// ===== Derived values =====` (or the
first module / function), [Hidden] excluded — with their widgets: slider `// [min:max]` or
`// [min:step:max]`, menu `// [a, b]` / `// [a:Label, b:Label]` / `// [3:M3, 6:M6]`, checkbox (true/false).

Cases (T1 - T3, references/verification.md §10.1)
  defaults       the default set (T1)
  slider cases   every slider at both ends and at --interior values inside its range (default 3, off the
                 round numbers where the step allows), the other parameters at their defaults (T2)
  menu cases     every other menu value and checkbox state, the others at their defaults (T2)
  --per part     all of the above once for every value of the named menu(s): every component, the plate and
                 the assembly at the slider ends (T2)
  --random N     N cases that move every slider, menu and checkbox at once (seeded, so reproducible), cycling
                 through every `part` and `preset` value: the interactions that one-parameter cases never
                 reach (T2 random probe). The cases are saved as a --spec file for re-runs.
Each case is classified
  PASS   rendered, STL written, and no warning that means a broken case
  GUARD  an assert() stopped it; the message is recorded. In a slider, menu or checkbox case (the other
         parameters at their defaults) a guard is a T3 failure: the user meets it with one click, so narrow
         the range or let the sizes that depend on it follow (0 = automatic). A guard at the defaults is a
         T1 failure. In a --random or --spec case a guard is the right answer to an invalid combination.
  FAIL   any other error (OpenSCAD can print one, leave the piece out and still end well), a timeout, an
         empty STL, or a warning that means the case did not test what it says: an unknown variable (a -D
         value OpenSCAD could not read, e.g. Python's True), an unknown module or function, a missing library,
         an undefined operation, an argument a module does not have, a size or angle that is no number, a
         piece left out, a 2-manifold or CGAL error.
A PASS whose STL holds the same part as the defaults of its group is marked NO EFFECT: the parameter changed
nothing, usually because the feature it drives is switched off at the defaults. Sweep it again with that
feature on (--fixed).
It refuses a case whose parameter is not a Customizer parameter of the file (OpenSCAD would silently ignore
the -D and the case would test nothing): for --spec, --params, --fixed and --per alike.
A model announces what its STL is, and the check settings for it, with one echo that --check passes on to
check_stl.py (the per-variant tokens win over --sections and --allow-bridges):
  echo("CHECK expect_bodies=2")                           an all-parts print plate
  echo("CHECK view_only expect_bodies=2")                 an assembled view (not for printing)
  echo("CHECK sections=5,20 min_wall=1.2 allow_bridges max_size=250 expect_voids=1 printer=XL")
  echo("CHECK mm_set=medal")                         one colour piece of a multi-material set (mesh and size only)

Usage
  python3 sweep.py part.scad                       # auto cases from the Customizer
  python3 sweep.py part.scad --params wall_t,drain # only these parameters
  python3 sweep.py part.scad --per part --check    # the auto cases once per component, plate and assembly
  python3 sweep.py part.scad --random 60 --seed 1 --check --check-every 5 --report docs/verification/export/sweep_random.txt
  python3 sweep.py part.scad --spec cases.json     # explicit cases (see below)
  python3 sweep.py part.scad --check --sections auto --report docs/verification/export/sweep_report_$(date +%F).txt
  python3 sweep.py part.scad --check --report r.txt --resume      # skip the cases already in r.txt
  python3 sweep.py --merge r1.txt r2.txt --report all.txt       # one report and SUMMARY over chunked runs
The report is written line by line, so a run that is stopped keeps what it did; --resume continues it.
Every run starts with a header line that ends in its label (fixed overrides, --per, --random and its seed,
--spec, the checks, and a mark of the model's code without its comments). --merge keeps every case of every
chunk (key: file, label and case name; a later report of the same label replaces the earlier line of a case)
and --resume skips only the cases recorded under the same label: after a change of the code every case runs
again. --merge ends with exit code 1 when a report was stopped half-way (INCOMPLETE) or results of an earlier
state of the code are left (OLD RESULTS).
Long sweeps: run in the foreground in chunks (--params a,b,c), one report per chunk, then --merge.
Every PASS STL is cleaned of zero-area specks (stl_clean.py) before check_stl.py runs; the reason column says so.

cases.json: {"cases": [{"name": "wide", "D": {"dev_w": 150, "part": "holder", "drain": true}}, ...]}
  JSON true / false / null are written as true / false / undef, never as Python's True / False / None.
Fixed overrides for every case: --fixed 'part="holder"'
"""
import argparse
import contextlib
import hashlib
import itertools
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True   # no __pycache__ next to the scripts (it breaks `cp scripts/* tools/`)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # the other scripts, also with python3 -I

ASSIGN = re.compile(r'^\s*([A-Za-z_]\w*)\s*=\s*((?:"(?:[^"\\]|\\.)*"|[^;"])+?)\s*;\s*(?://\s*(.*))?$')
GROUP = re.compile(r'^\s*/\*(?:(?![\w/])[^\[])*\[([^\]]+)\](?:(?!\*/).)*\*/\s*(?:/\*(?:(?!\*/).)*\*/\s*)*(?://.*)?$')
END = re.compile(r'^\s*(//\s*=+\s*derived|module\s|function\s)', re.I)
NUM = r'-?(?:\d+\.?\d*|\.\d+)(?:[eE]-?\d+)?'
RANGE = re.compile(rf'^\[\s*{NUM}\s*(?::\s*{NUM}\s*){{1,2}}\]$')
CHECK_RE = re.compile(r'^ECHO: (?:\w+ = )?"[ \t]*CHECK\b:?(.*)', re.M)
# Warnings that mean the case did not test what it says (keep in step with FATAL_RE in export.sh)
FATAL = re.compile(r"unknown variable|unknown module|unknown function|undefined operation|not specified as parameter|"
                   r"too many unnamed arguments|2-manifold|cgal error|unable to convert|can't open|can't find|couldn't be opened|"
                   r"ignoring [23]d child|problem converting rotate|not-a-number|bad range parameter|range check failed|"
                   r"point index|conversion failed|should be a number|could not be converted|invalid type|"
                   r"children index|bad parameter type|support child modules|does not match|requires|unknown value for|"
                   r"for cross\(\)|infinite or nan|but step is", re.I)
RESULT_LINE = re.compile(r"^(PASS|GUARD|FAIL)\s+(.+?)\s+(\d+(?:\.\d+)?)s(?:\s|$)")
LABEL_RE = re.compile(r" — label: (.*)$")


def parse_params(path):
    """Customizer parameters: {name: {"default", "kind": range|dropdown|bool|number|string|other, ...}}."""
    from lint_customizer import code_only
    params, group, src = {}, "", open(path, encoding="utf-8").read()
    for line, code in zip(src.split("\n"), code_only(src).split("\n")):   # code: without comments and texts
        if END.match(line) and (code.strip() or line.lstrip().startswith("//")):   # not a word in a /* comment */
            break
        g = GROUP.match(line)
        if g:
            group = g.group(1).strip()
            continue
        if group.lower() == "hidden":
            continue
        m = ASSIGN.match(line)
        if not m or not code.strip() or m.group(1) in params:
            continue
        name, default, ann = m.group(1), m.group(2).strip(), (m.group(3) or "").strip()
        spec = ann.split("]")[0] + "]" if ann.startswith("[") else ""
        info = {"default": default, "kind": "other", "string": default.startswith('"')}
        if default in ("true", "false"):
            info["kind"] = "bool"
        elif spec and RANGE.match(spec):
            nums = [float(x) for x in re.findall(NUM, spec)]
            info.update(kind="range", min=nums[0], max=nums[-1], step=nums[1] if len(nums) == 3 else None)
        elif spec:
            opts = [o.strip() for o in spec[1:-1].split(",") if o.strip()]
            info.update(kind="dropdown", options=[o.split(":")[0].strip().strip('"') for o in opts])
        elif re.fullmatch(NUM, default):
            info["kind"] = "number"
        elif info["string"]:
            info["kind"] = "string"
        params[name] = info
    return params


def scad_literal(value):
    """A Python / JSON value as OpenSCAD source: true / false / undef, never True / False / None."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "undef"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(f'"{v}"' if isinstance(v, str) else scad_literal(v) for v in value) + "]"
    return str(value)


def fmt(name, value, params):
    """Format a -D override: quoted only when the parameter is a string; booleans as true / false."""
    is_string = params.get(name, {}).get("string")
    if isinstance(value, str):
        v = value
        if not is_string and v in ("True", "False", "None"):   # Python spelling typed into a spec by hand
            v = {"True": "true", "False": "false", "None": "undef"}[v]
    else:
        v = scad_literal(value)
    if is_string and not v.startswith('"'):
        v = f'"{v}"'
    return f"{name}={v}"


def snap(info, v):
    """A slider value on the slider's grid (its step, else 1 for whole-number sliders, else 0.01)."""
    lo, hi = info["min"], info["max"]
    step = info.get("step")
    if not step:
        whole = all(float(x).is_integer() for x in (lo, hi)) and re.fullmatch(r'-?\d+', info["default"] or "")
        step = 1.0 if whole else 0.01
    k = round((v - lo) / step)
    out = min(max(lo + k * step, lo), hi)
    decimals = max(0, -int(f"{step:e}".split("e")[1])) + 2
    out = round(out, decimals)
    return int(out) if float(out).is_integer() else out


def auto_cases(params, only=None, interior=3):
    cases = [{"name": "defaults", "D": {}, "kind": "defaults"}]
    for name, info in params.items():
        if only and name not in only:
            continue
        if info["kind"] == "range":
            try:
                dflt = float(info["default"])
            except ValueError:
                dflt = None
            for end, v in (("min", info["min"]), ("max", info["max"])):
                if v != dflt:   # an end at the default is the defaults case itself
                    cases.append({"name": f"{name}={end}({v:g})", "D": {name: v}, "end": True, "kind": "auto"})
            seen = {info["min"], info["max"], dflt}
            for j in range(interior):   # inside the range, off the round numbers (0.037 offset)
                f = min((j + 1) / (interior + 1) + 0.037, 0.99)
                v = snap(info, info["min"] + f * (info["max"] - info["min"]))
                if float(v) in seen:
                    continue
                seen.add(float(v))
                cases.append({"name": f"{name}={v:g}", "D": {name: v}, "kind": "auto"})
        elif info["kind"] == "dropdown":
            for o in info["options"]:
                if o != info["default"].strip('"'):
                    cases.append({"name": f"{name}={o}", "D": {name: o}, "kind": "auto"})
        elif info["kind"] == "bool":
            other = "false" if info["default"] == "true" else "true"
            cases.append({"name": f"{name}={other}", "D": {name: other}, "kind": "auto"})
    return cases


def per_cases(params, base, per):
    """The auto cases once for every combination of the --per menus (a case that sets a --per menu is dropped:
    the group's own defaults case covers it)."""
    names = list(per)
    values = [params[p]["options"] if params[p]["kind"] == "dropdown" else ["true", "false"] for p in names]
    out = []
    for combo in itertools.product(*values):
        tag = ",".join(f"{p}={v}" for p, v in zip(names, combo))
        for c in base:
            if any(p in c["D"] for p in names):
                continue
            d = dict(zip(names, combo)); d.update(c["D"])
            out.append(dict(c, name=f"{tag}:{c['name']}", D=d, group=tag))
    return out


def random_cases(params, n, seed, only=None, skip=(), p_end=0.25):
    """n cases that set every slider, menu and checkbox at once; `part` and `preset` cycle through all values."""
    rng = random.Random(seed)
    cycled = [p for p in ("part", "preset") if p in params and params[p]["kind"] == "dropdown" and p not in skip]
    cases = []
    for i in range(n):
        d, k = {}, i
        for p in cycled:
            opts = params[p]["options"]
            d[p] = opts[k % len(opts)]
            k //= len(opts)
        for name, info in params.items():
            if name in d or name in skip or (only and name not in only):
                continue
            if info["kind"] == "range":
                r = rng.random()
                v = info["min"] if r < p_end / 2 else info["max"] if r < p_end else rng.uniform(info["min"], info["max"])
                d[name] = snap(info, v)
            elif info["kind"] == "dropdown":
                d[name] = rng.choice(info["options"])
            elif info["kind"] == "bool":
                d[name] = rng.choice(["true", "false"])
        cases.append({"name": f"random_{i + 1:02d}", "D": d, "kind": "random"})
    return cases


def check_args_from(out):
    """Parse every line `ECHO: "CHECK expect_bodies=2 view_only sections=5,20 min_wall=1.2"` into check_stl arguments, as
    export.sh does: of a setting given twice the first one counts, and a word that is no check setting is refused."""
    ca = {}
    for tok in reversed(" ".join(CHECK_RE.findall(out)).replace('"', "").split()):
        key, _, val = tok.partition("=")
        try:
            if key == "expect_bodies":
                ca["expect_bodies"] = int(float(val))
            elif key == "max_size":
                ca["max_size"] = float(val)
            elif key == "view_only":
                ca["view_only"] = True
            elif key == "sections":
                ca["sections"] = "" if val in ("", "none") else val
            elif key == "min_wall":
                ca["min_wall"] = float(val)
            elif key == "allow_bridges":
                ca["allow_bridges"] = True
            elif key == "expect_voids":
                ca["expect_voids"] = int(float(val))
            elif key == "printer":
                ca["printer"] = val
            elif key == "mm_set":
                ca["mm_piece"] = True
            elif key not in ("mm_whole", "plate"):
                raise ValueError
        except ValueError:
            ca["odd"] = f"{tok} {ca.get('odd', '')}".strip()
    return ca


def broken(line):
    """True for a message of a broken render: any error, or one of the warnings above. OpenSCAD writes a file anyway."""
    return line.startswith(("ERROR:", "EXPORT-ERROR:")) or bool(line.startswith("WARNING:") and FATAL.search(line))


def run_case(openscad, scad, case, params, fixed, outdir, timeout):
    stl = os.path.join(outdir, re.sub(r"[^\w.=-]+", "_", case["name"]) + ".stl")
    with contextlib.suppress(FileNotFoundError):
        os.remove(stl)
    defs = [fmt(k, v, params) for k, v in case["D"].items()] + list(fixed)
    cmd = [openscad, "-o", stl, "--export-format", "binstl"]
    for d in defs:
        cmd += ["-D", d]
    cmd.append(scad)
    base = {"name": case["name"], "D": defs, "stl": None}
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        out, rc = p.stdout + p.stderr, p.returncode
    except subprocess.TimeoutExpired:
        return dict(base, status="FAIL", reason=f"timeout after {timeout} s", seconds=timeout)
    secs = round(time.time() - t0, 1)
    lines = [re.sub(r"^\[OpenSCAD[^\]]*\]:\s*", "", l) for l in out.splitlines()]   # tolerate an older wrapper's prefix
    guards = [l for l in lines if l.startswith("ERROR: Assertion")]   # their text is the model's own: no word in it counts
    fatal = [l for l in lines if broken(l) and l not in guards]
    unknown = [l for l in fatal if re.search(r"unknown (variable|module|function)", l, re.I)]
    if unknown:   # a name OpenSCAD could not resolve: the case is broken whatever a guard says next
        return dict(base, status="FAIL", reason="broken case: " + unknown[0].strip()[:300], seconds=secs)
    if guards:
        return dict(base, status="GUARD", reason=guards[0].strip()[:300], seconds=secs)
    if fatal:
        return dict(base, status="FAIL", reason="broken case: " + fatal[0].strip()[:300], seconds=secs)
    if rc == 0 and os.path.exists(stl) and os.path.getsize(stl) > 84:
        warn = [l for l in lines if l.startswith("WARNING")]
        ca = check_args_from("\n".join(lines))
        if "odd" in ca:
            return dict(base, status="FAIL", reason=f"not a check setting: {ca['odd']} (write echo(\"CHECK name=value name=value\"), "
                        "no blank inside a setting)", seconds=secs)
        sig = hashlib.sha1(open(stl, "rb").read()).hexdigest()   # before stl_clean touches it
        return dict(base, status="PASS", reason="; ".join(warn[:3]), stl=stl, seconds=secs, check_args=ca, sig=sig)
    err = [l for l in lines if l.startswith(("ERROR", "WARNING")) or "FAILED" in l]
    reason = err[0] if err else ("no geometry: " + next((l for l in lines if "empty" in l.lower()), "no STL written"))
    return dict(base, status="FAIL", reason=reason.strip()[:300], seconds=secs)


def same_part(stl, ref):
    """True when two STL files that are not byte-identical still hold the same part: OpenSCAD 2026.08.01 cuts some models
    into slightly different triangles in every run."""
    try:
        if abs(os.path.getsize(stl) - os.path.getsize(ref)) > 0.02 * os.path.getsize(ref):
            return False
        from compare_meshes import compare
        from stl_clean import clean
        with tempfile.TemporaryDirectory() as tmp:   # cleaned copies: a speck of no size is no difference
            a, b = (shutil.copy(f, os.path.join(tmp, n)) for f, n in ((stl, "a.stl"), (ref, "b.stl")))
            clean(a); clean(b)
            return compare(a, b)[0] != "different"
    except Exception:   # a package is missing, or another sweep uses this folder: only a hint is lost
        return False


def model_mark(*files):
    """Short mark of the state of a model: the code of these files and of every file they read, without comments."""
    h, todo, seen = hashlib.sha1(), [f for f in files if f], set()
    while todo:
        f = os.path.abspath(todo.pop())
        if f not in seen and os.path.isfile(f):
            seen.add(f)
            src = open(f, encoding="utf-8", errors="replace").read()
            h.update(re.sub(r'("(?:[^"\\]|\\.)*")|(?:\s|//[^\n]*|/\*.*?(?:\*/|\Z))+', lambda m: m.group(1) or " ", src, flags=re.S).strip().encode())
            todo += [os.path.join(os.path.dirname(f), x) for x in re.findall(r"^\s*(?:include|use)\s*<([^>]+)>", src, re.M)]
    return h.hexdigest()[:10]


def read_label(header):
    m = LABEL_RE.search(header)
    return m.group(1) if m else None


def done_cases(report, label):
    """Case lines already recorded under the same label in an earlier (possibly interrupted) report."""
    names, cur = {}, None
    if report and os.path.exists(report):
        for line in open(report, encoding="utf-8"):
            line = line.rstrip("\n")
            if line.startswith("sweep of"):
                cur = read_label(line)
                continue
            m = RESULT_LINE.match(line)
            if m and cur == label:
                names[m.group(2).strip()] = line
    return names


def summarize(case_lines):
    """SUMMARY lines for a list of report lines; returns (lines, exit code)."""
    n = {s: sum(1 for l in case_lines if l.startswith(s)) for s in ("PASS", "GUARD", "FAIL")}
    out = [f"SUMMARY: {n['PASS']} PASS, {n['GUARD']} GUARD, {n['FAIL']} FAIL of {len(case_lines)}"]
    t3 = [RESULT_LINE.match(l).group(2).strip() for l in case_lines if l.startswith("GUARD") and "T3:" in l]
    if t3:
        out.append(f"T3 FAIL ({len(t3)}): stopped by a guard with the other parameters at their defaults: {', '.join(t3)} — "
                   "the user meets this with one click: narrow the range, or let the sizes that depend on it follow "
                   "(0 = automatic) (T3, references/verification.md)")
    noeff = [RESULT_LINE.match(l).group(2).strip() for l in case_lines if l.startswith("PASS") and "NO EFFECT" in l]
    if noeff:
        shown = ", ".join(noeff[:20]) + (f" … ({len(noeff) - 20} more)" if len(noeff) > 20 else "")
        out.append(f"NO EFFECT ({len(noeff)}): the STL equals the defaults of its group: {shown} — the parameter shapes another "
                   "part (sweep with --per part) or drives a feature that is off at the defaults (sweep again with it on: "
                   "--fixed), or it is preview-only")
    return out, (1 if n["FAIL"] or t3 else 0)


def merge(reports, out):
    """Combine chunk reports. Key = (file, label, case name): every chunk keeps its cases; within one label a
    later line of the same case replaces the earlier one (a re-run). One SUMMARY for all; exit code 1 when a report
    was stopped before its SUMMARY, or when results of two states of a model are left."""
    chunks, stopped, states = {}, [], {}
    for r in reports:
        key, state, last = (os.path.basename(r), "?"), "", ""
        for line in open(r, encoding="utf-8"):
            line = line.rstrip("\n")
            last = line if line.startswith(("sweep of", "SUMMARY:", "INCOMPLETE", "OLD RESULTS")) else last
            if line.startswith("sweep of"):
                scad = line[len("sweep of "):].split(" — ")[0]
                label, _, state = (read_label(line) or "? " + os.path.basename(r)).partition("; model ")
                key = (scad, label)
                chunks.setdefault(key, {"heads": [], "cases": {}})["heads"].append(line)
                continue
            m = RESULT_LINE.match(line)
            if m:
                chunks.setdefault(key, {"heads": [], "cases": {}})["cases"][m.group(2).strip()] = line
                states[key + (m.group(2).strip(),)] = state
        if not last.startswith("SUMMARY:"):
            stopped.append(r)
    lines, all_cases = [f"merged report of {len(reports)} report(s), {len(chunks)} chunk(s):"], []
    for c in chunks.values():
        lines += c["heads"] + list(c["cases"].values())
        all_cases += list(c["cases"].values())
    summ, rc = summarize(all_cases)
    if stopped:
        summ.append(f"INCOMPLETE: stopped before the last case: {', '.join(stopped)} — run that sweep again with --resume, then merge")
    now = {f: model_mark(f) for f in {k[0] for k in states} if os.path.isfile(f)}   # the models as they are at present
    old = sorted({k[0] for k, v in states.items() if (v and not v.startswith(now.get(k[0], "")))
                  or len({s for n, s in states.items() if n[0] == k[0]}) > 1})
    if old:
        summ.append(f"OLD RESULTS: {', '.join(old)}, a library or the zones file was changed after or between these sweeps — run them again without --resume, then merge only the new reports")
    rc = 1 if stopped or old else rc
    text = "\n".join(lines + summ) + "\n"
    if out:
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        open(out, "w", encoding="utf-8").write(text)
    print(text, end="")
    return rc


def pick_openscad():
    here = os.path.dirname(os.path.abspath(__file__))
    fast = os.path.join(here, "openscad-fast")
    if os.path.exists(fast):
        try:
            if subprocess.run(["bash", fast, "--version"], capture_output=True, timeout=60).returncode == 0:
                return fast
        except Exception:
            pass
    return "openscad"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scad", nargs="?")
    ap.add_argument("--merge", nargs="+", metavar="REPORT", help="combine chunk reports into --report")
    ap.add_argument("--spec", help="JSON file with explicit cases")
    ap.add_argument("--params", help="comma list: only sweep (or randomise) these parameters")
    ap.add_argument("--fixed", action="append", default=[], help="-D override applied to every case, e.g. 'part=\"holder\"'")
    ap.add_argument("--per", default="", help="comma list of menus or checkboxes: run the auto cases once per value (e.g. part)")
    ap.add_argument("--interior", type=int, default=3, help="slider values inside the range per slider (default 3; 0 = ends only)")
    ap.add_argument("--random", type=int, default=0, metavar="N", help="N random multi-parameter cases instead of the auto cases")
    ap.add_argument("--seed", type=int, default=1, help="seed of --random (default 1)")
    ap.add_argument("--openscad", default=None, help="default: openscad-fast (Manifold) if it works, else openscad")
    ap.add_argument("--out", help="folder for the STL files (default: in sweep_out, one folder per model and --report)")
    ap.add_argument("--timeout", type=int, default=180)
    ap.add_argument("--check", action="store_true", help="run check_stl.py on every PASS case")
    ap.add_argument("--check-every", type=int, default=1, metavar="K",
                    help="with --check: sections and walls on every K-th PASS case only, the mesh checks on all (default 1)")
    ap.add_argument("--sections", default="", help="passed to check_stl.py (numbers, NN%%, top-D or auto)")
    ap.add_argument("--allow-bridges", action="store_true")
    ap.add_argument("--zones", default=None, help="classified exception zones for the section check (check_stl.py --zones); "
                                                  "a zone's variant is matched against the case's part value")
    ap.add_argument("--report", default="", help="write the text report here, line by line")
    ap.add_argument("--resume", action="store_true", help="skip the cases already recorded in --report and append")
    a = ap.parse_args(argv)
    if a.merge:
        return merge(a.merge, a.report)
    if not a.scad:
        ap.error("give the .scad file (or --merge REPORT ...)")
    if sum(bool(x) for x in (a.spec, a.random, a.per)) > 1:
        ap.error("--spec, --random and --per are separate kinds of run: use one at a time")
    a.out = a.out or os.path.join("sweep_out", "_".join(os.path.splitext(os.path.basename(f))[0] for f in (a.scad, a.report) if f))   # side by side
    own_zones = os.path.splitext(a.scad)[0] + "_zones.json"
    if a.zones is None and os.path.exists(own_zones):   # as export.sh does
        a.zones = own_zones

    a.openscad = a.openscad or pick_openscad()
    if a.openscad.endswith("openscad-fast") and not os.access(a.openscad, os.X_OK):
        os.chmod(a.openscad, 0o755)   # git does not always keep the executable bit
    params = parse_params(a.scad)
    only = set(p.strip() for p in a.params.split(",") if p.strip()) if a.params else None
    if only and only - set(params):
        print("REFUSED: --params names that are not Customizer parameters of the file:", ", ".join(sorted(only - set(params))))
        return 2
    fixed_names = {f.split("=", 1)[0].strip() for f in a.fixed}
    per = [p.strip() for p in a.per.split(",") if p.strip()]
    bad_per = [p for p in per if p not in params or params[p]["kind"] not in ("dropdown", "bool") or p in fixed_names]
    if bad_per:
        print("REFUSED: --per needs menus or checkboxes of the file that --fixed does not set:", ", ".join(bad_per))
        return 2
    if a.spec:
        spec = json.load(open(a.spec))
        if not isinstance(spec, dict) or not isinstance(spec.get("cases"), list):
            print('REFUSED: --spec must be a JSON object {"cases": [{"name": ..., "D": {...}}, ...]}')
            return 2
        cases = [dict(c, kind="spec") for c in spec["cases"]]
    elif a.random:
        cases = random_cases(params, a.random, a.seed, only, skip=fixed_names)
    else:
        cases = [c for c in auto_cases(params, only, max(0, a.interior)) if not fixed_names & set(c["D"])]   # --fixed wins: not swept
        if per:
            cases = per_cases(params, cases, per)
    unknown = sorted(({k for c in cases for k in c["D"]} | fixed_names) - set(params))
    if unknown:
        print("REFUSED: these are not Customizer parameters of the file (OpenSCAD would ignore them):", ", ".join(unknown))
        return 2
    os.makedirs(a.out, exist_ok=True)
    if a.random:
        rpath = os.path.join(a.out, f"random_cases_seed{a.seed}.json")
        json.dump({"cases": [{"name": c["name"], "D": c["D"]} for c in cases]}, open(rpath, "w"), indent=1)

    label = "; ".join(x for x in (("fixed " + " ".join(a.fixed)) if a.fixed else "",
                                  ("per " + ",".join(per)) if per else "",
                                  f"random {a.random} seed {a.seed}" if a.random else "",
                                  ("spec " + os.path.basename(a.spec)) if a.spec else "") if x) or "defaults"
    if a.random or a.spec:   # the names of these cases say nothing about their values
        label += "; cases " + hashlib.sha1(json.dumps([[c["name"], c["D"]] for c in cases]).encode()).hexdigest()[:6]
    label += (f"; check {a.sections or 'mesh only'}" + f" every {a.check_every}" * (a.check_every > 1)
              + " bridges allowed" * a.allow_bridges) if a.check else "; no check"
    label += f"; model {model_mark(a.scad)}" + f" zones {model_mark(a.zones)}" * bool(a.zones)   # --resume and --merge take over results of this state of the model only
    previous = done_cases(a.report, label) if a.resume else {}
    rep = None
    if a.report:
        os.makedirs(os.path.dirname(os.path.abspath(a.report)), exist_ok=True)
        rep = open(a.report, "a" if a.resume else "w", encoding="utf-8")

    def emit(line):
        print(line, flush=True)
        if rep:
            rep.write(line + "\n"); rep.flush()

    emit(f"sweep of {a.scad} — {len(cases)} cases — {time.strftime('%Y-%m-%d %H:%M')} — engine {os.path.basename(a.openscad)}"
         + (f" — resuming, {len(previous)} cases already done" if previous else "")
         + (f" — cases saved in {rpath}" if a.random else "") + f" — label: {label}")
    texts = [n for n, i in params.items() if i["kind"] == "string"]
    if texts and not a.spec:
        emit(f"NOTE: not swept, a text: {', '.join(texts)} — test the longest text its limit allows with --spec (T13)")
    results, case_lines, ref_sig, ref_stl, n_pass = [], [], {}, {}, 0
    for c in cases:
        group = c.get("group", "")
        if c["name"] in previous:
            line = previous[c["name"]]
            results.append({"name": c["name"], "status": line.split()[0], "reason": line, "resumed": True})
            case_lines.append(line)
            if c["kind"] == "defaults" or c["name"].endswith(":defaults"):   # the reference for NO EFFECT, if its STL is still there
                old = os.path.join(a.out, re.sub(r"[^\w.=-]+", "_", c["name"]) + ".stl")
                if os.path.exists(old):
                    ref_sig[group], ref_stl[group] = hashlib.sha1(open(old, "rb").read()).hexdigest(), old
            continue
        r = run_case(a.openscad, a.scad, c, params, a.fixed, a.out, a.timeout)
        is_defaults = c["kind"] == "defaults"
        if is_defaults and r["status"] == "PASS":
            ref_sig[group], ref_stl[group] = r["sig"], r["stl"]
        if r["status"] == "GUARD" and is_defaults:
            r["status"], r["reason"] = "FAIL", "T1: the defaults are stopped by a guard — " + r["reason"]
        elif r["status"] == "GUARD" and c["kind"] == "auto":
            r["reason"] = "T3: " + r["reason"]
        if r["status"] == "PASS" and c["kind"] == "auto" and group in ref_sig and (
                ref_sig[group] == r["sig"] or same_part(r["stl"], ref_stl[group])):
            r["reason"] = "NO EFFECT (same STL as the defaults)" + ("; " + r["reason"] if r["reason"] else "")
        if r["status"] == "PASS" and a.check:
            try:
                sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
                from check_stl import check_file
                from stl_clean import clean
                nspeck, _ = clean(r["stl"])
                if nspeck:
                    r["reason"] = (r["reason"] + "; " if r["reason"] else "") + f"{nspeck} speck(s) removed by stl_clean"
                kw = {"sections": a.sections, "allow_bridges": a.allow_bridges, "zones": a.zones}
                part = next((d.split("=", 1)[1].strip('"') for d in r["D"] if d.startswith("part=")),
                            (params.get("part") or {}).get("default", "").strip('"') or None)
                kw["variant"] = part   # zones written for a part value apply to every case that exports that part
                kw.update(r.get("check_args", {}))
                n_pass += 1
                if a.check_every > 1 and (n_pass - 1) % a.check_every:
                    kw["sections"] = ""   # the mesh checks on every case, sections and walls on every K-th
                chk = check_file(r["stl"], **kw)
                if not chk["ok"]:
                    r["status"] = "FAIL"
                    r["reason"] = "check_stl: " + "; ".join(chk["fail"])
                elif chk["warn"]:
                    r["reason"] = (r["reason"] + "; " if r["reason"] else "") + "check_stl warn: " + "; ".join(chk["warn"])
            except Exception as e:  # pragma: no cover
                r["status"] = "FAIL"
                r["reason"] = f"check_stl could not run: {e}"
        if r["status"] == "FAIL" and c["kind"] in ("random", "spec"):
            r["reason"] += "  | -D " + " ".join(r["D"])   # the combination, so the case can be run again by hand
        r.pop("sig", None)
        results.append(r)
        line = f"{r['status']:5s}  {r['name']:40s} {r['seconds']:>6}s  {r['reason']}"
        case_lines.append(line)
        emit(line)
    summ, rc = summarize(case_lines)
    for line in summ:
        emit(line)
    if rep:
        rep.close()
    with open(os.path.join(a.out, "sweep_results.json"), "w") as f:
        json.dump(results, f, indent=2)
    return rc


if __name__ == "__main__":
    sys.exit(main())
