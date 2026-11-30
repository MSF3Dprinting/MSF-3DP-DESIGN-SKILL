# Design brief — <item name>

**Request:** <request number> · <requesting role / department> · <date> · Brief version <x.y>
**Written against:** msf-3dp-design skill v<version> · **Personal data:** none (photos and files anonymised as per §1.5)

## 1. Item
- Purpose (one line):
- Area of use and users:
- Criticality (§4): in scope · restricted (§4.1b / §4.1c, conditions listed) · draft for review (§4.2) · continued after a §4.1 warning (advisor decision required)
- Existing designs and OEM parts found (§3.1); an earlier design or "the same system" named → its package read (scad, brief, datasheet):
- How it is done today, and what goes wrong (the requester's words):
- Printer: model · toolheads (1 · 2 · 5) · bed size — decides the part count (one piece above 200 mm?) and the colour method:

## 2. Concept (confirmed with the concept card, §3.3)
- Principle in one sentence (what holds it when nobody pushes, how it is fixed):
- Three numbers: holding force or strength against the load · what the mating part experiences (squeeze, deflection, heat) · how and where it fails:
- What the current answers exclude:
- Rejected concepts and the requester's reason (never repeat them):
- Design drivers — each complaint after a rejection, in the requester's words, and what it asks of the design (§1):
| Requester said | Driver for the design |
|---|---|
| | |
- Reference supplied (photo, sketch, link, product) and the requester's own idea:

## 3. Design assumptions
- Function:
- Loads and their direction (heaviest load, how it is loaded); the layer direction on each load (§5.5):
- Load cases for T24 (§5.5): weight · sideways push (50 N, or the knock the requester describes) at its height · the misuse the shape invites · tipping (free-standing items) · steady pull on a gravity lock · spring energy:
- Cleaned between patients? yes → no flexing lock: shape and gravity plus a rigid key, with a release the user can reach (§8.3):
- Where it is fixed: wall type (masonry · board · lead-lined → RPO, holes counted per option) · rail or pole (UMS V1 front part by default for hanging items, §9.1):
- Mating part rigid or soft; its weight (§5.8); what may touch the item, may anything enter a lumen:
- Fit type per interface (per side, printed–printed / printed–machined):
- Mating part can move, loosen or vary — tolerance envelope:
- Hardware: kit parts (M3 / M6 bolts, washers, nuts) or the exact local parts with alternatives and sources (§5.4):
- Materials acceptable, in order (from what is on the shelf):
- Environment: temperature · chemicals · cleaning agent · outdoor · skin contact
- Print orientation (face on the plate, per component) and why — loads along the layers:
- Components: <list>; part menu with all (print plate) and assembly (assembled view):
- Layout assumptions (what could not be seen in a photo):

## 4. Shape and size
- Overall size (X × Y × Z mm):
- Feature list (sketch as bullets):
- Colour bands (training items only); colour method from the printer: colour change by height (one toolhead) or one piece per colour (multi-toolhead), §9.3:
- Supplied artwork (§9.5): sources · "tidy (true arcs, mirrored) or exactly as drawn" · smallest stroke and counter at each candidate size:

## 4a. Mold block (molds and mold tooling only, §5.9)
- How it is poured: top funnel · bottom fill · cartridge with mixer · cup
- Material and its datasheet: viscosity · working time · cure inhibition (test patch on the printed material)
- Items per pour (default as in the reference) · release direction · seal (ridge on one half, groove on the other) · how the core is held at both ends
- Source of an organic shape (supplied STL, its licence) and how it was rebuilt as parameters:

## 5. Parameters the user can change (sliders for numbers, menus for fixed choices)
| Parameter | Default | Slider range or menu values | What it changes |
|---|---|---|---|
| | | | |

## 6. Changed from the request
| Request said | Reading taken / change made | Constraint that forced it |
|---|---|---|
| | | |

## 7. Defaults relied on (tagged (default) — please confirm; unanswered questions included)
-

## 8. Flags and approval
- Advisor-consultation flags (§4.3):
- Approval path (Biomed / IPC / lab / anaesthesia lead / line manager):

## 9. Failure consequence and test before use
- If it fails, concretely: <what drops, how far, what disconnects, who is exposed>
- Proposed test before use (§10.4): function · fit · cleaning · edges · load / drop / test to failure (yes / no, why)
- Hold limit to state in the README, in numbers:

## 10. Open questions
-
