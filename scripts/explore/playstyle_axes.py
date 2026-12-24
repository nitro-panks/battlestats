"""Prototype: hull and damage-mode axes for every ship type, tiers 5 and up.

Inputs are the WG public API payload written by fetch_wg_ship_profiles.py and
the GameParams slim written by extract_gameparams_ships.py. The WG payload
gives the ship list, display names and premium flags; its `default_profile` is
the STOCK configuration and omits SAP, consumables, sigma, shell drag,
airstrikes and reliable secondaries, so GameParams (top configuration)
overrides every number it carries.

    python scripts/explore/playstyle_axes.py SHIPS.json --gameparams GP.json \
        [--type Battleship] [--tier N] [--names a,b] [--json OUT]

`--json` writes {"types": {<Type>: {"hulls", "modes", "rows"}}}. Ships are
ranked within (type, hull class); the tier-median index that removes power
creep is computed within type.

Not scored: aircraft. Carriers get no modes and every carrier row is
"generalist"; a hybrid's squadrons surface only as the `hybrid` tag.
"""
import argparse
import bisect
import json
import re
import statistics
import unicodedata
from collections import Counter, defaultdict

MIN_TIER = 5
SCORES = ("fire", "he_dpm", "ap_dpm", "alpha", "torpedo", "secondary")
GUN_MODES = ("fire", "he_dpm", "ap_dpm", "alpha")
# A score must clear this percentile of its (type, hull) pool to count as a mode.
MODE_FLOOR = 60
# Weapons that are not one of the type's modes decorate the primary mode. They
# surface as tags, and only when the ship stands out in its pool.
TAG_FLOOR = 80

# Per type: hull classes (ranking pools and the filter buttons) and the modes
# that may be a primary, in fixed colour-slot order.
TYPES = {
    "Destroyer": {
        "hulls": [
            {"key": "standard", "label": "Standard",
             "title": "Standard destroyer: hull HP, surface detection and guns typical for the tier "
                      "(Shimakaze, Gearing, Daring, Småland)"},
            {"key": "large", "label": "Large",
             "title": "Large destroyer or destroyer leader: hull HP at least 20% above the tier median, "
                      "or surface detection at least 10% worse than it, or 139 mm+ guns on a hull at "
                      "least 10% above it (Kléber, Khabarovsk, Elbing, Tashkent, Harugumo)"},
        ],
        # Torpedo boat versus gunboat is the central split, so torpedoes are a mode.
        "modes": ["fire", "he_dpm", "ap_dpm", "torpedo"],
    },
    "Cruiser": {
        "hulls": [
            {"key": "light", "label": "Light", "title": "Light cruiser (155 mm and below)"},
            {"key": "heavy", "label": "Heavy", "title": "Heavy cruiser"},
            {"key": "large", "label": "Large", "title": "Large cruiser"},
        ],
        "modes": ["fire", "he_dpm", "ap_dpm", "alpha"],
    },
    "Battleship": {
        "hulls": [
            {"key": "standard", "label": "Battle line",
             "title": "Battle-line battleship: top speed under 26 kn or less than 2 kn above the tier median "
                      "(Yamato, Montana, Großer Kurfürst, Kremlin, Conqueror, Vermont)"},
            {"key": "fast", "label": "Fast",
             "title": "Fast battleship or battlecruiser: top speed at least 2 kn above the tier median "
                      "and at least 26 kn (Kongō, Hood, Iowa, Schlieffen, Incomparable, St. Vincent). Speed only: armour "
                      "is not in the data, so thin-skinned battlecruisers and fast battleships share "
                      "this class"},
        ],
        # Battleship HE damage and fire setting travel together, so `fire`
        # stands for both and the secondary battery takes the second slot.
        "modes": ["fire", "secondary", "ap_dpm", "alpha"],
        # Every battleship has secondaries and the main battery is always in
        # use, so the secondary battery is a mode only where it stands out.
        "floors": {"secondary": TAG_FLOOR},
    },
    "AirCarrier": {
        "hulls": [{"key": "carrier", "label": "Carrier",
                   "title": "Aircraft carrier. Aircraft are not scored, so every carrier is a generalist"}],
        "modes": [],
    },
    "Submarine": {
        "hulls": [{"key": "submarine", "label": "Submarine",
                   "title": "Submarine. Only the default torpedo is scored; deck guns surface as a tag"}],
        "modes": ["torpedo"],
    },
}

# Horizontal dispersion in metres at R km. Battleship formulas vary by nation,
# so battleships (and submarine deck guns) get no dispersion excess.
STANDARD_DISPERSION = {"Cruiser": (6.9, 33), "Destroyer": (7.5, 15)}


def fold(name):
    """Accent-insensitive key, so `Zao` finds `Zaō`."""
    return unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()


def caliber_mm(artillery):
    names = [slot["name"] for slot in artillery["slots"].values()]
    found = [int(m.group(1)) for n in names if (m := re.match(r"\s*(\d{2,3})\s*mm", n))]
    return max(found) if found else None


def barrels(slots):
    return sum(s["barrels"] * s["guns"] for s in (slots or {}).values())


def raw_metrics(ship):
    """Stock numbers from the WG API. GameParams overrides them where it can."""
    p = ship["default_profile"]
    art, hull = p.get("artillery"), p.get("hull") or {}
    m = {
        "caliber": None, "barrels": 0, "reload": None, "range": None,
        "hp": hull.get("health"), "disp_excess": None, "has_guns": False, "has_he": False,
        "he_dpm": 0, "ap_dpm": 0, "fire": 0, "alpha": 0,
        "conceal": (p.get("concealment") or {}).get("detect_distance_by_ship"),
        "speed": (p.get("mobility") or {}).get("max_speed"),
    }
    if art and art["shells"]:
        n = barrels(art["slots"])
        rate = art["gun_rate"]  # rounds per barrel per minute
        he, ap = art["shells"].get("HE"), art["shells"].get("AP")
        rng = art["distance"]
        slope, base = STANDARD_DISPERSION.get(ship["type"], (None, None))
        m.update({
            "caliber": caliber_mm(art), "barrels": n, "reload": art["shot_delay"],
            "range": rng, "has_guns": True,
            # Cruiser guns follow 6.9R+33; battleship-style guns sit well above it.
            "disp_excess": art["max_dispersion"] - (slope * rng + base) if slope else None,
            "has_he": he is not None,
            "he_dpm": n * rate * he["damage"] if he else 0,
            "ap_dpm": n * rate * ap["damage"] if ap else 0,
            "fire": n * rate * he["burn_probability"] / 100 if he else 0,
            "alpha": n * max(s["damage"] for s in art["shells"].values()),
        })
    torp = p.get("torpedoes")
    # Deep-water torpedoes (Pan-Asian cruisers) come back with null damage and
    # range. The launcher exists, so flag it instead of scoring it as zero.
    m["torp_unknown"] = bool(torp) and torp.get("max_damage") is None
    if torp and not m["torp_unknown"]:
        tubes = barrels(torp["slots"])
        m["torp_range"] = torp["distance"]
        m["torp_tubes"] = tubes
        # Damage per minute, weighted by reach: a 6 km torpedo on a cruiser is
        # a self-defence tool, a 12 km one is a damage source.
        m["torpedo"] = tubes * torp["max_damage"] * 60 / torp["reload_time"] * min(torp["distance"] / 10, 1.5)
    else:
        m["torp_range"], m["torp_tubes"], m["torpedo"] = 0, 0, 0
    atba = p.get("atbas")
    if atba and atba.get("slots"):
        dpm = sum(
            (s.get("gun_rate") or 0) * (s.get("damage") or 0) * (hull.get("atba_barrels") or 0) / max(len(atba["slots"]), 1)
            for s in atba["slots"].values()
        )
        m["secondary"] = dpm * atba["distance"]
    else:
        m["secondary"] = 0
    return m


def secondary_score(sec, tier):
    """Secondary-battery damage per minute, discounted for weak HE, times reach.

    HE that cannot penetrate the plating battleships carry at the tier (19 mm
    at tier 5, 25 mm at 6-7, 32 mm from 8) shatters on most of what a brawler
    shoots at, so it counts at half. Without this the score rewards a mass of
    small guns over the German 1/4-penetration batteries. Reach works as for
    torpedoes: 5 km secondaries are self-defence, 8 km is a brawling weapon.
    Not in the data: the improved secondary dispersion of Massachusetts,
    Georgia and Ohio (every battery reports sigma 1.0).
    """
    plating = 19 if tier <= 5 else 25 if tier <= 7 else 32
    dpm = 0
    for g in sec["groups"]:
        weak = g["shell"] == "HE" and g["he_pen"] < plating
        dpm += g["barrels"] * 60 / g["reload"] * g["damage"] * (0.5 if weak else 1)
    return dpm * sec["range_km"]


def best(items, key):
    vals = [i[key] for i in items if i.get(key) is not None]
    return max(vals) if vals else None


def overlay_gameparams(m, g, ship_type, tier):
    """Replace stock WG API numbers with the top configuration from GameParams.

    Also fills what the API cannot see: SAP, deep-water torpedoes, secondaries,
    sigma, shell flight time, concealment and consumables. Returns the display
    extras.
    """
    sh = g.get("shells", {})
    m["hp"], m["conceal"], m["speed"] = g["hp"], g["conceal_km"], g["speed"]
    if sh:
        n, rate = g["barrels"], 60 / g["reload"]
        he, ap, sap = sh.get("HE"), sh.get("AP"), sh.get("SAP")
        if not m["has_guns"] or ship_type != "Cruiser":
            # Cruisers keep the API's stock-range figure. Everything else, and
            # a cruiser the API returns without shells (SAP-only Messina), is
            # measured at top-configuration range against the type's formula.
            slope, base = STANDARD_DISPERSION.get(ship_type, (None, None))
            m["disp_excess"] = (g["dispersion"]["at_max"] - (slope * g["range_km"] + base)) if slope else None
        m.update({
            "caliber": g["caliber"], "barrels": n, "reload": g["reload"],
            "range": g["range_km"], "has_guns": True, "has_he": he is not None,
            "he_dpm": n * rate * he["damage"] if he else 0,
            # SAP is the Italian line's sustained shell; score it with AP.
            "ap_dpm": n * rate * max((s["damage"] for s in (ap, sap) if s), default=0),
            "fire": n * rate * he["fire_chance"] if he else 0,
            "alpha": n * max(s["damage"] for s in sh.values()),
        })
    t = g.get("torpedo")
    if t:
        # The default torpedo of the top module. Alternatives the player can
        # switch to (submarine unguided torpedoes, Yamagiri's 20 km option) are
        # not scored.
        m["torp_unknown"] = False
        m["torp_range"], m["torp_tubes"] = t["range_km"], t["tubes"]
        m["torpedo"] = t["tubes"] * t["damage"] * 60 / t["reload"] * min(t["range_km"] / 10, 1.5)
    sec = g.get("secondaries")
    m["secondary"] = secondary_score(sec, tier) if sec else 0
    m["hybrid"] = bool(g.get("hybrid"))
    # What separates one ship from its reskin when the guns are identical.
    m["identity"] = (round(g["speed"], 1), g["conceal_km"], g["rudder_s"],
                     (sec or {}).get("dpm"), tuple(g.get("plane_names", [])),
                     json.dumps(g.get("submarine"), sort_keys=True))
    cons = g["consumables"]
    of = lambda kind: [c for c in cons if c["kind"] == kind]
    main_shell = sh.get("HE") or sh.get("SAP") or sh.get("AP") or {}
    strike = g.get("airstrike") or {}
    return {
        "sigma": g.get("sigma"), "flight_12km": main_shell.get("flight_12km"),
        "shell_speed": main_shell.get("speed"),
        "conceal": g["conceal_km"], "conceal_smoke_fire": g["conceal_smoke_fire_km"],
        "speed": round(g["speed"], 1), "rudder": g["rudder_s"],
        "radar_km": best(of("radar"), "range_km"), "hydro_km": best(of("hydro"), "range_km"),
        "smoke": bool(of("smoke")), "heal": bool(of("heal")),
        "speed_boost": bool(of("speed_boost")), "reload_boost": bool(of("reload_boost")),
        "has_sap": "SAP" in sh, "deep_water_torps": bool(t and t["deep_water"]),
        "airstrike": bool(strike.get("surface")),
        "torp_range": t["range_km"] if t else 0,
        "wg_archetype": g["wg_archetype"],
    }


def percentile(sorted_vals, v):
    """Share of the group at or below v, 0-100. Zero stays zero."""
    if v <= 0:
        return 0
    return round(100 * bisect.bisect_right(sorted_vals, v) / len(sorted_vals))


# GameParams `group`: how a ship is obtained. Lower ranks represent a clone set.
GROUP_RANK = {"upgradeable": 0, "superShip": 0, "earlyAccess": 0,
              "premium": 1, "special": 1, "specialUnsellable": 1, "ultimate": 1}
RESKIN_PREFIX = ("AL ", "ARP ", "BA ", "HSF ", "STAR ", "GQ ")
RESKIN_SUFFIX = (" B", " Golden", " CLR", " TE", " VL", " ST", " 2", " R", " BF")


def representative_key(s):
    """Sort key that puts the original ahead of its reskins.

    Tech-tree ships first, then purchasable ships, then clan-battle rentals and
    test ships. Within a rank a name carrying a collaboration or variant marker
    loses, then the lower GameParams index wins: reskins are numbered after
    their originals (Belfast PBSC507, Bóinn PBSC707).
    """
    g, name = s["_g"], s["name"].replace("\xa0", " ")  # the API mixes in no-break spaces
    marked = (name.startswith(RESKIN_PREFIX) or name.endswith(RESKIN_SUFFIX)
              or "[" in name or name.isupper())
    number = int(g["index"][4:]) if g.get("index", "")[4:].isdigit() else 999
    rank = GROUP_RANK.get(g.get("group"), 2) if g else 1 + bool(s["is_special"])
    return (rank, marked, number, len(name), name)


def drop_clones(ships):
    """Collapse reskins ([Moskva], PTRPVLSK, Napoli B) onto one record.

    A clone has the same type, tier, nation and gun/hull numbers as its
    original. Outside cruisers the key also carries speed, concealment, rudder
    shift, secondaries, plane names and submarine battery and sonar, because
    carriers and submarines have no gun numbers to tell two ships apart.
    """
    groups = defaultdict(list)
    for s in ships:
        m = s["_m"]
        key = (s["type"], s["tier"], s["nation"], m["caliber"], m["barrels"], m["reload"],
               m["hp"], m["alpha"], None if m["range"] is None else round(m["range"], 1),
               round(m["he_dpm"]), round(m["torpedo"]))
        if s["type"] != "Cruiser":
            key += (m.get("identity"),)
        groups[key].append(s)
    kept = []
    for group in groups.values():
        group.sort(key=representative_key)
        group[0]["_clones"] = [s["name"] for s in group[1:]]
        kept.append(group[0])
    return kept


def hull_class(ship_type, m, med):
    """Hull class from the ship's numbers and its tier's medians within type."""
    if ship_type == "Cruiser":
        c = m["caliber"]
        if c is None:
            return "unknown"
        if c <= 155:
            return "light"
        if c < 280:
            return "heavy"
        # Battleship-calibre guns. "Large" also needs the hull to match: Gouden
        # Leeuw and Brennus carry them on an ordinary cruiser hull, so they are
        # heavy cruisers with unusually large guns, not large cruisers.
        return "large" if m["hp"] >= 1.15 * med["hp"] else "heavy"
    if ship_type == "Destroyer":
        hp, conceal = m["hp"] / med["hp"], m["conceal"] / med["conceal"]
        # Three signatures of an oversized hull. Concealment catches the fast
        # leaders whose HP is ordinary at tier 10 (Kléber, Khabarovsk, Marceau).
        big_guns = (m["caliber"] or 0) >= 139 and hp >= 1.10
        return "large" if hp >= 1.20 or conceal >= 1.10 or big_guns else "standard"
    if ship_type == "Battleship":
        # The 26 kn floor keeps a 24 kn dreadnought out of the class at tier 5,
        # where the median is 22 kn.
        return "fast" if m["speed"] >= max(med["speed"] + 2, 26) else "standard"
    return TYPES[ship_type]["hulls"][0]["key"]


def modes(m, pct, mode_keys, floors=None):
    """Primary and runner-up mode from standing in the pool, plus tags."""
    floors = floors or {}
    tags = [s for s in ("torpedo", "secondary") if s not in mode_keys and pct[s] >= TAG_FLOOR]
    if m["torp_unknown"]:
        tags.append("torpedo?")
    ranked = [s for s in sorted(mode_keys, key=lambda s: -pct[s]) if pct[s] >= floors.get(s, MODE_FLOOR)]
    ap_only = m["has_guns"] and not m["has_he"]
    if ap_only and "ap_dpm" in mode_keys:
        # AP-only (or SAP-only) is a playstyle by itself; reload separates
        # sustained AP from big salvos. It always names a gun mode, unless a
        # torpedo or secondary mode outranks it.
        gun = "ap_dpm" if m["reload"] <= 10 or "alpha" not in mode_keys else "alpha"
        other = [s for s in ranked if s not in GUN_MODES]
        if other and pct[other[0]] > pct[gun]:
            return other[0], gun, tags, True
        return gun, (other[0] if other else None), tags, True
    # he_dpm and fire travel together; report the stronger, not both.
    if len(ranked) > 1 and {ranked[0], ranked[1]} == {"fire", "he_dpm"}:
        ranked.pop(1)
    return (ranked[0] if ranked else "generalist"), (ranked[1] if len(ranked) > 1 else None), tags, ap_only


def build_type(ship_type, ships, gameparams, skipped):
    cfg = TYPES[ship_type]
    pool = []
    for s in ships:
        s["_m"] = raw_metrics(s)
        g = gameparams.get(str(s["ship_id"]))
        s["_gp"] = overlay_gameparams(s["_m"], g, ship_type, s["tier"]) if g else None
        s["_g"] = g or {}
        if s["_g"].get("group") == "coopOnly":
            skipped.append((s["name"], ship_type, "co-op only variant of a ship already listed"))
            continue
        # A cruiser, destroyer or battleship is scored on its guns. Without
        # shell data from either source nothing can be scored.
        if ship_type in ("Cruiser", "Destroyer", "Battleship") and not s["_m"]["has_guns"]:
            skipped.append((s["name"], ship_type, "no shell data in the WG API and no GameParams record"))
            continue
        pool.append(s)
    before = len(pool)
    pool = drop_clones(pool)
    by_tier = defaultdict(list)
    for s in pool:
        by_tier[s["tier"]].append(s)
    # Pass 1: remove power creep. Each score becomes an index against the
    # tier's median ship of this type (1.0 = typical for the tier), and hull
    # class is fixed from the ship's numbers against the tier medians.
    for tier, group in by_tier.items():
        med = {k: statistics.median(s["_m"][k] for s in group) for k in ("hp", "conceal", "speed")}
        for k in SCORES:
            positive = [s["_m"][k] for s in group if s["_m"][k] > 0]
            med[k] = statistics.median(positive) if positive else 1
        for s in group:
            s["_hull"] = hull_class(ship_type, s["_m"], med)
            s["_idx"] = {k: s["_m"][k] / med[k] for k in SCORES}
    # Pass 2: rank the tier-adjusted index within hull class, across tiers.
    # Ranking across hulls made every big gun "alpha"; a large cruiser should
    # be compared with other large cruisers.
    by_hull = defaultdict(list)
    for s in pool:
        by_hull[s["_hull"]].append(s)
    rows = []
    for group in by_hull.values():
        sorted_by = {k: sorted(s["_idx"][k] for s in group) for k in SCORES}
        for s in group:
            m = s["_m"]
            pct = {k: percentile(sorted_by[k], s["_idx"][k]) for k in SCORES}
            primary, secondary, tags, ap_only = modes(m, pct, cfg["modes"], cfg.get("floors"))
            gpx = s["_gp"] or {}
            tags += [t for t, on in (
                ("SAP", gpx.get("has_sap")), ("airstrike", gpx.get("airstrike")),
                ("radar", gpx.get("radar_km")), ("smoke", gpx.get("smoke")),
                ("deep-water torps", gpx.get("deep_water_torps")),
                ("reload boost", gpx.get("reload_boost")), ("speed boost", gpx.get("speed_boost")),
                ("hybrid", m.get("hybrid")),
                ("deck guns", ship_type == "Submarine" and m["has_guns"]),
            ) if on]
            guns = m["has_guns"]
            rows.append({
                "ship_id": s["ship_id"], "name": s["name"], "type": ship_type, "tier": s["tier"],
                "nation": s["nation"], "premium": s["is_premium"] or s["is_special"],
                "hull": s["_hull"], "caliber": m["caliber"],
                "barrels": m["barrels"], "reload": m["reload"], "hp": m["hp"],
                "range": m["range"],
                "disp_excess": None if m["disp_excess"] is None else round(m["disp_excess"]),
                "primary": primary, "secondary": secondary, "tags": tags, "ap_only": ap_only,
                "pct": pct,
                "idx": {k: round(s["_idx"][k], 3) for k in SCORES},
                "raw": {k: round(m[k], 1) for k in SCORES},
                "clones": s["_clones"],
                # A ship without a main battery has no sigma or shell to show.
                "gp": gpx and {**gpx, **({} if guns else {"sigma": None, "flight_12km": None, "shell_speed": None})} or None,
            })
    rows.sort(key=lambda r: (r["tier"], r["hull"], r["primary"], r["name"]))
    return rows, before - len(pool)


def build(ships, gameparams=None):
    """Score every type. Returns the output document and the skipped ships."""
    out, skipped = {"types": {}}, []
    for ship_type, cfg in TYPES.items():
        mine = [s for s in ships.values()
                if s["type"] == ship_type and s["tier"] >= MIN_TIER and s.get("default_profile")]
        rows, merged = build_type(ship_type, mine, gameparams or {}, skipped)
        hull_keys = {h["key"] for h in cfg["hulls"]}
        for r in rows:
            assert r["hull"] in hull_keys, (r["name"], r["hull"])
            assert r["primary"] in cfg["modes"] + ["generalist"], (r["name"], r["primary"])
        out["types"][ship_type] = {"hulls": cfg["hulls"], "modes": cfg["modes"], "rows": rows}
        print(f"{ship_type}: {len(mine)} in the WG API, {merged} reskins merged, {len(rows)} rows")
    return out, skipped


def show(rows):
    head = f"{'ship':<24}{'T':>3} {'hull':<10}{'mm':>4}{'rld':>6}  {'primary':<10}{'second':<10}" + "".join(f"{s[:5]:>6}" for s in SCORES)
    print(head)
    for r in rows:
        print(f"{r['name'][:23]:<24}{r['tier']:>3} {r['hull']:<10}{r['caliber'] or 0:>4}{r['reload'] or 0:>6.1f}  "
              f"{r['primary']:<10}{(r['secondary'] or '-'):<10}" + "".join(f"{r['pct'][s]:>6}" for s in SCORES)
              + "  " + ",".join(r["tags"]))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("ships")
    ap.add_argument("--type", choices=list(TYPES))
    ap.add_argument("--tier", type=int)
    ap.add_argument("--names", help="comma-separated ship names to show")
    ap.add_argument("--json")
    ap.add_argument("--gameparams", help="output of extract_gameparams_ships.py")
    ap.add_argument("--quiet", action="store_true", help="summary only, no ship table")
    a = ap.parse_args()
    gp = json.load(open(a.gameparams)) if a.gameparams else None
    doc, skipped = build(json.load(open(a.ships)), gp)
    rows = [r for t in doc["types"].values() for r in t["rows"]]
    for name, ship_type, why in sorted(skipped):
        print(f"skipped {ship_type} {name}: {why}")
    if gp:
        print("no GameParams match:", [r["name"] for r in rows if not r["gp"]])
    if a.json:
        json.dump(doc, open(a.json, "w"), indent=1)
    view = rows
    if a.type:
        view = [r for r in view if r["type"] == a.type]
    if a.tier:
        view = [r for r in view if r["tier"] == a.tier]
    if a.names:
        want = [n.strip() for n in a.names.split(",")]
        view = [r for n in want for r in rows if fold(r["name"]) == fold(n)]
        missing = [n for n in want if not any(fold(r["name"]) == fold(n) for r in rows)]
        if missing:
            print("not found:", missing)
    if not a.quiet:
        show(view)
    print()
    for ship_type, t in doc["types"].items():
        print(f"{len(t['rows'])} {ship_type} T{MIN_TIER}+ |",
              "hull:", dict(Counter(r["hull"] for r in t["rows"])), "|",
              "primary:", dict(Counter(r["primary"] for r in t["rows"])))
