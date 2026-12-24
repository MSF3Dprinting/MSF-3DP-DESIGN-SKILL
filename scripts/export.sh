#!/usr/bin/env bash
# export.sh — export every variant of a part: STL (binary, print position), checks, renders, log.
# MSF "3D Printing for All". Works with any Customizer-ready .scad.
#
# Usage:  bash scripts/export.sh <item.scad> <version> [variants.txt] [context_scene.scad]
#   variants.txt: one variant per line:   <name> | <-D overrides, space separated> | [xN = N identical copies]
#                 e.g.   holder      | part="holder"
#                        holder_wide | part="holder" dev_w=120
#                        rib         | part="rib" | x10          -> rib_1 ... rib_10 as separate STL files
#                        plate       | part="all"                -> all parts on one print plate
#                        assembly    | part="assembly"           -> assembled view, goes to stl/view_only/
#                 A text stands in double quotes and may contain spaces, but not the sign |:   label | label_text="BED 12"
#                 Lines starting with # and blank lines are ignored. Every variant has a name of its own. Refused, because
#                 OpenSCAD would export another part without a message: a setting that neither the file nor a library it
#                 reads sets (the argument of a module is none), and a number or true/false in quotes (dev_w="80").
#   Without a variants file, the defaults are exported as one variant named "default".
#   The tolerance coupon is not a variant: set COUPON=<coupon.scad> (e.g. COUPON=test_coupon.scad).
# A model announces what each STL is, and the check settings for it, with an echo; per variant these tokens win
# over SECTIONS and ALLOW_BRIDGES below. Of a setting given in two CHECK lines the first counts; an unknown word fails:
#   echo("CHECK expect_bodies=2 max_size=250")                print plate (print_plate() in helpers.scad writes it)
#   echo("CHECK view_only expect_bodies=2")                   assembled view: watertight and bodies only
#   echo("CHECK sections=5,20 min_wall=1.2 allow_bridges")    section heights (or sections=none), wall minimum, bridges
#   echo("CHECK expect_voids=1 printer=XL")                    designed sealed slits; the build volume of the named printer
#   echo("CHECK mm_set=medal") / echo("CHECK mm_whole=medal")  one colour piece of a multi-material set / its single body:
#                                                              the pieces are checked as a set against the body (check_mm_set.py)
# Classified exception zones for the section check (T19): <item>_zones.json next to the .scad, if present (check_stl.py --zones).
# Every print STL is also sliced (slicer_dry_run.py: grams, hours, slicer warnings — T15) when prusa-slicer is installed.
# Every STL is cleaned of zero-area specks (stl_clean.py, logged) before the checks, and every print STL gets a
# second overhang pass with --min-area 0.02 (small ledges and thin sheets). An error, or a warning that means a broken
# render (an unknown variable, module or function, a missing library, an undefined operation, a wrong argument name, a
# size or angle that is no number, a piece left out, a 2-manifold or CGAL error), fails the variant: OpenSCAD writes a
# file all the same. A failed render leaves no STL, not even one of an earlier run.
# The one-file Customizer version <item>_customizer.scad is regenerated (flatten_scad.py --verify, which reuses
# its five-line header) and checked (lint_customizer.py) together with the working file. The first time, give
# the header values: CZ_NAME="..." CZ_DESCRIPTION="..." CZ_CATEGORY="..." CZ_CREDIT="..." [CZ_LICENSE=MIT].
# Environment:   OPENSCAD=/path/to/openscad   SECTIONS=auto (default) | 5,20 | "" (none)   ALLOW_BRIDGES=1
#                ONLY=holder,coupon   only these variants (`coupon` and `customizer` are names too), e.g. ONLY=coupon
#                PRINTER=XL   the printer named in the brief (size limits and the slicer)   NO_SLICE=1   skip the slicer
#                NO_RENDERS=1   NO_CUSTOMIZER=1   COUPON=test_coupon.scad   COUPON_D='preset="rusty" nominal=25'
#                VERIFY_DIR=docs/verification/export   where the logs go (default; relative to the .scad's folder)
#
# Output (next to the .scad):
#   stl/   only what is printed: <item>_<variant>_v<version>.stl   <item>_<variant>_<k>_v<version>.stl (xN)
#          <item>_coupon_v<version>.stl   and   stl/view_only/<item>_<variant>_v<version>.stl (assembled views)
#   img/   <item>_<variant>_<view>.png + _sheet.png   <item>_coupon.png   (context, exploded and section views once
#          per set of overrides other than part=, e.g. only for the first of holder / insert / plate)
#   docs/verification/export/   EXPORT_LOG.txt (exporter version, date, parameter set and check result per STL,
#          coupon step table), <variant>.log (OpenSCAD output), <variant>.check.json, coupon.log; the sweep reports
#          and slicer figures go here too (sweep.py --report docs/verification/export/sweep_report_<date>.txt)
# Exit code 1 if any render or check fails or an expected file is missing — fix the model, do not ship.
[ -z "${BASH_VERSION:-}" ] && exec bash "$0" "$@"
set -u
SCAD="${1:?item.scad}"; VERSION="${2:?version, e.g. 1.0}"; VARIANTS="${3:-}"; CONTEXT="${4:-}"
case "$VERSION" in *.txt|*.scad) echo "FAIL: the second argument is the version, e.g. 1.0 — not $VERSION"; exit 1;; esac
HERE="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
[ -f "$SCAD" ] || { echo "FAIL: $SCAD not found"; exit 1; }
# STL export uses openscad-fast when it works (Manifold, several times faster); PNG views always use the native openscad.
if [ -z "${OPENSCAD:-}" ]; then
  OPENSCAD=openscad
  if [ -f "$HERE/openscad-fast" ]; then
    chmod +x "$HERE/openscad-fast" "$HERE/openscad_manifold.mjs" 2>/dev/null   # git may drop the executable bit
    "$HERE/openscad-fast" --version >/dev/null 2>&1 && OPENSCAD="$HERE/openscad-fast"
  fi
fi
NATIVE_OPENSCAD="${NATIVE_OPENSCAD:-openscad}"
SECTIONS="${SECTIONS-auto}"
ONLY="${ONLY:-}"
# Warnings that mean the render did not do what the variant says (keep in step with FATAL in sweep.py)
FATAL_RE="unknown variable|unknown module|unknown function|undefined operation|not specified as parameter|too many unnamed arguments|2-manifold|cgal error|unable to convert|can't open|can't find|couldn't be opened|ignoring [23]d child|problem converting rotate|not-a-number|bad range parameter|range check failed|point index|conversion failed|should be a number|could not be converted|invalid type|children index|bad parameter type|support child modules|does not match|requires|unknown value for|for cross\(\)|infinite or nan|but step is"
DIR="$(cd "$(dirname "$SCAD")" && pwd)"; ITEM="$(basename "${SCAD%.scad}")"
VDIR="${VERIFY_DIR:-docs/verification/export}"; case "$VDIR" in /*) ;; *) VDIR="$DIR/$VDIR";; esac
mkdir -p "$DIR/stl" "$DIR/img" "$VDIR"
LOG="$VDIR/EXPORT_LOG.txt"
# Packages exported before v1.5 kept their logs in stl/: move them, so that stl/ holds only what is printed.
moved=0
if [ -f "$DIR/stl/EXPORT_LOG.txt" ]; then
  if [ -f "$LOG" ]; then cat "$DIR/stl/EXPORT_LOG.txt" "$LOG" > "$LOG.tmp" && mv -f "$LOG.tmp" "$LOG" && rm -f "$DIR/stl/EXPORT_LOG.txt"
  else mv -f "$DIR/stl/EXPORT_LOG.txt" "$LOG"; fi
  moved=1
fi
for f in "$DIR"/stl/*.log "$DIR"/stl/*.check.json; do [ -f "$f" ] && { mv -f "$f" "$VDIR/"; moved=$((moved + 1)); }; done
FAIL=0
EXPECTED=()      # every STL this run must leave behind
SEEN=","         # variant names met in this run (for ONLY)
declare -A CTX_DONE   # context scenes already rendered, keyed by the -D overrides other than part=
declare -A MM_PIECES MM_WHOLE   # multi-material sets: the colour pieces and the single body of each set
ZONES_FILE="${ZONES:-$DIR/${ITEM}_zones.json}"; [ -f "$ZONES_FILE" ] || ZONES_FILE=""
SLICE=""; [ -z "${NO_SLICE:-}" ] && command -v prusa-slicer >/dev/null 2>&1 && SLICE=1
strip() { sed -E 's/^\[OpenSCAD[^]]*\]: //'; }   # tolerate an older wrapper that prefixed every line
broken() { strip < "$1" | grep -iE "^(EXPORT-)?ERROR:|^WARNING:.*($FATAL_RE)" | head -1; }   # the first message of a broken render in a log
wanted() { [ -z "$ONLY" ] && return 0; case ",$ONLY," in *",$1,"*) return 0;; esac; return 1; }
{
  echo "=== export $(date -u +%FT%TZ)  $ITEM v$VERSION${ONLY:+  (only: $ONLY)}"
  echo "exporter: $("$OPENSCAD" --version 2>&1 | strip | head -1)  ($OPENSCAD)"
} >> "$LOG"
[ -z "$SLICE" ] && [ -z "${NO_SLICE:-}" ] && echo "NOTE: prusa-slicer is not installed: no slicer dry run (T15)" | tee -a "$LOG"
[ "$moved" -gt 0 ] && echo "moved $moved log and check file(s) from stl/ to ${VDIR#$DIR/}/ — stl/ holds only printable STLs" | tee -a "$LOG"

split_defs() {   # "a=1 b=\"x y\"" -> one -D argument per line, quotes kept (never eval)
  python3 -c 'import re,sys; [print(t) for t in re.findall(r"(?:\"(?:[^\"\\]|\\.)*\"|[^\s\"])+", sys.argv[1])]' "$1"
}

wrong_settings() {   # file, settings: what OpenSCAD would ignore or read as something else, without a message
  python3 - "$HERE" "$1" "$2" <<'PY'
import os, re, sys
sys.dont_write_bytecode = True
here, scad, defs = sys.argv[1:]
sys.path.insert(0, here)
from lint_customizer import names_set
known, src = names_set([scad]), open(scad, encoding="utf-8", errors="replace").read()
unknown, quoted = [], []
for t in re.findall(r'(?:"(?:[^"\\]|\\.)*"|[^\s"])+', defs):
    name, eq, value = t.partition("=")
    if eq and not name.startswith("$") and name not in known:
        unknown.append(name)
    elif value.startswith('"') and re.search(rf"^\s*{re.escape(name)}\s*=\s*(?:true|false|-?[\d.]+)\s*;", src, re.M):
        quoted.append(t)   # "false" is a text and counts as true
file = os.path.basename(scad)
print("; ".join([f"not defined in {file} or the libraries it includes: {' '.join(unknown)} (OpenSCAD would ignore it and export the defaults)"] * bool(unknown)
                + [f"a number or true/false in {file}, write it without quotes: {' '.join(quoted)}"] * bool(quoted)))
PY
}

second_pass() {   # second overhang pass on a print STL: facets down to 0.02 mm² (small ledges, thin sheets)
  local stl="$1"; shift
  local out rc=0
  out="$(python3 "$HERE/check_stl.py" "$stl" --min-area 0.02 --quiet "$@" 2>&1)" || rc=1
  out="${out//"  $stl"/}"
  echo "  second overhang pass (--min-area 0.02): $out"
  echo "      second overhang pass (--min-area 0.02): $out" >> "$LOG"
  return $rc
}

slice_one() {   # T15 on a print STL: grams, hours and the slicer's warnings (slicer_dry_run.py); stl, printer
  local sl rc=0
  sl="$(python3 "$HERE/slicer_dry_run.py" "$1" ${2:+--printer "$2"} --out "$VDIR" 2>&1)" || rc=$?
  echo "$sl" | sed 's/^/  /'
  echo "$sl" | grep -v '^  (' | sed -E 's/^ *(slicer: )?/      slicer: /' >> "$LOG"
  [ "$rc" -eq 3 ] && return 0   # SKIP: no preset for that printer in the installed bundle — said in the line above
  return $rc
}

export_one() {   # name, defines, copies
  local name="$1" defs="$2" copies="${3:-1}" args=() d bad
  SEEN="$SEEN$name,"
  while IFS= read -r d; do [ -n "$d" ] && args+=(-D "$d"); done < <(split_defs "$defs")
  echo "--- $name  [$defs]"
  local stl="$DIR/stl/${ITEM}_${name}_v${VERSION}.stl" log="$VDIR/${name}.log" k=1
  rm -f "$stl" "$DIR/stl/view_only/$(basename "$stl")"   # what an earlier run left: a failed render must not look like a good one
  while [ "$k" -le "$copies" ] 2>/dev/null || [ -e "$DIR/stl/${ITEM}_${name}_${k}_v${VERSION}.stl" ]; do   # and its copies, also more than today
    grep -qsE "^[[:space:]]*${name}_${k}[[:space:]]*(\||$)" "$VARIANTS" "$DIR"/variants*.txt || rm -f "$DIR/stl/${ITEM}_${name}_${k}_v${VERSION}.stl"   # wing_2 can be a variant
    k=$((k + 1))
  done
  bad="$(wrong_settings "$SCAD" "$defs")" || bad="the settings could not be checked"
  if [ -n "$bad" ]; then
    echo "FAIL $name — $bad"; FAIL=1; echo "FAIL $name  $bad  [$defs]" >> "$LOG"; return
  fi
  case "$copies" in *[!0-9]*)
    echo "FAIL $name — write the number of copies as x3, not as $copies (a text cannot contain the sign |)"
    FAIL=1; echo "FAIL $name  number of copies: $copies  [$defs]" >> "$LOG"; return;; esac
  if ! "$OPENSCAD" -o "$stl" --export-format binstl ${args[@]+"${args[@]}"} "$SCAD" > "$log" 2>&1; then
    local why; why="$(strip < "$log" | grep -E "^(ERROR|WARNING)|Assertion" | head -1 | tr '\n' ' ')"
    rm -f "$stl"; echo "FAIL render $name — ${why:-see ${log#$DIR/}}"; FAIL=1; echo "FAIL render $name  [$defs]  ${why}" >> "$LOG"; return
  fi
  strip < "$log" | grep -E "^(WARNING|ECHO)" | head -20
  local fatal; fatal="$(broken "$log")"
  if [ -n "$fatal" ]; then
    rm -f "$stl"
    echo "FAIL $name — broken render: $fatal"; FAIL=1; echo "FAIL $name  broken render: $fatal  [$defs]" >> "$LOG"; return
  fi
  python3 "$HERE/stl_clean.py" "$stl" --quiet | tee -a "$LOG"
  local chk=(python3 "$HERE/check_stl.py" "$stl" --json "$VDIR/${name}.check.json") ce view="" sec="$SECTIONS" br="${ALLOW_BRIDGES:-}" extra=() tok
  local mmp="" mmw="" pr="${PRINTER:-}" odd=""
  # every CHECK line (print_plate() writes one itself), back to front: of a setting given twice the first one counts
  ce="$(strip < "$log" | sed -nE 's/^ECHO: (\w+ = )?"[ \t]*CHECK\b:?//p' | tr -d '"' | tr -s ' ' '\n' | tac)"
  for tok in $ce; do
    case "$tok" in
      plate)           ;;
      expect_bodies=*) extra+=(--expect-bodies "${tok#*=}");;
      max_size=*)      extra+=(--max-size "${tok#*=}");;
      min_wall=*)      extra+=(--min-wall "${tok#*=}");;
      sections=*)      sec="${tok#*=}"; [ "$sec" = none ] && sec="";;
      allow_bridges)   br=1;;
      view_only)       view=1; extra+=(--view-only);;
      expect_voids=*)  extra+=(--expect-voids "${tok#*=}");;
      printer=*)       pr="${tok#*=}";;
      mm_set=*)        mmp="${tok#*=}"; extra+=(--mm-piece);;
      mm_whole=*)      mmw="${tok#*=}";;
      *)               odd=" $tok$odd";;
    esac
  done
  [ -n "$br" ] && extra+=(--allow-bridges)
  [ -n "$pr" ] && extra+=(--printer "$pr")
  local part; part="$(split_defs "$defs" | sed -n 's/^part=//p' | tr -d '"' | head -1)"   # zones match the variant or its part
  [ -n "$part" ] || part="$(sed -nE 's/^part *= *"([^"]*)".*/\1/p' "$SCAD" | head -1)"   # part= left out: the default of the file, as sweep.py does
  [ -n "$ZONES_FILE" ] && chk+=(--zones "$ZONES_FILE" --variant "$name${part:+,$part}")
  chk+=(${extra[@]+"${extra[@]}"})
  [ -z "$view" ] && [ -n "$sec" ] && chk+=(--sections "$sec")
  local verdict="ok   "
  [ -n "$odd" ] && { FAIL=1; verdict="FAIL "; echo "FAIL $name — not a check setting:$odd (write echo(\"CHECK name=value name=value\"), no blank inside a setting)" | tee -a "$LOG"; }
  if ! "${chk[@]}"; then FAIL=1; verdict="FAIL "; fi
  if [ -z "$view" ] && [ -z "$mmp" ] && ! second_pass "$stl" ${extra[@]+"${extra[@]}"}; then FAIL=1; verdict="FAIL "; fi
  if [ -n "$SLICE" ] && [ -z "$view" ] && [ -z "$mmp" ]; then   # T15: grams, hours and the slicer's warnings
    slice_one "$stl" "$pr" || { FAIL=1; verdict="FAIL "; }
  fi
  if [ -n "$view" ]; then   # assembled view: never in the print set
    mkdir -p "$DIR/stl/view_only"; mv "$stl" "$DIR/stl/view_only/"; stl="$DIR/stl/view_only/$(basename "$stl")"
    EXPECTED+=("$stl"); echo "$verdict $name  view only, not for printing: stl/view_only/$(basename "$stl")  [$defs]" >> "$LOG"
  elif [ "$copies" -gt 1 ] 2>/dev/null; then   # N identical items: one numbered STL per item, so the user just imports them all
    for k in $(seq 1 "$copies"); do cp "$stl" "$DIR/stl/${ITEM}_${name}_${k}_v${VERSION}.stl"; EXPECTED+=("$DIR/stl/${ITEM}_${name}_${k}_v${VERSION}.stl"); done
    rm -f "$stl"; echo "$verdict $name  $copies copies: ${ITEM}_${name}_1..${copies}_v${VERSION}.stl  [$defs]" | tee -a "$LOG"
    stl="$DIR/stl/${ITEM}_${name}_1_v${VERSION}.stl"
  else
    EXPECTED+=("$stl"); echo "$verdict $name  $(basename "$stl")  [$defs]" >> "$LOG"
  fi
  [ -n "$mmp" ] && MM_PIECES[$mmp]="${MM_PIECES[$mmp]:-}$stl"$'\n'   # one path per line; checked as a set once every variant is exported
  [ -n "$mmw" ] && MM_WHOLE[$mmw]="$stl"
  if [ -z "${NO_RENDERS:-}" ]; then
    local rv=(python3 "$HERE/render_views.py" "$SCAD" --out "$DIR/img" --name "${ITEM}_${name}" --openscad "$NATIVE_OPENSCAD")
    for d in ${args[@]+"${args[@]}"}; do [ "$d" != "-D" ] && rv+=(-D "$d"); done
    # The context scene shows the installed item whatever `part` a variant exports: render it once per set of
    # other overrides (holder, insert and plate share it; a variant with other sizes or hardware gets its own).
    local ckey; ckey="k:$(split_defs "$defs" | grep -v '^part=' | sort | tr '\n' ' ')"   # never empty (bash refuses an empty key)
    if [ -n "$CONTEXT" ] && [ -z "$view" ]; then
      if [ -z "${CTX_DONE[$ckey]+x}" ]; then CTX_DONE[$ckey]="$name"; rv+=(--context "$CONTEXT")
      else echo "      context views: as for ${CTX_DONE[$ckey]} (img/${ITEM}_${CTX_DONE[$ckey]}_context.png)" | tee -a "$LOG"; fi
    fi
    "${rv[@]}" || { echo "FAIL renders for $name"; FAIL=1; echo "FAIL renders $name" >> "$LOG"; }
    EXPECTED+=("$DIR/img/${ITEM}_${name}_sheet.png")   # a render step that never ran shows up as MISSING
  fi
}

if [ -n "$VARIANTS" ]; then
  [ -f "$VARIANTS" ] || { echo "FAIL: variants file $VARIANTS not found"; echo "FAIL variants file $VARIANTS not found" >> "$LOG"; exit 1; }
  python3 -c 'import sys; open(sys.argv[1], encoding="utf-8").read()' "$VARIANTS" 2>/dev/null || { echo "FAIL: $VARIANTS is not saved as UTF-8 — letters such as é would come out as empty boxes" | tee -a "$LOG"; exit 1; }
  while IFS='|' read -r name defs copies; do
    name="${name#$'\xef\xbb\xbf'}"   # the mark that Windows can put at the start of a file
    name="$(echo "$name" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"; defs="$(echo "${defs:-}" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
    copies="$(echo "${copies:-}" | sed 's/^[[:space:]]*x\?//;s/[[:space:]]*$//')"; [ -z "$copies" ] && copies=1
    [ -z "$name$defs" ] && continue; case "$name" in \#*) continue;; esac
    case "$name|$defs" in "|"*|*[=\"]*"|") echo "FAIL $VARIANTS — a line without its name or without the sign | (write <name> | <settings>): $name | $defs" | tee -a "$LOG"; FAIL=1; continue;; esac
    wanted "$name" || continue
    export_one "$name" "$defs" "$copies"
  # The assembled view first: a context scene can show its STL (ctx_installed_stl). grep also ends a last line without a line end.
  done < <(grep -a 'part="assembly"' "$VARIANTS"; grep -av 'part="assembly"' "$VARIANTS")
  [ -z "$ONLY" ] && [ "$SEEN" = "," ] && { FAIL=1; echo "FAIL $VARIANTS — no variant in it, nothing was exported" | tee -a "$LOG"; }
elif wanted default; then
  export_one "default" ""
fi

if [ -n "${COUPON:-}" ] && wanted coupon; then
  SEEN="${SEEN}coupon,"
  CP="$COUPON"; [ -f "$CP" ] || CP="$DIR/$COUPON"
  if [ ! -f "$CP" ]; then
    echo "FAIL coupon: $COUPON not found (relative paths are tried from the current folder and from $DIR)"; FAIL=1; echo "FAIL coupon not found: $COUPON" >> "$LOG"
  else
    echo "--- coupon  [${COUPON_D:-defaults}]"
    CARGS=(); while IFS= read -r d; do [ -n "$d" ] && CARGS+=(-D "$d"); done < <(split_defs "${COUPON_D:-}")
    CSTL="$DIR/stl/${ITEM}_coupon_v${VERSION}.stl"; CLOG="$VDIR/coupon.log"
    rm -f "$CSTL"
    "$OPENSCAD" -o "$CSTL" --export-format binstl ${CARGS[@]+"${CARGS[@]}"} "$CP" > "$CLOG" 2>&1; CRC=$?
    CFATAL="$(broken "$CLOG")"; CBAD="$(wrong_settings "$CP" "${COUPON_D:-}")" || CBAD="the settings could not be checked"
    if [ -n "$CBAD" ]; then
      rm -f "$CSTL"; echo "FAIL coupon — COUPON_D: $CBAD"; FAIL=1; echo "FAIL coupon  $CBAD  [${COUPON_D:-}]" >> "$LOG"
    elif [ "$CRC" -eq 0 ] && [ -n "$CFATAL" ]; then
      rm -f "$CSTL"; echo "FAIL coupon — broken render: $CFATAL"; FAIL=1; echo "FAIL coupon broken render: $CFATAL" >> "$LOG"
    elif [ "$CRC" -eq 0 ]; then
      EXPECTED+=("$CSTL")
      python3 "$HERE/stl_clean.py" "$CSTL" --quiet | tee -a "$LOG"
      echo "coupon  $(basename "$CSTL")  [${COUPON_D:-defaults}]" >> "$LOG"
      strip < "$CLOG" | grep "^ECHO" | sed 's/^ECHO: //' | tee -a "$LOG"
      python3 "$HERE/check_stl.py" "$CSTL" --quiet ${PRINTER:+--printer "$PRINTER"} || { FAIL=1; echo "FAIL check coupon" >> "$LOG"; }
      second_pass "$CSTL" || FAIL=1
      [ -n "$SLICE" ] && { slice_one "$CSTL" "${PRINTER:-}" || FAIL=1; }
      if [ -z "${NO_RENDERS:-}" ]; then
        RV=(python3 "$HERE/render_views.py" "$CP" --out "$DIR/img" --name "${ITEM}_coupon" --views top --no-sheet --openscad "$NATIVE_OPENSCAD")
        for d in ${CARGS[@]+"${CARGS[@]}"}; do [ "$d" != "-D" ] && RV+=(-D "$d"); done
        "${RV[@]}" >/dev/null && mv -f "$DIR/img/${ITEM}_coupon_top.png" "$DIR/img/${ITEM}_coupon.png" \
          || { echo "FAIL coupon render"; FAIL=1; }
        EXPECTED+=("$DIR/img/${ITEM}_coupon.png")
      fi
    else
      rm -f "$CSTL"; echo "FAIL coupon — $(strip < "$CLOG" | grep -E "^ERROR|Assertion" | head -1)"; FAIL=1; echo "FAIL coupon render" >> "$LOG"
    fi
  fi
fi

if [ -z "${NO_CUSTOMIZER:-}" ] && wanted customizer; then
  SEEN="${SEEN}customizer,"
  echo "--- customizer"
  CZ="$DIR/${ITEM}_customizer.scad"; FL=(python3 "$HERE/flatten_scad.py" "$SCAD" --out "$CZ" --verify)
  [ -n "${CZ_NAME:-}" ] && FL+=(--name "$CZ_NAME"); [ -n "${CZ_DESCRIPTION:-}" ] && FL+=(--description "$CZ_DESCRIPTION")
  [ -n "${CZ_CATEGORY:-}" ] && FL+=(--category "$CZ_CATEGORY"); [ -n "${CZ_CREDIT:-}" ] && FL+=(--credit "$CZ_CREDIT")
  [ -n "${CZ_LICENSE:-}" ] && FL+=(--license "$CZ_LICENSE")
  if "${FL[@]}" && python3 "$HERE/lint_customizer.py" "$SCAD" && python3 "$HERE/lint_customizer.py" "$CZ"; then
    echo "customizer  $(basename "$CZ")  header, widgets and geometry checked" >> "$LOG"
  else
    FAIL=1; echo "FAIL customizer $(basename "$CZ") — see the messages above (no Customizer file ships without its header)" | tee -a "$LOG"
  fi
fi

for set in "${!MM_PIECES[@]}"; do   # each multi-material set against its single body
  echo "--- colour set $set"
  if [ -z "${MM_WHOLE[$set]:-}" ]; then
    FAIL=1; echo "FAIL colour set $set — not compared: export every colour and the single body (CHECK mm_whole=$set) in one run" | tee -a "$LOG"; continue
  fi
  mapfile -t MMP <<< "${MM_PIECES[$set]%$'\n'}"
  if python3 "$HERE/check_mm_set.py" "${MMP[@]}" --whole "${MM_WHOLE[$set]}" --json "$VDIR/${set}_mm_set.json"; then
    echo "ok    colour set $set: pieces match the single body" >> "$LOG"
  else
    FAIL=1; echo "FAIL colour set $set — see check_mm_set.py above" | tee -a "$LOG"
  fi
done

if [ -n "$ONLY" ]; then   # a name in ONLY that matched nothing is a typo, not a successful export
  for n in ${ONLY//,/ }; do
    case "$SEEN" in *",$n,"*) ;; *) echo "FAIL ONLY=$n: no variant, coupon or customizer of that name"; FAIL=1; echo "FAIL ONLY=$n matched nothing" >> "$LOG";; esac
  done
fi

DUP="$(printf '%s\n' ${EXPECTED[@]+"${EXPECTED[@]}"} | grep '\.stl$' | sort | uniq -d | sed 's|.*/||' | tr '\n' ' ')"
[ -n "$DUP" ] && { FAIL=1; echo "FAIL two variants wrote the same file, only the last part is left — give each its own name: $DUP" | tee -a "$LOG"; }
echo "=== files (STLs and the pictures each variant needs)"
for f in ${EXPECTED[@]+"${EXPECTED[@]}"}; do
  if [ -s "$f" ]; then printf '  %8d bytes  %s\n' "$(stat -c %s "$f")" "${f#$DIR/}"
  else echo "  MISSING  ${f#$DIR/}"; FAIL=1; echo "MISSING ${f#$DIR/}" >> "$LOG"; fi
done
if [ -z "$ONLY" ]; then for f in "$DIR/stl/${ITEM}"_*_v"$VERSION".stl "$DIR/stl/view_only/${ITEM}"_*_v"$VERSION".stl; do   # of a variant that was renamed or removed?
  [ -f "$f" ] || continue; n="$(basename "$f" "_v$VERSION.stl")"; n="${n#"${ITEM}_"}"
  for o in "$DIR/${ITEM}"_*.scad; do case "$(basename "$f")" in "$(basename "$o" .scad)"_*) continue 2;; esac; done   # of bed_sheet.scad, not of bed.scad
  printf '%s\n' ${EXPECTED[@]+"${EXPECTED[@]}"} | grep -qxF -- "$f" && continue
  grep -qsE "^[[:space:]]*(${n}[[:space:]]*(\||$)|${n%_*}[[:space:]]*\|.*\|[[:space:]]*x?[0-9])" "$DIR"/variants*.txt && continue   # of another list
  echo "  NOTE  not from this run, delete it if nothing exports it any more: ${f#$DIR/}" | tee -a "$LOG"
done; fi
echo "    logs, OpenSCAD output and check files: ${VDIR#$DIR/}/"
echo "=== done, exit $FAIL  (exporter: $OPENSCAD)" | tee -a "$LOG"
# no path of this computer in the package. Only in the files of this run: a sweep or another export may still be writing the others
OWN=("$LOG"); IFS=, read -ra NAMES <<< "${SEEN#,}"
for n in ${NAMES[@]+"${NAMES[@]}"}; do OWN+=("$VDIR/$n.log" "$VDIR/$n.check.json" "$VDIR/${ITEM}_${n}_v${VERSION}_slice.json"); done
for n in "${!MM_PIECES[@]}"; do OWN+=("$VDIR/${n}_mm_set.json"); done
sed -i "s|$DIR/||g; s|$HERE/|tools/|g" "${OWN[@]}" 2>/dev/null
exit $FAIL
