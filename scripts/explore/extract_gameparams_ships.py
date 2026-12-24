"""Slim GameParams down to what playstyle scoring needs, top configuration.

Input: the JSON (or its pickle) written by
`wowsunpack -g <game dir> game-params gp.json` (390 MB). Output: one record per
ship of the five playable types, tiers 5 to 11, keyed by the WG ship_id (which
is the GameParams `id`). Covers what the WG public API omits or gets wrong:
top-configuration guns, sigma, shell drag and flight time, SAP, deep-water and
alternative torpedoes, secondaries, concealment while firing in smoke,
consumables, airstrikes, submarine battery and sonar.

    python scripts/explore/extract_gameparams_ships.py gp.pkl OUT.json

How a ship is laid out in GameParams
- `ShipUpgradeInfo` holds the research modules. Each has a `ucType` (`_Hull`,
  `_Artillery`, `_Suo` = fire control, `_Torpedoes`, `_Engine`, `_Sonar`, and
  the plane modules), a `prev` (the module it is researched from) and
  `components`, a map from component kind to the names of top-level keys of
  the ship record (`B_Hull`, `AB2_Artillery`, ...).
- The top configuration is the leaf of each chain: the module nothing names as
  `prev`. In this client every ship has exactly one leaf per module type; the
  extractor records `module_choices` if that ever stops being true.
- One gun or torpedo module usually lists one component per hull
  (`[A1_Artillery, B1_Artillery]`); the one that the top hull also lists is the
  one in play. Alternative hulls (HSF Harekaze A/B/C) are modelled by the game
  as a research chain, so the leaf is hull C.
- A weapon component holds its mounts under `HP_*` keys. Mounts of one battery
  can differ in barrel count (King George V: 4+4+2), so `barrels` sums every
  mount while caliber, reload and shells come from the dominant group.

Not covered: armor by location, turret firing arcs, aircraft squadrons. Plate
thicknesses are present but keyed by opaque plate ids, and `horizSector` is
relative to a turret facing that GameParams does not state.
"""
import json
import math
import pickle
import sys
from collections import Counter

BW = 30.0  # one BigWorld distance unit is 30 m
RUDDER_DISPLAY = 1.305  # in-port rudder shift = rudderTime / 1.305
FLIGHT_TIME_SCALE = 2.75  # matches shiptool.st; with quadratic-only drag
REF_RANGE_M = 12000  # same reference shiptool.st uses for flight time
MIN_TIER = 5
# GameParams species, which are also the WG API `type` spellings.
SPECIES = ("Destroyer", "Cruiser", "Battleship", "AirCarrier", "Submarine")
PLANE_MODULES = {"_Fighter": "attack", "_DiveBomber": "dive_bomber",
                 "_TorpedoBomber": "torpedo_bomber", "_SkipBomber": "skip_bomber"}

# Consumable types that define a playstyle, and the fields worth keeping.
CONSUMABLES = {
    "rls": "radar", "sonar": "hydro", "smokeGenerator": "smoke",
    "regenCrew": "heal", "speedBoosters": "speed_boost",
    "artilleryBoosters": "reload_boost", "torpedoReloader": "torp_reload",
    "airDefenseDisp": "dfaa", "scout": "spotter", "fighter": "fighter",
    "healForsage": "heal", "hydrophone": "hydrophone",
    "submarineLocator": "sub_surveillance", "fastRudders": "fast_rudders",
    "subsEnergyFreeze": "battery_reserve",
}


def flight_times(shell, max_range_m):
    """Seconds to 12 km and to max range, reproducing shiptool.st's trajectory model.

    Differences from the previous version: time scale 2.75 (not 3.0); pure quadratic drag
    (no `cw_lin * v` term); g = 9.8; muzzle 10 m above the water; explicit Euler with a
    0.16 s step that halves (floor 0.01 s) when the next two steps would go below the
    surface. The 12 km figure is reported even when the ship cannot reach 12 km, as
    shiptool does, provided the shell can ballistically.
    """
    g, t0, lapse, p0, r_gas, molar = 9.8, 288.15, 0.0065, 101325.0, 8.31447, 0.0289644
    d, mass, v0 = shell["bulletDiametr"], shell["bulletMass"], shell["bulletSpeed"]
    k = 0.5 * shell["bulletAirDrag"] * (d / 2) ** 2 * math.pi / mass
    expo = g * molar / (r_gas * lapse)
    far = max(max_range_m, REF_RANGE_M)
    table, angle = [(0.0, 0.0)], 0.0
    while angle < 45.0:
        angle += 0.1
        a = math.radians(angle)
        vx, vy, x, y, t = v0 * math.cos(a), v0 * math.sin(a), 0.0, 10.0, 0.0
        while y > 0:
            temp = t0 - lapse * y
            rho = p0 * (temp / t0) ** expo * molar / (r_gas * temp)
            speed = math.hypot(vx, vy)
            ax, ay = -k * rho * speed * vx, -g - k * rho * speed * vy
            dt = 0.16
            while y + vy * dt * 2 < 0 and dt > 0.01:
                dt = max(dt / 2, 0.01)
            x += dt * vx
            y += dt * vy
            vx += dt * ax
            vy += dt * ay
            t += dt
        table.append((x, t / FLIGHT_TIME_SCALE))
        if x > far:
            break

    def at(rng):
        for (x0, s0), (x1, s1) in zip(table, table[1:]):
            if x0 <= rng <= x1:
                return round(s0 + (s1 - s0) * (rng - x0) / (x1 - x0), 2)
        return None

    return at(REF_RANGE_M), at(max_range_m)


def leaves(upgrades, uc_type):
    """Ends of a research chain: modules nothing else names as `prev`, sorted."""
    mods = {k: u for k, u in upgrades.items() if isinstance(u, dict) and u.get("ucType") == uc_type}
    prevs = {u["prev"] for u in mods.values()}
    return [(k, mods[k]) for k in sorted(mods) if k not in prevs]


def leaf(upgrades, uc_type, choices=None):
    """The top module. With several leaves the last by name wins, and is noted."""
    tops = leaves(upgrades, uc_type)
    if len(tops) > 1 and choices is not None:
        choices[uc_type] = {"leaves": [k for k, _ in tops], "chosen": tops[-1][0]}
    return tops[-1][1] if tops else None


def component(ship, upgrades, uc_type, comp, hull_up, choices=None):
    """The component of `comp` kind in play with the top module and top hull."""
    up = leaf(upgrades, uc_type, choices)
    on_hull = hull_up["components"].get(comp) or []
    names = (up or {}).get("components", {}).get(comp) or on_hull
    # A module lists one component per hull; keep those the top hull mounts.
    fitting = [n for n in names if n in on_hull] or names
    return ship.get(fitting[-1]) if fitting else None


def mounts(module):
    return [v for k, v in module.items() if k.startswith("HP_") and isinstance(v, dict)]


def mount_groups(guns):
    """Mounts grouped by what they fire, largest total barrel count first."""
    groups = {}
    for g in guns:
        key = (round(g["barrelDiameter"] * 1000), g["shotDelay"], tuple(g["ammoList"]))
        groups.setdefault(key, []).append(g)
    return sorted(groups.values(), key=lambda ms: -sum(m["numBarrels"] for m in ms))


def dispersion(gun, max_range_m):
    """Horizontal dispersion as metres = slope * km + base, and at max range."""
    slope = (gun["idealRadius"] - gun["minRadius"]) / gun["idealDistance"]
    base = gun["minRadius"] * BW
    return {"slope": round(slope * 1000, 2), "base": round(base, 1),
            "at_max": round(slope * max_range_m + base, 1)}


def shell_record(p, rng):
    ref, at_max = flight_times(p, rng)
    return {
        "damage": p["alphaDamage"], "speed": p["bulletSpeed"],
        "drag": p["bulletAirDrag"], "mass": p["bulletMass"],
        "krupp": p["bulletKrupp"],
        "fire_chance": max(p["burnProb"], 0),
        "he_pen": p["alphaPiercingHE"], "sap_pen": math.floor(p["alphaPiercingCS"]),
        "ricochet": [p["bulletRicochetAt"], p["bulletAlwaysRicochetAt"]],
        "fuse_threshold": p["bulletDetonatorThreshold"],
        "flight_12km": ref, "flight_max": at_max,
    }


def shell_kind(p):
    return {"CS": "SAP"}.get(p["ammoType"], p["ammoType"])


def torpedo_record(p):
    return {
        "damage": round(p["alphaDamage"] / 3 + p["damage"]),
        "range_km": round(p["maxDist"] * BW / 1000, 1), "speed": p["speed"],
        "detect_km": p["visibilityFactor"], "deep_water": bool(p.get("isDeepWater")),
    }


def secondaries(atba, gp):
    """Secondary battery: range and damage per minute over every mount, both sides."""
    guns = mounts(atba)
    if not guns:
        return None
    groups, dpm, fires = [], 0.0, 0.0
    for ms in mount_groups(guns):
        g0 = ms[0]
        p = gp[g0["ammoList"][0]]
        n = sum(m["numBarrels"] for m in ms)
        rate = 60 / g0["shotDelay"]
        dpm += n * rate * p["alphaDamage"]
        fires += n * rate * max(p["burnProb"], 0)
        groups.append({
            "caliber": round(g0["barrelDiameter"] * 1000), "barrels": n, "mounts": len(ms),
            "reload": g0["shotDelay"], "shell": shell_kind(p), "damage": p["alphaDamage"],
            "fire_chance": max(p["burnProb"], 0), "he_pen": p["alphaPiercingHE"],
        })
    return {"range_km": round(atba["maxDist"] / 1000, 2), "dpm": round(dpm),
            "fires_per_min": round(fires, 2), "barrels": sum(g["barrels"] for g in groups),
            "sigma": atba.get("sigmaCount"), "groups": groups}


def extract(ship, gp):
    ups = ship["ShipUpgradeInfo"]
    choices = {}
    hull_up = leaf(ups, "_Hull", choices)
    if not hull_up:
        return None
    hull = ship[hull_up["components"]["hull"][-1]]
    art = component(ship, ups, "_Artillery", "artillery", hull_up, choices)
    fc = component(ship, ups, "_Suo", "fireControl", hull_up, choices) or {}
    out = {
        "id": ship["id"], "index": ship["index"], "name": ship["name"],
        "type": ship["typeinfo"]["species"],
        "tier": ship["level"], "nation": ship["typeinfo"]["nation"],
        "group": ship["group"], "wg_archetype": ship.get("archetype"),
        "hp": hull["health"], "speed": hull["maxSpeed"] * hull.get("speedCoef", 1.0),
        "rudder_s": round(hull["rudderTime"] / RUDDER_DISPLAY, 1),
        "turn_radius": hull["turningRadius"],
        "conceal_km": hull["visibilityFactor"],
        "conceal_air_km": hull["visibilityFactorByPlane"],
        "conceal_smoke_fire_km": hull["visibilityCoefGKInSmoke"],
    }
    if art and mounts(art):
        guns = mounts(art)
        groups = mount_groups(guns)
        main = groups[0]
        g0 = main[0]
        rng = art["maxDist"] * fc.get("maxDistCoef", 1.0)
        out.update({
            "caliber": round(g0["barrelDiameter"] * 1000),
            "barrels": sum(g["numBarrels"] for g in guns),
            "turrets": len(guns), "reload": g0["shotDelay"],
            "traverse_180": math.floor(1800 / g0["rotationSpeed"][0] + 0.5 + 1e-9) / 10,  # half up
            "range_km": round(rng / 1000, 2),
            "sigma": art["sigmaCount"] * fc.get("sigmaCountCoef", 1.0),
            "dispersion": dispersion(g0, rng),
            "turret_layout": dict(sorted(Counter(
                f"{g['numBarrels']:g}x{round(g['barrelDiameter'] * 1000)}" for g in guns).items())),
            "shells": {},
        })
        if len(groups) > 1:
            # Mounts that differ in caliber, reload or ammunition from the
            # dominant group. `barrels` still counts them.
            out["other_main_mounts"] = [
                {"caliber": round(ms[0]["barrelDiameter"] * 1000), "reload": ms[0]["shotDelay"],
                 "barrels": sum(m["numBarrels"] for m in ms)} for ms in groups[1:]]
        for name in g0["ammoList"]:
            p = gp[name]
            out["shells"][shell_kind(p)] = shell_record(p, rng)
    torp = component(ship, ups, "_Torpedoes", "torpedoes", hull_up, choices)
    if torp and mounts(torp):
        tubes = mounts(torp)
        t0 = tubes[0]
        out["torpedo"] = {
            "tubes": sum(t["numBarrels"] for t in tubes), "launchers": len(tubes),
            "reload": t0["shotDelay"], **torpedo_record(gp[t0["ammoList"][0]]),
        }
        # A second torpedo the player can switch to (submarine homing versus
        # unguided, Yamagiri and Kitakami alternatives), or one carried by
        # other launchers of the same ship (Chao Heng).
        names = []
        for t in tubes:
            names += [a for a in t["ammoList"] if a != t0["ammoList"][0] and a not in names]
        if names:
            out["torpedo"]["alternatives"] = [
                {"kind": gp[a].get("ammoType"), **torpedo_record(gp[a])} for a in names]
    atba = component(ship, ups, "_Hull", "atba", hull_up)
    sec = secondaries(atba, gp) if atba else None
    if sec:
        out["secondaries"] = sec
    air = component(ship, ups, "_Hull", "airSupport", hull_up)
    if air and air.get("ammoList"):
        plane = gp.get(air["ammoList"][0], {})
        bomb = gp.get(plane.get("bombName", ""), {})
        # Most cruisers carry an anti-submarine depth-charge strike. Only an HE
        # or AP bomb load is a surface weapon.
        kind = bomb.get("ammoType")
        out["airstrike"] = {
            "kind": kind, "surface": kind in ("HE", "AP", "CS"),
            "range_km": round(air["maxDist"] / 1000, 1),
            "charges": air["chargesNum"], "reload": air["reloadTime"],
            "planes": plane.get("numPlanesInSquadron"),
            "bomb_damage": bomb.get("alphaDamage"), "bomb_fire_chance": bomb.get("burnProb"),
        }
    planes = sorted({PLANE_MODULES[u["ucType"]] for u in ups.values()
                     if isinstance(u, dict) and u.get("ucType") in PLANE_MODULES})
    if planes:
        # Squadron types and top plane names only; no aircraft statistics. A
        # non-carrier with squadrons is a hybrid.
        out["aircraft"] = planes
        out["plane_names"] = sorted(
            name for uc in PLANE_MODULES if (up := leaf(ups, uc))
            for comp in up["components"].values() for c in comp[-1:]
            for name in ship.get(c, {}).get("planes", []))
        out["hybrid"] = out["type"] != "AirCarrier"
    if "SubmarineBattery" in hull:
        battery = hull["SubmarineBattery"]
        deep = hull["buoyancyStates"].get("DEEP_WATER_INVUL")
        sub = {
            "battery_capacity": battery["capacity"], "battery_regen": battery["regenRate"],
            "max_depth_m": -hull["maxBuoyancyLevel"],
            # Speed at depth is the surface speed times the deep-state coefficient.
            "submerged_speed": round(out["speed"] * deep[1], 1) if deep else None,
        }
        ping = component(ship, ups, "_Sonar", "pinger", hull_up, choices)
        if ping:
            sub.update({
                "ping_range_km": round(ping["waveDistance"] / 1000, 2),
                "ping_reload": ping["waveReloadTime"],
                "ping_speed": ping["waveParams"][0]["waveSpeed"][0],
                "ping_lifetime": [s["lifetime"] for s in ping["sectorParams"]],
            })
        out["submarine"] = sub
    out["consumables"] = []
    for slot in ship["ShipAbilities"].values():
        for abil, variant in slot["abils"]:
            c = gp[abil][variant]
            kind = CONSUMABLES.get(c["consumableType"])
            if not kind:
                continue
            logic = c.get("logic", {})
            item = {"kind": kind, "slot": slot["slot"], "choice": len(slot["abils"]) > 1,
                    # Time-based consumables (Kriti's engine boost) carry a capacity
                    # in place of charges and a fixed duration.
                    "charges": c.get("numConsumables"), "duration": c.get("workTime", c.get("maxCapacity")),
                    "cooldown": c["reloadTime"]}
            if "distShip" in logic:
                item["range_km"] = round(logic["distShip"] * BW / 1000, 2)
            for k in ("radius", "lifeTime", "regenerationHPSpeed", "boostCoeff", "speedLimit"):
                if k in logic:
                    item[k] = logic[k]
            out["consumables"].append(item)
    if choices:
        out["module_choices"] = choices
    return out


def main(src, dst):
    gp = pickle.load(open(src, "rb")) if src.endswith(".pkl") else json.load(open(src))
    rows, failed = {}, []
    for v in gp.values():
        if not isinstance(v, dict) or v.get("typeinfo", {}).get("type") != "Ship":
            continue
        if v["typeinfo"]["species"] not in SPECIES or v.get("level", 0) < MIN_TIER:
            continue
        try:
            rec = extract(v, gp)
        except (KeyError, IndexError, TypeError, ZeroDivisionError) as exc:
            failed.append(f"{v['name']}: {exc!r}")
            continue
        if rec:
            rows[str(rec["id"])] = rec
        else:
            failed.append(f"{v['name']}: no _Hull module")
    json.dump(rows, open(dst, "w"))
    by_type = Counter(r["type"] for r in rows.values())
    print(f"{len(rows)} ships written:", ", ".join(f"{t} {by_type[t]}" for t in SPECIES),
          f"| {len(failed)} failed", file=sys.stderr)
    for f in failed:
        print("  ", f, file=sys.stderr)
    multi = [r for r in rows.values() if r.get("module_choices")]
    print(f"{len(multi)} ships with more than one leaf module", file=sys.stderr)
    for r in multi:
        print("  ", r["name"], r["module_choices"], file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
