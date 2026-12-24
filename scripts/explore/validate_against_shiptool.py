#!/usr/bin/env python3
"""Validate the GameParams ship extract against shiptool.st parameter tables.

Two modes.

Build the reference JSON from saved shiptool pages (markdown scrapes of
https://shiptool.st/params?g=TP&ty=<A|B|C|D|S>&n=All&tn=5&p=<SET>, saved as
<ty>_<SET>.md, SET in GEN SRV MB AP HE SAP TORP CON SEC AS):

    python scripts/explore/validate_against_shiptool.py --build-ref PAGES_DIR SHIPTOOL_REF.json

Validate an extract (cruisers_gp.json or ships_gp.json) against it:

    python scripts/explore/validate_against_shiptool.py EXTRACT.json WG_SHIPS.json SHIPTOOL_REF.json \
        [--max-list N] [--type Cruiser] [--json-out mismatches.json]

The join is display name + tier, accent- and punctuation-insensitive. Names
that do not join are reported on both sides. A field missing on either side
is counted "not comparable", never as a match.
"""
import argparse
import collections
import json
import os
import re
import sys
import unicodedata

TYPE_KEYS = {"A": "AirCarrier", "B": "Battleship", "C": "Cruiser", "D": "Destroyer", "S": "Submarine",
             "E": None}  # E_<SET>.md: the Test group, all types on one page; type read from the Class icon
CLASS_ALT = {"Aircraft carrier": "AirCarrier", "Battleship": "Battleship", "Cruiser": "Cruiser",
             "Destroyer": "Destroyer", "Submarine": "Submarine"}
SETS = ["GEN", "SRV", "MB", "AP", "HE", "SAP", "TORP", "CON", "SEC", "AS"]
IMG = re.compile(r"!\[[^\]]*\]\([^)]*\)")
# Consumable sub-columns that repeat under several parent columns.
SUBCOLS = {"Time", "Range", "Dispersion", "Radius", "Repair %", "Speed", "Reload"}
VARIANT = re.compile(r"\((alternative|manual|tactical)\)$")  # extra rows for alternate ammo / fire modes


# ---------------------------------------------------------------- build-ref

def parse_page(path):
    """Return (version, [row dict]) for one saved shiptool markdown page."""
    version, header, rows = None, None, []
    for line in open(path, encoding="utf-8"):
        m = re.search(r"Loaded version ([0-9.]+)", line)
        if m:
            version = m.group(1)
        if not line.startswith("|"):
            continue
        cells = [IMG.sub("", c).replace("\u200b", "").replace("\u2009", " ").strip() for c in line.strip().strip("|").split("|")]
        if len(cells) > 1 and cells[1] == "Ship":
            header, parent = [], None
            for c in cells:
                if c in SUBCOLS and parent:
                    header.append(f"{parent}.{c}")
                else:
                    header.append(c)
                    parent = c
            # Main-battery "Range"/"Reload" are top-level, not sub-columns.
            if "Description" in header or "Type" in header:
                header = cells
            continue
        if header and cells[0].isdigit() and len(cells) == len(header):
            row = dict(zip(header[1:], cells[1:]))
            m = re.search(r"!\[([^\]]+)\]", line.split("|")[3])
            row["Class"] = CLASS_ALT.get(m.group(1)) if m else None
            rows.append(row)
    return version, rows


def build_ref(pages_dir, out_path):
    ships, versions, counts = {}, set(), {}
    for ty, tname in TYPE_KEYS.items():
        for st in SETS:
            path = os.path.join(pages_dir, f"{ty}_{st}.md")
            if not os.path.exists(path):
                continue
            version, rows = parse_page(path)
            if version:
                versions.add(version)
            counts[f"{ty}_{st}"] = len(rows)
            for row in rows:
                name = row.pop("Ship")
                alt = VARIANT.search(name)
                if alt:
                    name = name[: alt.start()].strip()
                tier = int(row.pop("Tier"))
                cls = row.pop("Class", None)
                rec = ships.setdefault(f"{name}|{tier}", {
                    "name": name, "tier": tier, "type": tname or cls, "nation": row.get("Nation"),
                    "group": "test" if ty == "E" else "released"})
                row.pop("Nation", None)
                if alt:
                    row["_alt"] = alt.group(1)
                rec.setdefault(st, []).append(row)
    ref = {"meta": {"source": "shiptool.st/params, upgraded modules, groups T+P (+E test), tiers 5-11",
                    "shiptool_version": sorted(versions), "rows_per_page": counts},
           "ships": ships}
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(ref, fh, ensure_ascii=False, indent=1)
    print(f"{len(ships)} ships, versions {sorted(versions)}, rows per page: {counts}")
    print(f"wrote {out_path}")


# ------------------------------------------------------------------ parsing

_TRANS = str.maketrans({"ł": "l", "Ł": "L", "ø": "o", "Ø": "O", "ß": "ss", "æ": "ae", "đ": "d"})


def norm_name(name):
    """Accent- and punctuation-insensitive key. Bracketed clan-rental names stay distinct."""
    clan = name.strip().startswith("[")
    s = unicodedata.normalize("NFKD", name.translate(_TRANS))
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower()
    s = re.sub(r"[^a-z0-9]", "", s)
    return ("clan:" if clan else "") + s


def num(text):
    """First number in a shiptool cell, or None for N/A / blank / a range."""
    if text is None:
        return None
    t = text.replace(",", "").replace("\u2212", "-").replace("\u2009", " ").strip()
    if not t or t.startswith("N/A"):
        return None
    if re.search(r"\d\s*[\u2013]\s*\d", t):  # en-dash range such as 6.4–6.7 s
        return None
    m = re.search(r"[-+]?\d+(?:\.\d+)?", t)
    return float(m.group(0)) if m else None


def present(text):
    return text is not None and not text.strip().startswith("N/A")


def layout(desc):
    """'1×3, 2×2 305 mm' or '4+2 533 mm' -> (mounts, barrels, caliber); mounts None for a+b."""
    if not desc:
        return None, None, None
    m = re.search(r"(\d+)\s*mm", desc)
    cal = int(m.group(1)) if m else None
    groups = re.findall(r"(\d+)\s*[×x]\s*(\d+)", desc)
    if groups:
        return sum(int(a) for a, _ in groups), sum(int(a) * int(b) for a, b in groups), cal
    m = re.match(r"\s*(\d+)\+(\d+)", desc)
    if m:
        return None, int(m.group(1)) + int(m.group(2)), cal
    return None, None, cal


def first(rec, st, any_variant=False):
    """Default (non-variant) row of a parameter set; with any_variant, fall back to a variant row."""
    rows = rec.get(st, [])
    for row in rows:
        if not row.get("_alt"):
            return row
    return rows[0] if rows and any_variant else None


# -------------------------------------------------------------- comparisons

class Tally:
    def __init__(self):
        self.stats = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0, 0, []]))

    def add(self, stype, field, ship, ours, theirs, tol=0.0, rel=None):
        """tol: absolute tolerance; rel: relative tolerance (either passing counts as a match)."""
        s = self.stats[stype][field]
        if ours is None or theirs is None:
            s[2] += 1
            return
        s[0] += 1
        if isinstance(ours, (int, float)) and isinstance(theirs, (int, float)) and not isinstance(ours, bool):
            diff = abs(ours - theirs)
            ok = diff <= tol + 1e-9 or (rel is not None and theirs and diff / abs(theirs) <= rel)
        else:
            ok = ours == theirs
        if ok:
            s[1] += 1
        else:
            s[3].append((ship, ours, theirs))


def compare_ship(t, o, rec, label, schema):
    """schema: every top-level field and consumable kind the extract file emits anywhere.
    A section the extract never emits is "not comparable", not a missing-on-our-side mismatch."""
    ty = o.get("type") or rec["type"]
    add = lambda f, a, b, tol=0.0, rel=None: t.add(ty, f, label, a, b, tol, rel)
    has = lambda key: (key in o) if key in schema else None
    g = first(rec, "GEN") or {}
    add("conceal_km", o.get("conceal_km"), num(g.get("Detect. by sea")), 0.011)
    add("conceal_air_km", o.get("conceal_air_km"), num(g.get("Detect. by air")), 0.011)
    add("speed", o.get("speed"), num(g.get("Max speed")), 0.051)
    add("rudder_s", o.get("rudder_s"), num(g.get("Rudder shift")), 0.051)
    add("turn_radius", o.get("turn_radius"), num(g.get("Turning radius")), 0.5)
    s = first(rec, "SRV") or {}
    add("hp", o.get("hp"), num(s.get("Health")), 0.5)

    mb = first(rec, "MB")
    has_guns = "caliber" in o
    add("has_main_battery", has_guns, mb is not None)
    if has_guns and mb:
        mounts, barrels, cal = layout(mb.get("Description"))
        add("caliber", o.get("caliber"), cal, 0.5)
        add("barrels", o.get("barrels"), barrels, 0.01)
        add("turrets", o.get("turrets"), mounts, 0.01)
        add("reload", o.get("reload"), num(mb.get("Reload")), 0.051)
        add("traverse_180", o.get("traverse_180"), num(mb.get("180° turn")), 0.051)
        add("range_km", o.get("range_km"), num(mb.get("Range")), 0.051)
        add("sigma", o.get("sigma"), num(mb.get("Sigma")), 0.0051)
        d = o.get("dispersion") or {}
        if "slope" in d and "base" in d:
            add("h_dispersion_12km", round(d["slope"] * 12 + d["base"]), num(mb.get("Horiz. dispersion")), 1.0)
        short = (o.get("range_km") or 99) < 12
        for kind, st in (("AP", "AP"), ("HE", "HE"), ("SAP", "SAP")):
            sh, row = (o.get("shells") or {}).get(kind), first(rec, st)
            add(f"has_{kind}", sh is not None, row is not None)
            if not sh or not row:
                continue
            p = f"{kind}."
            add(p + "damage", sh.get("damage"), num(row.get("Damage")), 0.5)
            add(p + "speed", sh.get("speed"), num(row.get("Initial speed")), 0.5)
            add(p + "drag", sh.get("drag"), num(row.get("Drag coeff.")), 0.00051)
            add(p + "mass", sh.get("mass"), num(row.get("Weight")), 0.51)
            ft = "flight_12km" + (" [ship range < 12 km]" if short else "")
            add(p + ft, sh.get("flight_12km"), num(row.get("Flight time")), 0.051)
            if kind == "AP":
                add(p + "krupp", sh.get("krupp"), num(row.get("Krupp")), 0.5)
                add(p + "fuse_threshold", sh.get("fuse_threshold"), num(row.get("Threshold")), 0.5)
            if kind == "HE":
                fc = sh.get("fire_chance")
                add(p + "fire_chance_pct", None if fc is None else fc * 100, num(row.get("Fire chance")), 0.51)
                add(p + "he_pen", sh.get("he_pen"), num(row.get("Penetration")), 0.5)
            if kind == "SAP":
                add(p + "sap_pen", sh.get("sap_pen"), num(row.get("Penetration")), 0.5)
            ric = sh.get("ricochet")
            if ric and row.get("Ricochet"):
                theirs = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", row["Ricochet"])]
                # shiptool prints whole degrees (67.5 shows as 68)
                mine = sorted(float(x) for x in ric)
                ok = len(mine) == len(theirs) and all(abs(a - b) <= 0.5 for a, b in zip(mine, sorted(theirs)))
                add(p + "ricochet", mine if not ok else sorted(theirs), sorted(theirs))

    tp, trow = o.get("torpedo"), first(rec, "TORP")
    add("has_torpedo", has("torpedo"), trow is not None)
    if tp and trow:
        mounts, tubes, _ = layout(trow.get("Description"))
        add("torp.tubes", tp.get("tubes"), tubes, 0.01)
        add("torp.launchers", tp.get("launchers"), mounts, 0.01)
        add("torp.reload", tp.get("reload"), num(trow.get("Reload")), 0.051)
        add("torp.damage", tp.get("damage"), num(trow.get("Damage")), 1.0)
        add("torp.range_km", tp.get("range_km"), num(trow.get("Range")), 0.051)
        add("torp.speed", tp.get("speed"), num(trow.get("Speed")), 0.5)
        add("torp.detect_km", tp.get("detect_km"), num(trow.get("Detectability")), 0.051)
        if trow.get("Type"):
            add("torp.deep_water", bool(tp.get("deep_water")), "Deepwater" in trow["Type"])

    c = first(rec, "CON")
    if c is not None and "consumables" in o:
        by_kind = {}
        for x in o["consumables"]:
            by_kind.setdefault(x["kind"], x)
        spec = [  # kind, column, duration column, range column
            ("heal", "Repair party", "Repair party.Time", None),
            ("smoke", "Smoke", "Smoke.Time", None),
            ("hydro", "Hydro", "Hydro.Time", "Hydro.Range"),
            ("radar", "Radar", "Radar.Time", "Radar.Range"),
            ("speed_boost", "Engine boost", "Engine boost.Time", None),
            ("reload_boost", "MBRB", "MBRB.Time", None),
            ("torp_reload", "TRB", None, None),
            ("fighter", "Fighters", None, None),
            ("spotter", "Spotter", None, None),
            ("sub_surveillance", "Sub. surveillance", None, "Sub. surveillance.Range"),
            ("hydrophone", "Hydrophone", None, "Hydrophone.Range"),
        ]
        for kind, col, tcol, rcol in spec:
            if col not in c:
                continue
            mine = by_kind.get(kind)
            add(f"con.has_{kind}", (mine is not None) if f"con:{kind}" in schema else None, present(c[col]))
            if not mine or not present(c[col]):
                continue
            add(f"con.{kind}.charges", mine.get("charges"), num(c[col]), 0.01)
            if tcol:
                add(f"con.{kind}.duration", mine.get("duration"), num(c.get(tcol)), 0.51)
            if rcol:
                add(f"con.{kind}.range_km", mine.get("range_km"), num(c.get(rcol)), 0.051)
            if kind == "smoke":
                add("con.smoke.lifetime", mine.get("lifeTime"), num(c.get("Smoke.Dispersion")), 0.51)
                r = mine.get("radius")
                add("con.smoke.radius_m", None if r is None else r * 30, num(c.get("Smoke.Radius")), 1.0)
            if kind == "speed_boost":
                b = mine.get("boostCoeff")
                add("con.speed_boost.pct", None if b is None else b * 100, num(c.get("Engine boost.Speed")), 0.51)

    # Ships with manually aimed secondaries are listed only as "<name>(manual)".
    # Secondary DPM is not compared: shiptool shows one-broadside DPM, the extract sums all mounts.
    sec, srow = o.get("secondaries"), first(rec, "SEC", any_variant=True)
    add("has_secondaries", has("secondaries"), srow is not None)
    if sec and srow:
        manual = " [shiptool lists manual fire mode only]" if srow.get("_alt") else ""
        add("sec.range_km" + manual, sec.get("range_km"), num(srow.get("Range")), 0.051)
        add("sec.sigma", sec.get("sigma"), num(srow.get("Sigma")), 0.0051)

    a, arow = o.get("airstrike"), first(rec, "AS")
    add("has_airstrike", has("airstrike"), arow is not None)
    if a and arow:
        add("airstrike.range_km", a.get("range_km"), num(arow.get("Max range")), 0.051)
        add("airstrike.charges", a.get("charges"), num(arow.get("Attacks")), 0.01)
        add("airstrike.reload", a.get("reload"), num(arow.get("Reload")), 0.051)
        add("airstrike.bomb_damage", a.get("bomb_damage"), num(arow.get("Damage")), 0.5)


def validate(args):
    extract = json.load(open(args.extract, encoding="utf-8"))
    wg = json.load(open(args.wg_ships, encoding="utf-8"))
    ref = json.load(open(args.ref, encoding="utf-8"))
    theirs = {}
    for rec in ref["ships"].values():
        theirs.setdefault((norm_name(rec["name"]), rec["tier"]), []).append(rec)

    # Several extract ships can share one display name + tier (co-op or event clones).
    # Compare only the playable one where that is decidable; list every such group.
    clones = {"coopOnly", "clan", "event", "disabled", "preserved", "unavailable"}
    by_key = collections.defaultdict(list)
    for sid, o in extract.items():
        w = wg.get(str(sid))
        if w:
            by_key[(norm_name(w["name"]), o["tier"])].append(sid)
    skip, dup = set(), []
    for key, sids in by_key.items():
        if len(sids) > 1:
            keep = [s for s in sids if extract[s].get("group") not in clones] or sids
            skip.update(s for s in sids if s not in keep)
            dup.append(f"{wg[str(sids[0])]['name']} T{key[1]}: " + ", ".join(
                f"{extract[s].get('name')}[{extract[s].get('group')}]{'' if s in keep else ' (not compared)'}"
                for s in sids))

    schema = set()
    for o in extract.values():
        schema.update(o)
        schema.update(f"con:{c['kind']}" for c in o.get("consumables") or [])

    t = Tally()
    matched_keys, no_display, ours_unmatched = set(), [], []
    per_type = collections.Counter()
    for sid, o in extract.items():
        if sid in skip:
            continue
        ty = o.get("type", "Cruiser")
        if args.type and ty != args.type:
            continue
        o = dict(o, type=ty)
        w = wg.get(str(sid))
        if not w:
            no_display.append(f"{o.get('name')} (T{o.get('tier')} {ty}, group={o.get('group')})")
            continue
        key = (norm_name(w["name"]), o["tier"])
        recs = theirs.get(key)
        if not recs:
            ours_unmatched.append(f"{w['name']} (T{o['tier']} {ty}, {o.get('name')}, group={o.get('group')})")
            continue
        if len(recs) > 1:
            dup.append(f"{w['name']} T{o['tier']}: {len(recs)} shiptool rows share this name")
        matched_keys.add(key)
        per_type[ty] += 1
        compare_ship(t, o, recs[0], f"{w['name']} T{o['tier']}", schema)

    types_in_scope = {o.get("type", "Cruiser") for o in extract.values()} if not args.type else {args.type}
    tiers = {o["tier"] for o in extract.values()}
    theirs_unmatched = sorted(
        f"{r['name']} (T{r['tier']} {r['type']})" for k, rs in theirs.items() for r in rs
        if k not in matched_keys and r["type"] in types_in_scope and r["tier"] in tiers)

    print(f"extract: {args.extract}")
    print(f"shiptool reference version(s): {ref['meta'].get('shiptool_version')}")
    print(f"joined ships: {sum(per_type.values())}  by type: {dict(per_type)}")
    out_json = {}
    for ty in sorted(t.stats):
        print(f"\n===== {ty} ({per_type[ty]} joined) =====")
        print(f"{'field':58} {'compared':>8} {'match':>6} {'mismatch':>8} {'not comparable':>14}")
        for field, (n, ok, nc, bad) in t.stats[ty].items():
            print(f"{field:58} {n:8d} {ok:6d} {len(bad):8d} {nc:14d}")
        for field, (n, ok, nc, bad) in t.stats[ty].items():
            if not bad:
                continue
            out_json.setdefault(ty, {})[field] = bad
            print(f"\n  {ty} / {field}: {len(bad)} mismatch(es)  [ship: ours vs shiptool]")
            for ship, a, b in bad[: args.max_list]:
                print(f"    {ship}: {a} vs {b}")
            if len(bad) > args.max_list:
                print(f"    ... {len(bad) - args.max_list} more (raise --max-list)")

    print("\n===== per-type summary =====")
    print(f"{'type':12} {'ships':>6} {'compared':>9} {'match':>7} {'mismatch':>9} {'match %':>8}")
    for ty in sorted(t.stats):
        n = sum(v[0] for v in t.stats[ty].values())
        ok = sum(v[1] for v in t.stats[ty].values())
        print(f"{ty:12} {per_type[ty]:6d} {n:9d} {ok:7d} {n - ok:9d} {100 * ok / max(n, 1):8.2f}")

    def dump(title, items):
        print(f"\n{title}: {len(items)}")
        for x in items[: args.max_list * 4]:
            print(f"    {x}")
        if len(items) > args.max_list * 4:
            print(f"    ... {len(items) - args.max_list * 4} more")

    dump("extract ships with a display name but no shiptool row (unmatched, ours)", sorted(ours_unmatched))
    dump("shiptool rows with no extract ship (unmatched, theirs)", theirs_unmatched)
    dump("extract ships absent from the WG name dump (no display name; not joined)", sorted(no_display))
    dump("ambiguous joins (several ships share one normalised name + tier)", sorted(set(dup)))
    if args.json_out:
        json.dump({"mismatches": out_json, "ours_unmatched": ours_unmatched, "theirs_unmatched": theirs_unmatched,
                   "no_display": no_display}, open(args.json_out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--build-ref":
        if len(sys.argv) != 4:
            sys.exit("usage: --build-ref PAGES_DIR OUT.json")
        return build_ref(sys.argv[2], sys.argv[3])
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("extract")
    ap.add_argument("wg_ships")
    ap.add_argument("ref")
    ap.add_argument("--max-list", type=int, default=12, help="mismatching ships printed per field")
    ap.add_argument("--type", help="restrict to one ship type, e.g. Cruiser")
    ap.add_argument("--json-out", help="write every mismatch to this JSON file")
    validate(ap.parse_args())


if __name__ == "__main__":
    main()
