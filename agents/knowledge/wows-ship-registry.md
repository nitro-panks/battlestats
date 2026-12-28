# Ship Registry: Per-Ship Details, Consumables and Playstyle

_Last verified: 2026-12-28, game build 13699633_

## Why this matters

Questions such as "which T8 Soviet cruisers carry radar", "how do these ships differ" or "is this
hull a clone of another" cannot be answered from the `Ship` table, which holds identity only, and
answering them from recall is unreliable. On 2026-12-28 a recall-based answer gave Tallinn nine
guns (she carries twelve) and missed the Repair Party on five of eight hulls. The registry replaces
recall with a lookup.

## Current conclusion

One file, one record per ship, with a lookup command:

```bash
python3 scripts/ship_registry.py show tallinn                              # one ship
python3 scripts/ship_registry.py show --tier 8 --nation ussr --type Cruiser
python3 scripts/ship_registry.py show --has rls --tier 10 --brief          # every T10 radar ship
python3 scripts/ship_registry.py show kutuzov --json                       # the raw record
```

| Piece | Path |
|---|---|
| Registry (1,035 ships, one per line) | `docs/reference/ship-registry.json` |
| Builder and lookup | `scripts/ship_registry.py` |
| Community guide, source of the playstyle text (gitignored, main checkout only) | `docs/reference/wows-community-captain-builds.pdf` |

`--has` takes GameParams consumable types: `rls` (radar), `sonar` (hydro), `smokeGenerator`,
`regenCrew` (Repair Party), `speedBoosters`, `artilleryBoosters`, `torpedoReloader`. It also takes
two mechanics: `combatInstructions` and `gunMode`.

### What each record holds, and its authority

| Block | Content | Authority |
|---|---|---|
| identity | `ship_id`, name, tier, nation, type, `is_premium`, `shiptool_code` | production `Ship` table |
| `index`, `group`, `archetype`, `paper_ship` | WG's own classification | GameParams |
| `clone_of`, `clones` | the original hull and its copies | GameParams `originShipName` |
| `hull` | HP, speed, rudder, turning circle, three concealment figures | GameParams, top hull |
| `main_battery` | caliber, mount layout, reload, range, sigma, every shell type | GameParams, top modules |
| `main_battery.alt_mode` | the alternate fire mode: salvos per burst, interval, reload, range, its own shells (36 ships) | GameParams `SwitchableModeArtilleryModule` |
| `combat_instructions` | what the charged boost does, for how long, and what charges it (41 ships) | GameParams `RageMode` |
| `secondaries`, `torpedoes`, `aircraft` | ranges, layouts, every mountable torpedo type | GameParams |
| `consumables` | every slot and every option in it, with charges, duration, cooldown, range | GameParams |
| `stat_profile` | hull class, primary and secondary mode, percentiles (tiers 5 to 11) | stat lab, `client/public/lab/ship_axes.json` |
| `playstyle` | role, range band, positioning, targets, what to avoid, tips, tags | community guide, condensed |

**The game data outranks the playstyle text.** `playstyle.source` says how well grounded a brief is:
`ship` (the guide has an entry for this ship), `line` (the entry covers a whole tech-tree branch),
`general` (written from general knowledge, not from the guide). `inherited_from` marks a brief
copied from a sister hull. Where a brief contradicts the ship's own data, the record carries
`playstyle.caveats`; 28 ships do, for example Mikhail Kutuzov, whose line-level brief speaks of
radar she does not carry.

## Conventions

- **Base values, top configuration.** Top hull and the leaf of each module chain; no upgrades,
  captain skills, signals or camouflage. In-port figures with a full build will differ.
- **Options in one slot are alternatives.** A ship with radar and hydro in the same slot fits one.
- **Clones are not always identical.** `clone_of` follows WG's `originShipName`. Rental copies in
  the `demoWithoutStatsPrem` group can differ: Bagration reloads in 11 s against Pyotr Bagration's
  9.7 s. Read the clone's own record.
- **Torpedo damage** is the in-port figure (a third of the alpha strike plus splash).
  **Rudder shift** is `rudderTime / 1.305`. Consumable and torpedo ranges are stored by the game in
  units of 30 m.
- **Base figures can hide a ship's real output.** A ship built around combat instructions or a
  burst mode looks weak on base reload alone. Comandante Aguirre reloads in 18.5 s at rest and
  5.55 s for the 20 s her instructions run; Almirante Grau goes from 7 s to 2.38 s for 30 s after
  50 s undetected. Read `combat_instructions` and `alt_mode` before judging firepower. The
  `stat_profile` percentiles do not include either mechanic.
- **The combat-instructions meter runs 0 to 100.** `charge[].gain_pct` is percent of the meter.
- **No player data.** The port-briefing source file carries one account's battle record; the
  builder drops those fields.

## Evidence

- All 1,035 catalog ships with a tier joined to GameParams on `ship_id == id`; none missing.
- Cross-checked against the stat lab's shiptool-validated extractor
  (`scripts/explore/extract_gameparams_ships.py`) on the 910 shared ships: HP, speed, rudder shift,
  concealment, caliber, barrel count, reload, range, radar range, hydro range and torpedo presence
  all agree.
- The combat-instructions reading agrees with the guide for Comandante Aguirre: reload cut by 70%
  for 20 s, 0.4% of the meter per 1,000 potential damage.
- Clone resolution agrees with the guide's "List of Ship Clones" for the pairs checked
  (Dmitry Pozharsky and Kiberpankov, Lazo and Lazo B) and identified the catalog entry "Bagration"
  (`PRSC548`) as a rental copy of Pyotr Bagration.

## Rebuild (after a game patch, or when the guide changes)

The inputs live outside the repository. `OUT` is any directory outside it.

```bash
wowsunpack -g <game dir> game-params $OUT/gp.json            # about 7 s, 390 MB
ssh root@battlestats.online 'cd /opt/battlestats-server/current/server && \
  /opt/battlestats-server/venv/bin/python manage.py shell -c "
import json; from warships.models import Ship
print(json.dumps(list(Ship.objects.values(\"ship_id\",\"name\",\"nation\",\"ship_type\",\"tier\",\"is_premium\",\"shiptool_code\"))))"' \
  | tail -1 > $OUT/catalog.json
python3 scripts/ship_registry.py build --gameparams $OUT/gp.json --catalog $OUT/catalog.json \
    --briefs ~/wows-briefs/site/ships.json --game-build <build number under <game dir>/bin>
```

The build prints the counts it wrote, the catalog ships absent from GameParams, and the number of
caveats. `--briefs` is optional; without it the playstyle block is empty and everything else
still builds. The briefs themselves are regenerated in `~/wows-briefs` (see its README) only when
the guide changes. `--axes` defaults to the stat lab file in this repository.

## Implications for this repo

- Not a runtime dependency. Nothing in Django, Celery or the client reads the registry; it is a
  reference for agents and the operator.
- It overlaps the unimplemented product design in
  `agents/work-items/gameparams-client-extract-2026-08-28.md`, which would put characteristics on
  `/ship/[shipSlug]` through a committed artifact and an import command. If that ships, the
  registry's game-data blocks should be read from its artifact instead of extracted a second time.
- Two extractors now read GameParams: this one (all tiers, full consumable slots, clones) and the
  stat lab's (tiers 5 to 11, scoring inputs). They agree today; the cross-check above is the test
  to repeat after a patch.

## Open questions / next checks

- 69 ships have no playstyle brief. 46 of them are tier 8 to 10, and 36 sit in the
  `demoWithoutStats` and `demoWithoutStatsPrem` groups (test and rental hulls); the rest are
  starter ships and recent releases the guide does not yet cover (Hector, Metz, Hotaka).
- The label "Auxiliary Torpedo Armament Booster" is derived from the GameParams key
  (`PCY087_AuxiliaryTorpedoArmamentBooster`); the in-game display name was not confirmed.
- A charge source labelled "main battery hit" on a ship with no main battery (the submarine
  Pietro Micca) is the game's own trigger name, `main_gun_hit`; which ribbons it counts there was
  not resolved.
- Airstrikes (`*_AirSupport`) are not recorded.
- Carrier records list squadron types only, with no aircraft statistics.
- Armor, firing arcs and AA are not covered.
