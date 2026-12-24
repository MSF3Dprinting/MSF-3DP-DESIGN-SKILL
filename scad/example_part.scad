/* ===== DESIGN SUMMARY =====
 * Part / purpose:    Example wall pocket — an open box fixed to a wall or board by a back plate with two side
 *                    tabs, holding one handheld device, plus a removable perforated floor insert that keeps the
 *                    device out of spilled fluid and lifts out for cleaning. A worked example of the file
 *                    conventions of the msf-3dp-design skill; not an MSF product.
 * Version:           1.6 2026-12-24   Designer: Claude, msf-3dp-design skill v1.6.0
 * Critical part:     no
 * Material:          any on the shelf (PETG or PLA); clinical use -> light colour
 * Environment:       indoor, wiped with Surfanios / bleach / IPA
 * Loads:             device weight (<= 1 kg) on the insert and floor, carried by the side walls into the back plate
 *                    and two fasteners in shear. Every load path runs along the layers: the back plate and its
 *                    tabs are vertical plates joined to the side walls over their full height, and each fastener
 *                    clamps a tab through its thickness (in the layer plane) — nothing pulls layers apart.
 *                    Hand estimate: 10 N on two fasteners; bearing on a tab 5 N / (4.7 mm x 4 mm) = 0.3 MPa.
 * Print orientation: holder standing on its floor (Z = 0 = underside of the floor); insert flat; supports: none;
 *                    brim ears optional (ear_d)
 * Construction:      the holder's whole footprint (pocket, back plate, tabs, inside fillets) is ONE outline lofted
 *                    into one polyhedron, so the bottom chamfer, the rounded vertical edges and the top chamfer run
 *                    unbroken round every junction; the pocket rim is rounded by one swept cutter; no 3D hull()
 *                    or minkowski() (references/openscad-environment.md §6.2)
 * Mating hardware:   menu `mount`: kit M6 or M3 bolts DIN 912 + washers DIN 125A + self-locking nuts DIN 985
 *                    through a board, or two local wall screws with plugs; the HARDWARE echo names the parts
 * Fits used:         loose drop-in for the device and for the insert (0.8 mm per side, common.scad clr_dropin)
 * Interfaces:        device W x D x H = dev_w, dev_d, dev_h (EXAMPLE VALUES — measure the real device)
 * Unverified values: dev_w, dev_d, dev_h (example only)
 * Flags:             none
 * Deviations:        none
 * Verified:          checks and sweep with scripts/ (OpenSCAD 2026.08.01 and 2025.07, Manifold export)
 * Not verified:      physical print
 * Approval:          n/a (example)
 * ========================== */
include <common.scad>
include <helpers.scad>

/* [Part selection] */
// Part to show or export: each part in its print position; all parts on one print plate; or the assembled view
part = "holder"; // [holder:Wall pocket, insert:Floor insert, all:All parts - one print plate, assembly:Assembled view - not for printing]

/* [Device it holds] */
// Device width (X), mm — measure the real device
dev_w = 60; // [30:1:150]
// Device depth (Y), mm
dev_d = 25; // [10:1:80]
// Device height, mm
dev_h = 120; // [40:1:180]
// Pocket height as a fraction of the device height
pocket_frac = 0.5; // [0.3:0.05:0.8]

/* [Fit] */
// Clearance per side around the device, mm (loose drop-in)
dev_clr = 0.8; // [0.4:0.1:1.5]
// Wall thickness, mm (multiples of 0.45 mm print solid)
wall_t = 2.7; // [1.8:0.45:4.5]
// Floor thickness, mm
floor_t = 3; // [2:0.5:6]

/* [Floor insert] */
// Insert plate thickness, mm
insert_t = 2.4; // [2:0.2:4]
// Clearance per side between the insert and the pocket, mm (loose, lifts out for cleaning)
insert_clr = 0.8; // [0.4:0.1:1.5]
// Size of the hexagonal openings, mm across flats
hex_cell = 8; // [5:1:12]

/* [Mounting] */
// How the pocket is fixed
mount = "m6"; // [m6:Kit M6 bolts through a board or panel, m3:Kit M3 bolts through a board or panel, screw:Two wall screws with plugs - local hardware]
// Wall screw diameter, mm (wall screws only)
screw_d = 4.5; // [3:0.5:6]
// Width of each side tab, mm (grows by itself when the washer or screw head needs more)
tab_w = 16; // [12:1:30]
// Thickness of the back plate and its tabs, mm
tab_t = 4; // [3:0.5:8]
// Height of the fixing holes above the underside, mm (kept inside the tab)
hole_z = 20; // [8:1:100]

/* [Printability] */
// Vertical edge radius at the front corners, mm (reduced by itself when the side walls are short)
corner_r = 4; // [2:0.5:8]
// Drainage hole in the floor, mm (0 = none)
drain = 6; // [0:1:12]
// Brim ear diameter at the corners, mm (0 = none)
ear_d = 0; // [0:1:15]
// Gap between parts on the print plate, mm
plate_gap = 5; // [3:1:20]

/* [Preview] */
// Show the board and the device in preview (never exported)
show_ghosts = true;
// Thickness of the board or panel behind the pocket, mm (only for the kit bolt length in the HARDWARE line and for the preview)
board_t = 18; // [3:1:40]

// ===== Derived values =====
in_w = dev_w + 2 * dev_clr;
in_d = dev_d + 2 * dev_clr;
out_w = in_w + 2 * wall_t;
out_d = in_d + 2 * wall_t;
h = floor_t + dev_h * pocket_frac;
back_y = out_d / 2;                                   // back face (+Y) against the board; the open top faces up
kit = mount != "screw";
m = mount == "m6" ? 6 : mount == "m3" ? 3 : 0;
hole_d = kit ? kit_clear_d(m) + hole_clr : screw_d + hole_clr;
seat_d = kit ? kit_washer_d(m) : 2 * screw_d;         // washer or screw head on the tab's front face
tab_we = max(tab_w, seat_d + 2 * fillet_min + 1);     // tab width actually used (adapts to the hardware)
total_w = out_w + 2 * tab_we;
hole_x = out_w / 2 + tab_we / 2;
hz = min(max(hole_z, seat_d / 2 + 1), h - seat_d / 2 - 1);   // hole height actually used (kept inside the tab)
ct = top_chamfer(min(tab_t, wall_t));                 // one top chamfer for the whole outline (thinnest wall rules)
r_min = max(chamfer_bottom, ct) + 0.5;                // corners stay 0.5 mm rounder than the chamfers (helpers.scad)
cr = min(corner_r, out_w / 2 - 0.05, out_d - tab_t - fillet_min - 0.1);   // front corners: room on the side walls
tab_r = max(r_min, min(corner_r, tab_t / 2 - 0.05, (tab_we - hole_d) / 2 - bolt_wall));   // keeps bolt_wall round the hole
cav_r = max(cr - wall_t, fillet_min);
mouth_r = min(1, wall_t - ct - 1);                    // rounded pocket rim; at least 1 mm of the wall top stays flat
ins_w = in_w - 2 * insert_clr;
ins_d = in_d - 2 * insert_clr;
ins_r = max(cav_r - insert_clr, 0.5);
bolt_l = kit ? kit_bolt_for(m, tab_t + board_t) : 0;
screw_l = ceil((tab_t + 30) / 5) * 5;                 // wall screw: through the tab plus about 30 mm into the plug

// Stand-in sizes for the context scene (functions reach through `use`, with every -D override applied)
function ex_device() = [dev_w, dev_d, dev_h];
function ex_device_z() = floor_t + insert_t;
function ex_back_y() = back_y;
function ex_insert_t() = insert_t;
function ex_size() = [total_w, out_d, h];

// ===== Input validation =====
assert(wall_t >= min_wall - 0.001, str("Wall t is too thin: make it at least ", min_wall, " mm"));
assert(floor_t >= min_base - 0.001, str("Floor t is too thin: make it at least ", min_base, " mm"));
assert(insert_t >= min_base - 0.001, str("Insert t is too thin: make it at least ", min_base, " mm"));
assert(h >= seat_d + 2, "The pocket is too low for its bolts or screws: make Dev h or Pocket frac larger");
assert(drain == 0 || drain + 2 * bolt_wall <= min(in_w, in_d) + 0.001, "The drainage hole is too large for the floor: make Drain smaller, or Dev w and Dev d larger");
assert(total_w + ear_d <= max_part[0] && out_d + ear_d <= max_part[1] && h <= max_part[2], str("The part is larger than ", max_part[0], " x ", max_part[1], " x ", max_part[2], " mm: make Dev w, Dev d, Dev h or Ear d smaller"));
if (hz != hole_z) echo(str("NOTE: hole_z ", hole_z, " moved to ", hz, " mm to keep the hardware on the tab"));
if (cr < corner_r) echo(str("NOTE: corner_r ", corner_r, " reduced to ", cr, " mm — the side walls are too short for it"));
if (tab_we != tab_w) echo(str("NOTE: tab_w ", tab_w, " widened to ", tab_we, " mm for the washer or screw head"));
if (kit && bolt_l > 0)
    echo(str("HARDWARE: kit - 2 x bolt M", m, " x ", bolt_l, " DIN 912, 4 x washer DIN 125A M", m,
             ", 2 x self-locking nut DIN 985 M", m));
if (kit && bolt_l == 0)
    echo(str("HARDWARE: no kit bolt is long enough - 2 x local bolt M", m, " x ", ceil(kit_bolt_need(m, tab_t + board_t) / 5) * 5,
             " stainless (DIN 912 or ISO 4017), 4 x washer DIN 125A M", m, ", 2 x self-locking nut DIN 985 M", m, " from the kit"));
if (!kit)
    echo(str("HARDWARE: local - 2 x wall screw ", screw_d, " x ", screw_l, " mm and 2 wall plugs to suit the wall"));

// ===== Part modules =====
// The holder's footprint as ONE outline (corners [[x, y], r], counter-clockwise): the pocket's rounded front
// corners, the inside fillets where the side walls meet the tabs (concave corners, IPC: no sharp inside corner),
// the rounded tab ends. Lofted once, it has one bottom chamfer, rounded vertical edges and one top chamfer that
// run round every junction — no pieces chamfered one by one, no faces shared between solids (R7, R14).
function holder_outline() = [
    [[-out_w / 2, -out_d / 2], cr], [[out_w / 2, -out_d / 2], cr],
    [[out_w / 2, back_y - tab_t], fillet_min], [[total_w / 2, back_y - tab_t], tab_r],
    [[total_w / 2, back_y], tab_r], [[-total_w / 2, back_y], tab_r],
    [[-total_w / 2, back_y - tab_t], tab_r], [[-out_w / 2, back_y - tab_t], fillet_min]];
function cavity_outline() = rect_outline([in_w, in_d], cav_r);
// Brim ears on the middle of the four outer corner arcs, so each ear overlaps the part whatever its size.
function ear_points() = let(q = 1 / sqrt(2)) [
    [-(out_w / 2 - cr) - cr * q, -out_d / 2 + cr - cr * q], [out_w / 2 - cr + cr * q, -out_d / 2 + cr - cr * q],
    [-(total_w / 2 - tab_r) - tab_r * q, back_y - tab_r + tab_r * q], [total_w / 2 - tab_r + tab_r * q, back_y - tab_r + tab_r * q]];

module holder() {
    difference() {
        chamfered_outline(holder_outline(), h, chamfer_bottom, ct);
        // pocket: vertical inside edges filleted for cleaning; its rim rounded by one swept cutter
        translate([0, 0, floor_t]) chamfered_outline(cavity_outline(), h + 1 - floor_t, 0, 0);
        if (mouth_r >= 0.3) edge_round(cavity_outline(), h, mouth_r);
        // drainage hole in the floor
        drain_hole(drain, floor_t);
        // fixing holes through the tabs, along Y, teardrop-compensated (horizontal holes)
        for (sx = [-1, 1]) translate([sx * hole_x, back_y - tab_t / 2, hz]) teardrop_hole(hole_d, tab_t);
    }
    if (ear_d > 0) brim_ears(ear_points(), ear_d);
}

module floor_insert() {
    m_edge = 3;                                         // solid rim around the openings
    difference() {
        chamfered_outline(rect_outline([ins_w, ins_d], ins_r), insert_t, chamfer_bottom, top_chamfer(insert_t));
        translate([0, 0, -EPS]) linear_extrude(insert_t + 2 * EPS)
            hex_grid(hex_cell, struct_wall, [ins_w - 2 * m_edge, ins_d - 2 * m_edge]);
    }
}

// Every part in its installed position (the insert 0.1 mm above the floor, so the two stay separate bodies)
module assembled() {
    holder();
    translate([0, 0, floor_t + 0.1]) floor_insert();
}

// ===== Build (print position: Z = 0 is the bed) =====
if (part == "holder") holder();
else if (part == "insert") floor_insert();
else if (part == "all")   // the holder's footprint includes its brim ears
    print_plate([[total_w + ear_d, out_d + ear_d], [ins_w, ins_d]], plate_gap) { holder(); floor_insert(); }
else if (part == "assembly") {
    echo("CHECK view_only expect_bodies=2");
    if ($preview) { color("white") holder(); color("lightgrey") translate([0, 0, floor_t + 0.1]) floor_insert(); }
    else assembled();
}
else assert(false, str("unknown part: ", part));

if ($preview && show_ghosts && (part == "holder" || part == "assembly")) {
    translate([0, back_y, 0]) ghost_wall(w = total_w + 100, h = h + 60, t = kit ? board_t : 20);
    translate([0, 0, floor_t + insert_t + 0.5]) ghost_device([dev_w, dev_d, dev_h]);
}
