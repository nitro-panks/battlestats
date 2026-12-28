#!/usr/bin/env python3
"""Ship registry: one record per ship with its hull, armament, consumables and playstyle.

Two subcommands, stdlib only.

    build   Join the production ship catalog to a wowsunpack GameParams dump and to the
            playstyle briefs, and write docs/reference/ship-registry.json.
    show    Print registry records as a compact text card (or JSON) for quick lookup.

Examples:
    python3 scripts/ship_registry.py show tallinn
    python3 scripts/ship_registry.py show --tier 8 --nation ussr --type Cruiser
    python3 scripts/ship_registry.py show --has rls --tier 10 --brief
    python3 scripts/ship_registry.py build --gameparams ~/wows-briefs/gameparams/gp.json \
        --catalog ~/wows-briefs/data/catalog.json --briefs ~/wows-briefs/site/ships.json --game-build 13699633

Inputs, conventions and the refresh procedure: agents/knowledge/wows-ship-registry.md.
Characteristics are BASE values for the top hull and top modules: no upgrades, captain skills or camouflage.
"""
import argparse
import collections
import datetime
import json
import pathlib
import re
import sys
import unicodedata

REPO = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_REGISTRY = REPO / 'docs/reference/ship-registry.json'
UNIT_KM = 0.03  # GameParams distances for consumables and torpedoes are in units of 30 m
RUDDER_DISPLAY_DIVISOR = 1.305  # the port shows rudderTime / 1.305

CONSUMABLE_LABEL = {
    'crashCrew': 'Damage Control Party', 'regenCrew': 'Repair Party', 'sonar': 'Hydroacoustic Search',
    'rls': 'Surveillance Radar', 'smokeGenerator': 'Smoke Generator', 'speedBoosters': 'Engine Boost',
    'airDefenseDisp': 'Defensive AA Fire', 'scout': 'Spotting Aircraft', 'fighter': 'Fighter',
    'torpedoReloader': 'Torpedo Reload Booster', 'artilleryBoosters': 'Main Battery Reload Booster',
    'submarineLocator': 'Submarine Surveillance', 'hydrophone': 'Hydrophone', 'fastRudders': 'Enhanced Rudder Gears',
    'subsEnergyFreeze': 'Reserve Battery Unit',
}
SHELL_LABEL = {'HE': 'HE', 'AP': 'AP', 'CS': 'SAP'}
SQUADRON_LABEL = collections.OrderedDict([
    ('_Fighter', 'attack aircraft'), ('_TorpedoBomber', 'torpedo bombers'),
    ('_DiveBomber', 'bombers'), ('_SkipBomber', 'skip bombers'),
])


def fold(s):
    s = unicodedata.normalize('NFKD', str(s).replace('\u00a0', ' '))
    return ' '.join(s.encode('ascii', 'ignore').decode().lower().replace('-', ' ').split())


def r(v, nd=2):
    return None if v is None else round(float(v), nd)


def pretty_key(name):
    """PCY020_RLSSearchPremium -> 'RLS Search'. Used when a consumable type has no known label."""
    core = re.sub(r'^PCY\d+_', '', name)
    core = re.sub(r'(Premium|Super)$', '', core)
    return re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', core).replace('_', ' ').strip()


# --------------------------------------------------------------------------- build

def top_modules(upgrade_info):
    """ucType -> the module at the end of its upgrade chain (the one nothing else lists as `prev`)."""
    by_type = collections.defaultdict(dict)
    for key, mod in upgrade_info.items():
        if isinstance(mod, dict) and 'ucType' in mod:
            by_type[mod['ucType']][key] = mod
    top = {}
    for uc, mods in by_type.items():
        prevs = {m.get('prev') for m in mods.values()}
        ends = sorted(k for k in mods if k not in prevs) or sorted(mods)
        top[uc] = mods[ends[-1]]
    return top


def pick(ship, hull_names, module, comp_key):
    """Resolve one component: the hull's candidates, narrowed by the top standalone module when both exist."""
    names = list(hull_names or [])
    if module:
        wanted = module.get('components', {}).get(comp_key) or []
        narrowed = [n for n in names if n in wanted] if names else list(wanted)
        names = narrowed or names
    names = [n for n in names if isinstance(ship.get(n), dict)]
    return ship[sorted(names)[-1]] if names else None


def mounts(component):
    return [v for v in component.values() if isinstance(v, dict) and 'ammoList' in v and 'numBarrels' in v]


def layout(guns):
    """Mount counts rendered as '4x3' or '2x3 + 2x2' (mounts x barrels)."""
    c = collections.Counter(int(g['numBarrels']) for g in guns)
    return ' + '.join(f'{n}x{b}' for b, n in sorted(c.items(), reverse=True))


def shell(gp, name):
    a = gp.get(name) or {}
    t = a.get('ammoType')
    out = {'type': SHELL_LABEL.get(t, t), 'damage': int(a.get('alphaDamage') or 0), 'velocity_ms': int(a.get('bulletSpeed') or 0)}
    if t == 'HE':
        out['fire_chance_pct'] = r((a.get('burnProb') or 0) * 100, 1)
        out['pen_mm'] = int(a.get('alphaPiercingHE') or 0)
    elif t == 'CS':
        out['pen_mm'] = int(a.get('alphaPiercingCS') or 0)
    return out


def main_battery(gp, art, fire_control):
    guns = mounts(art)
    if not guns:
        return None
    g = max(guns, key=lambda x: x['barrelDiameter'])
    same = [x for x in guns if x['barrelDiameter'] == g['barrelDiameter']]
    coef = (fire_control or {}).get('maxDistCoef') or 1.0
    spin = (g.get('rotationSpeed') or [0])[0]
    return {
        'caliber_mm': int(round(g['barrelDiameter'] * 1000)),
        'layout': layout(same),
        'barrels': int(sum(x['numBarrels'] for x in same)),
        'reload_s': r(g['shotDelay']),
        'range_km': r(art.get('maxDist', 0) * coef / 1000),
        'turret_180_s': r(180 / spin, 1) if spin else None,
        'sigma': r(art.get('sigmaCount')),
        'shells': [shell(gp, a) for a in g['ammoList']],
    }


def secondaries(gp, atba):
    guns = mounts(atba)
    if not guns:
        return None
    groups = collections.Counter()
    for g in guns:
        ammo = gp.get(g['ammoList'][0]) or {}
        t = ammo.get('ammoType')
        groups[(int(round(g['barrelDiameter'] * 1000)), int(g['numBarrels']), SHELL_LABEL.get(t, t), r(g['shotDelay']))] += 1
    return {
        'range_km': r(atba.get('maxDist', 0) / 1000),
        'guns': [f'{n}x{b} {cal} mm {t}, {rl:g} s' for (cal, b, t, rl), n in sorted(groups.items(), reverse=True)],
    }


def torpedo_components(ship, upgrade_info, hull_names):
    """Every torpedo module the top hull can mount, stock first. Alternatives are real choices (Shimakaze has three)."""
    mods = {k: m for k, m in upgrade_info.items() if isinstance(m, dict) and m.get('ucType') == '_Torpedoes'}
    ordered, placed = [], set()
    while len(ordered) < len(mods):
        ready = sorted(k for k, m in mods.items() if k not in placed and (m.get('prev') or '') not in set(mods) - placed)
        ready = ready or sorted(k for k in mods if k not in placed)
        ordered.append(ready[0])
        placed.add(ready[0])
    names = []
    for k in ordered:
        for n in mods[k].get('components', {}).get('torpedoes') or []:
            if n not in names and (not hull_names or n in hull_names):
                names.append(n)
    names = names or sorted(hull_names or [])
    return [ship[n] for n in names if isinstance(ship.get(n), dict)]


def torpedoes(gp, components):
    """Launcher layout from the top module; one option per torpedo type across all mountable modules."""
    components = [c for c in components if mounts(c)]
    if not components:
        return None
    seen, options = [], []
    for comp in components:
        tubes = mounts(comp)
        for t in tubes:
            for name in t['ammoList']:
                if name in seen:
                    continue
                seen.append(name)
                a = gp.get(name) or {}
                opt = {'range_km': r(a.get('maxDist', 0) * UNIT_KM), 'speed_kn': int(a.get('speed') or 0),
                       # port figure: a third of the alpha strike plus the splash component
                       'damage': int(round((a.get('alphaDamage') or 0) / 3 + (a.get('damage') or 0))),
                       'detect_km': r(a.get('visibilityFactor')), 'reload_s': r(max(x['shotDelay'] for x in tubes))}
                if a.get('isDeepWater'):
                    opt['deep_water'] = True
                options.append(opt)
    tubes = mounts(components[-1])
    return {'launchers': layout(tubes), 'tubes': int(sum(t['numBarrels'] for t in tubes)), 'options': options}


def consumables(gp, ship):
    slots = []
    for slot in sorted((ship.get('ShipAbilities') or {}).values(), key=lambda s: s.get('slot', 0)):
        options = []
        for name, variant in slot.get('abils') or []:
            c = (gp.get(name) or {}).get(variant) or {}
            t, lg = c.get('consumableType'), c.get('logic') or {}
            o = {'type': t, 'name': CONSUMABLE_LABEL.get(t) or pretty_key(name), 'key': name,
                 'charges': c.get('numConsumables'), 'active_s': r(c.get('workTime')), 'cooldown_s': r(c.get('reloadTime'))}
            if t in ('sonar', 'rls', 'submarineLocator'):
                o['range_km'] = r(lg.get('distShip', 0) * UNIT_KM)
            if t == 'sonar':
                o['torpedo_range_km'] = r(lg.get('distTorpedo', 0) * UNIT_KM)
            elif t == 'smokeGenerator':
                o['cloud_s'] = r(lg.get('lifeTime'))
                if lg.get('speedLimit', 0) > 50:
                    o['works_at_full_speed'] = True
            elif t == 'speedBoosters':
                o['boost_pct'] = r((lg.get('boostCoeff') or 0) * 100, 1)
            elif t == 'regenCrew':
                o['hp_pct_per_s'] = r((lg.get('regenerationHPSpeed') or 0) * 100, 2)
            elif t == 'artilleryBoosters':
                o['reload_coeff'] = r(lg.get('boostCoeff'))
            elif t == 'torpedoReloader':
                o['torpedo_reload_s'] = r(lg.get('torpedoReloadTime'))
            elif t == 'scout':
                o['range_coeff'] = r(lg.get('artilleryDistCoeff'))
            elif t == 'hydrophone':
                o['range_km'] = r(lg.get('hydrophoneWaveRadius', 0) / 1000)
            options.append(o)
        if options:
            slots.append({'slot': slot.get('slot'), 'options': options})
    return slots


def game_record(gp, ship):
    top = top_modules(ship.get('ShipUpgradeInfo') or {})
    comps = (top.get('_Hull') or {}).get('components') or {}
    hull = pick(ship, comps.get('hull'), None, 'hull')
    rec = {'index': ship.get('index'), 'group': ship.get('group'), 'archetype': ship.get('archetype') or None,
           'paper_ship': bool(ship.get('isPaperShip')), 'origin_key': ship.get('originShipName') or None}
    if hull:
        engine = pick(ship, None, top.get('_Engine'), 'engine') or {}
        rec['hull'] = {
            'hp': int(hull.get('health') or 0),
            'speed_kn': r((hull.get('maxSpeed') or 0) * (1 + (engine.get('speedCoef') or 0)), 2),
            'turning_radius_m': int(hull.get('turningRadius') or 0),
            'rudder_shift_s': r((hull.get('rudderTime') or 0) / RUDDER_DISPLAY_DIVISOR, 1),
            'concealment_sea_km': r(hull.get('visibilityFactor')),
            'concealment_air_km': r(hull.get('visibilityFactorByPlane')),
            'concealment_firing_in_smoke_km': r(hull.get('visibilityCoefGKInSmoke')),
        }
    fc = pick(ship, None, top.get('_Suo'), 'fireControl')
    art = pick(ship, comps.get('artillery'), top.get('_Artillery'), 'artillery')
    rec['main_battery'] = main_battery(gp, art, fc) if art else None
    atba = pick(ship, comps.get('atba'), None, 'atba')
    rec['secondaries'] = secondaries(gp, atba) if atba else None
    rec['torpedoes'] = torpedoes(gp, torpedo_components(ship, ship.get('ShipUpgradeInfo') or {}, comps.get('torpedoes')))
    squads = [label for uc, label in SQUADRON_LABEL.items() if uc in top]
    if squads:
        rec['aircraft'] = squads
    rec['consumables'] = consumables(gp, ship)
    return rec


def playstyle(brief):
    if not brief or brief.get('g') in (None, 'none'):
        return None
    out = {'source': brief['g'], 'role': brief.get('role'), 'range': brief.get('rg'), 'positioning': brief.get('pos'),
           'targets': brief.get('tg'), 'avoid': brief.get('av'), 'tips': brief.get('tips') or [],
           'tags': brief.get('tags') or [], 'guide_heading': brief.get('hd'), 'guide_pages': brief.get('pg')}
    if brief.get('q') == 'thin':
        out['thin'] = True  # the guide gave mostly build notes; the playstyle is inferred from them
    return {k: v for k, v in out.items() if v not in (None, [], '')}


SOURCE_RANK = {'ship': 3, 'line': 2, 'general': 1}


def brief_caveats(s):
    """Where a brief contradicts the ship's own game data, say so. The game data is the authority.

    Line-level briefs describe a whole tech-tree branch, and inherited ones describe a sister hull, so a
    mismatch is expected there now and then; it is recorded instead of silently carried.
    """
    p = s.get('playstyle')
    if not p or not s.get('game_data', True):
        return []
    text = ' '.join([p.get('role') or '', p.get('positioning') or '', p.get('targets') or ''])
    carried = {o['type'] for slot in s.get('consumables') or [] for o in slot['options']}
    shells = {x['type'] for x in (s.get('main_battery') or {}).get('shells') or []}
    out = []
    if s.get('main_battery') and 'HE' not in shells and (re.search(r'\bHE\b', text) or 'he-spam' in (p.get('tags') or [])):
        out.append('brief mentions HE; this ship carries ' + '/'.join(sorted(shells)) + ' only')
    if 'rls' not in carried and (re.search(r'\bradar\b', p.get('role') or '', re.I)
                                 or re.search(r'\b(with|your|own|its|her|use|using) (the )?radar\b|\bradar plus\b', text, re.I)):
        out.append('brief mentions radar; none is fitted')
    if 'smokeGenerator' not in carried and re.search(r'\b(your|lay|own) smoke\b', text, re.I):
        out.append('brief mentions own smoke; none is fitted')
    return out


def build(args):
    gp = json.load(open(args.gameparams))
    catalog = [c for c in json.load(open(args.catalog)) if c.get('name') and c.get('tier')]
    axes = {}
    if args.axes:  # the stat lab's computed labels: agents/runbooks/runbook-ship-stat-lab-2026-12-24.md
        for block in json.load(open(args.axes))['types'].values():
            for row in block['rows']:
                axes[row['ship_id']] = {'hull_class': row.get('hull'), 'primary': row.get('primary'), 'secondary': row.get('secondary'),
                                        'tags': row.get('tags') or [], 'percentiles': row.get('pct') or {}}
    briefs = {}
    if args.briefs:
        for b in json.load(open(args.briefs)):
            briefs[(fold(b['n']), b['t'], b['ty'], b['na'])] = b

    by_id, by_key = {}, {}
    for key, s in gp.items():
        if isinstance(s, dict) and (s.get('typeinfo') or {}).get('type') == 'Ship' and 'id' in s:
            by_id[s['id']] = s
            by_key[key] = s
    name_of = {c['ship_id']: c['name'].replace('\u00a0', ' ') for c in catalog}

    ships, missing = [], []
    for c in catalog:
        name = name_of[c['ship_id']]
        rec = {'ship_id': c['ship_id'], 'name': name, 'tier': c['tier'], 'nation': c['nation'], 'type': c['ship_type'],
               'is_premium': bool(c['is_premium']), 'shiptool_code': c.get('shiptool_code') or None}
        src = by_id.get(c['ship_id'])
        if src:
            rec.update(game_record(gp, src))
        else:
            missing.append(name)
            rec['game_data'] = False
        rec['stat_profile'] = axes.get(c['ship_id'])
        rec['playstyle'] = playstyle(briefs.get((fold(name), c['tier'], c['ship_type'], c['nation'])))
        ships.append(rec)

    # Clone families. GameParams names the original hull directly (originShipName), which is authoritative.
    by_ship_id = {s['ship_id']: s for s in ships}
    family = collections.defaultdict(list)
    for s in ships:
        origin = by_key.get(s.pop('origin_key', None) or '')
        s['clone_of'] = None
        if origin and origin['id'] in by_ship_id and origin['id'] != s['ship_id']:
            s['clone_of'] = {'ship_id': origin['id'], 'name': name_of[origin['id']], 'index': origin.get('index')}
            family[origin['id']].append(s['ship_id'])
    for origin_id, clone_ids in family.items():
        by_ship_id[origin_id]['clones'] = sorted(name_of[i] for i in clone_ids)
        members = [by_ship_id[origin_id]] + [by_ship_id[i] for i in clone_ids]
        # Family members share one playstyle: the best-grounded brief wins, the original hull breaking ties.
        donor = min(members, key=lambda m: (-SOURCE_RANK.get((m.get('playstyle') or {}).get('source'), 0), m is not members[0]))
        if not donor.get('playstyle'):
            continue
        for m in members:
            if m is not donor and SOURCE_RANK.get((m.get('playstyle') or {}).get('source'), 0) <= SOURCE_RANK[donor['playstyle']['source']]:
                m['playstyle'] = dict(donor['playstyle'], inherited_from=donor['name'])

    for s in ships:
        caveats = brief_caveats(s)
        if caveats:
            s['playstyle']['caveats'] = caveats

    ships.sort(key=lambda s: (s['nation'], s['type'], s['tier'], fold(s['name'])))
    meta = {
        'generated': datetime.date.today().isoformat(),
        'game_build': args.game_build,
        'guide': args.guide,
        'ships': len(ships),
        'with_game_data': len(ships) - len(missing),
        'with_playstyle': sum(1 for s in ships if s['playstyle']),
        'with_stat_profile': sum(1 for s in ships if s['stat_profile']),
        'clones': sum(1 for s in ships if s['clone_of']),
        'playstyle_caveats': sum(1 for s in ships if (s['playstyle'] or {}).get('caveats')),
        'basis': 'Base values, top hull and top modules; no upgrades, captain skills or camouflage.',
    }
    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, 'w') as fh:  # one ship per line, so a patch-day rebuild gives a readable diff
        fh.write('{"meta": ' + json.dumps(meta, ensure_ascii=False) + ',\n"ships": [\n')
        fh.write(',\n'.join(json.dumps(s, ensure_ascii=False, separators=(',', ':')) for s in ships))
        fh.write('\n]}\n')
    print(json.dumps(meta, indent=1))
    print('catalog ships absent from GameParams:', len(missing), missing[:20])
    print('no main battery, torpedoes or aircraft:',
          [s['name'] for s in ships if s.get('game_data', True) and not (s.get('main_battery') or s.get('torpedoes') or s.get('aircraft'))][:20])


# --------------------------------------------------------------------------- show

def card(s, brief=False):
    head = f"{s['name']}  T{s['tier']} {s['nation']} {s['type']}" + ('  premium' if s['is_premium'] else '')
    bits = [x for x in (s.get('index'), s.get('group'), s.get('archetype')) if x]
    lines = [head + (f"  [{', '.join(bits)}]" if bits else '')]
    if s.get('clone_of'):
        lines.append(f"  clone of: {s['clone_of']['name']}")
    if s.get('clones'):
        lines.append(f"  clones: {', '.join(s['clones'])}")
    h, mb, sec, tp = s.get('hull'), s.get('main_battery'), s.get('secondaries'), s.get('torpedoes')
    if h:
        lines.append(f"  hull: {h['hp']} HP, {h['speed_kn']:g} kn, {h['concealment_sea_km']:g} km sea / "
                     f"{h['concealment_air_km']:g} km air detection, rudder {h['rudder_shift_s']:g} s, turn {h['turning_radius_m']} m")
    sp = s.get('stat_profile')
    if sp:
        top = sorted(sp['percentiles'].items(), key=lambda kv: -kv[1])[:3]
        lines.append(f"  stat profile: {sp['hull_class']} hull, primary {sp['primary']}" + (f", secondary {sp['secondary']}" if sp.get('secondary') else '')
                     + (f" | percentiles within class: {', '.join(f'{k} {v}' for k, v in top)}" if top else ''))
    if mb:
        parts = []
        for x in mb['shells']:
            extra = f" ({x['fire_chance_pct']:g}% fire, {x['pen_mm']} mm pen)" if x['type'] == 'HE' else ''
            parts.append(f"{x['type']} {x['damage']}{extra} @ {x['velocity_ms']} m/s")
        lines.append(f"  guns: {mb['layout']} {mb['caliber_mm']} mm, {mb['reload_s']:g} s reload, {mb['range_km']:g} km, sigma {mb['sigma']:g} | {'; '.join(parts)}")
    if sec and not brief:
        lines.append(f"  secondaries: {sec['range_km']:g} km | {'; '.join(sec['guns'])}")
    if tp:
        opts = '; '.join(f"{o['range_km']:g} km, {o['speed_kn']} kn, {o['damage']} dmg, {o['reload_s']:g} s reload"
                         + (' (deep water)' if o.get('deep_water') else '') for o in tp['options'])
        lines.append(f"  torpedoes: {tp['launchers']} | {opts}")
    if s.get('aircraft'):
        lines.append(f"  aircraft: {', '.join(s['aircraft'])}")
    for slot in s.get('consumables') or []:
        parts = []
        for o in slot['options']:
            extra = [f"{o['range_km']:g} km"] if o.get('range_km') else []
            if o.get('works_at_full_speed'):
                extra.append('works at full speed')
            extra.append('unlimited' if o.get('charges') in (-1, None) else f"{o['charges']}x")
            extra.append(f"{o['active_s']:g} s on")
            extra.append(f"{o['cooldown_s']:g} s cd")
            parts.append(f"{o['name']} ({', '.join(extra)})")
        lines.append(f"  slot {slot['slot']}: " + '  OR  '.join(parts))
    p = s.get('playstyle')
    if p:
        src = p['source'] + (f", inherited from {p['inherited_from']}" if p.get('inherited_from') else '') + (', thin' if p.get('thin') else '')
        lines.append(f"  playstyle [{src}]: {p.get('role') or ''}" + (f" | range: {p['range']}" if p.get('range') else ''))
        if not brief:
            for label, key in (('position', 'positioning'), ('targets', 'targets'), ('avoid', 'avoid')):
                if p.get(key):
                    lines.append(f"    {label}: {p[key]}")
            for tip in p.get('tips') or []:
                lines.append(f"    tip: {tip}")
        if p.get('tags'):
            lines.append(f"    tags: {', '.join(p['tags'])}")
        for c in p.get('caveats') or []:
            lines.append(f"    CAVEAT: {c}")
    elif not s.get('game_data', True):
        lines.append('  no game data and no playstyle brief')
    return '\n'.join(lines)


def show(args):
    data = json.load(open(args.registry))
    q = [fold(w) for w in args.query]
    out = []
    for s in data['ships']:
        if args.tier and s['tier'] not in args.tier:
            continue
        if args.nation and s['nation'] != args.nation:
            continue
        if args.type and fold(s['type']) != fold(args.type):
            continue
        if args.has and not all(any(o['type'] == t for sl in s.get('consumables') or [] for o in sl['options']) for t in args.has):
            continue
        hay = fold(s['name'] + ' ' + (s.get('index') or ''))
        if q and not all(w in hay for w in q):
            continue
        out.append(s)
    exact = [s for s in out if q and fold(s['name']) == ' '.join(q)]
    out = exact or out
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        print('\n\n'.join(card(s, args.brief) for s in out))
        m = data['meta']
        print(f"\n{len(out)} ship(s). Registry generated {m['generated']}, game build {m['game_build']}. {m['basis']}", file=sys.stderr)
    return 0 if out else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    b = sub.add_parser('build', help='regenerate the registry from a GameParams dump')
    b.add_argument('--gameparams', required=True, help='wowsunpack game-params JSON (about 390 MB)')
    b.add_argument('--catalog', required=True, help='JSON list of Ship rows: ship_id, name, tier, nation, ship_type, is_premium, shiptool_code')
    b.add_argument('--briefs', help='port-briefing ships.json; supplies the playstyle block')
    b.add_argument('--axes', default=str(REPO / 'client/public/lab/ship_axes.json'),
                   help='stat lab ship_axes.json; supplies the stat_profile block (tiers 5 to 11)')
    b.add_argument('--game-build', type=int, help='game client build number the dump came from')
    b.add_argument('--guide', default='World of Warships captain builds (community guide), update of 2026-11-22')
    b.add_argument('--out', default=str(DEFAULT_REGISTRY))
    b.set_defaults(fn=build)
    s = sub.add_parser('show', help='print matching ships')
    s.add_argument('query', nargs='*', help='words that must all appear in the ship name or index')
    s.add_argument('--tier', type=int, action='append')
    s.add_argument('--nation')
    s.add_argument('--type', help='Destroyer, Cruiser, Battleship, AirCarrier or Submarine')
    s.add_argument('--has', action='append', help='consumable type the ship must carry, e.g. rls, sonar, smokeGenerator')
    s.add_argument('--brief', action='store_true', help='omit secondaries and the long playstyle text')
    s.add_argument('--json', action='store_true')
    s.add_argument('--registry', default=str(DEFAULT_REGISTRY))
    s.set_defaults(fn=show)
    args = ap.parse_args()
    sys.exit(args.fn(args) or 0)


if __name__ == '__main__':
    main()
