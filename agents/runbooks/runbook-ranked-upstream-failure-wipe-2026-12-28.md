# Runbook: A Failed WG Ranked Fetch Erased Stored Ranked History

_Created: 2026-12-28_
_Context: A player with 23 ranked seasons reported that the Ranked tab on their own profile was not lit. `Player.ranked_json` was `[]` while per-ship ranked data for the same account was present._
_Status: **Fixed in v5.13.16.** Repair of already-erased rows: see "Repair" below._

## Symptom

The Ranked tab, the ranked heatmap and the Ranked Enjoyer icon disappear for a player who has
ranked battles. `GET /api/fetch/ranked_data/<player_id>` returns `[]`. The condition clears by
itself on a later refresh, then can recur; nothing alerts.

## Root cause

`seasons/accountinfo/` failed upstream, and both ranked writers read the failure as "this account
has no ranked data".

1. The WG client returns `None` for every failure: a timeout, an HTTP error, or an error payload
   such as `504 SOURCE_NOT_AVAILABLE`.
2. `_fetch_ranked_account_info` collapsed `None` into `{}`: the same value it returns for an
   account with no ranked record.
3. `update_ranked_data` then took its "no rank_info" branch: it wrote `ranked_json = []`, zeroed
   `ranked_total_battles`, cleared `ranked_last_season_id`, and stamped `ranked_updated_at` as
   fresh. The fresh stamp suppressed the on-visit retry for an hour
   (`PLAYER_RANKED_DATA_STALE_AFTER`, code constant in `server/warships/data.py`).
4. The enrichment path had the same defect in two places: a transient bulk rank error set
   `bulk_rank_data = {}` ("proceeding without rank"), and `_process_player_ranked_data` then wrote
   `[]` for every player in the chunk of up to 100.

### Evidence (production journal, 2026-12-28 UTC)

```
21:13:02 Updated ranked data for lil_boots: 23 seasons
21:13:35 Error in response for endpoint 'seasons/accountinfo/': {... 'code': 504, 'message': 'SOURCE_NOT_AVAILABLE' ...}
21:13:35 No ranked data for lil_boots
```

The same worker erased three more players in the following 200 ms. A direct fetch eight minutes
later returned all 32 season keys, and the unchanged aggregation produced 23 seasons from them: the
aggregation was never at fault.

Failed `seasons/accountinfo/` calls per day, counted from the production journal:

| Day (UTC) | Failed calls |
|---|---|
| 2026-12-24 | 510 |
| 2026-12-25 | 1,554 |
| 2026-12-26 | 1,093 |
| 2026-12-27 | 2,169 |
| 2026-12-28 | 1,214 |

Each failure on the single-player path erased one player's ranked summary. The journal does not
reach back before 2026-12-24, so the onset is not established; the defect itself is as old as the
"no rank_info" branch.

## Fix

An upstream failure and an empty account are now different values, end to end.

| Layer | Change |
|---|---|
| `server/warships/api/players.py` `_fetch_ranked_account_info` | Returns `None` on failure, `{}` only when WG answered and the account has no ranked record. |
| `server/warships/data.py` `update_ranked_data` | On `None`: logs a warning and returns. No column is written, and `ranked_updated_at` is not stamped, so the next visit retries. |
| `server/warships/management/commands/enrich_player_data.py` | `RANK_FETCH_FAILED` sentinel. A transient bulk rank error, a failed per-player fallback, and a failed single fetch all carry it; `_enrich_player_from_bulk` then skips the ranked write and builds the explorer summary from the stored rows. |

Tests: `server/warships/tests/test_ranked_upstream_failure_preserves_history.py` (9 tests; 5 failed
before the fix).

## Repair

A fix stops new erasures; it does not restore rows already erased. An erased row heals when its
next ranked refresh lands on a healthy upstream: on a profile visit once the row is an hour old, or
on the clan-roster hydration and enrichment cycles. No bulk backfill was run, and the number of
rows still erased is not known: the one count attempted (explorer summaries with ranked seasons
joined to an empty `ranked_json`) hit its own 25-second statement timeout. To repair one player
by hand:

```bash
cd /opt/battlestats-server/current/server
/opt/battlestats-server/venv/bin/python manage.py shell -c \
  "from warships.data import update_ranked_data; update_ranked_data(<player_id>, realm='<realm>')"
```

## Validation (2026-12-28, release `20261228163023`)

- The reporting account was refreshed by hand: 23 seasons, 861 battles, last season 1032; the
  public `ranked_data` endpoint returns the same 23 rows.
- 16 seconds after the deploy, a real upstream failure took the new path:
  `Ranked fetch failed for <name> (<id>) [na]: keeping stored ranked data`.
- Backend suite: 1,421 passed, 2 skipped.

## Reading the logs afterwards

- `Ranked fetch failed for <name> (<id>) [<realm>]: keeping stored ranked data` is the fix working.
- `No ranked data for <name>` now means WG answered and the account is empty. A burst of these
  lines beside `seasons/accountinfo/` errors would mean the defect has returned.

## Not addressed

- `seasons/shipstats/` failing during a ranked refresh still drops `top_ship_name` for that write.
  The season rows survive, so the tab stays lit.
- Audited and already correct: achievements (`None` is handled) and player clan-battle seasons
  (failure is cached briefly, not persisted).

## Follow-up (v5.13.17): account-level battle counts are short for some early seasons

Found while validating the repair: the restored summary read 861 battles, the per-ship ranked data
1,028. Per season, the two sources agree exactly on 28 of 32 and differ on 4 (seasons 1001, 1002,
1003, 1006), all in the account-level record's disfavour. For season 1002, `seasons/accountinfo/`
reports sprints with 12, 12 and 9 victories and 0 battles, plus one sprint with 4 battles;
`seasons/shipstats/` reports 80 battles and 42 wins. The per-ship source matches the game client.

- `_aggregate_ranked_seasons` now takes `ship_totals_by_season` and uses the per-ship battles and
  wins for a season **only when the per-ship battle total is higher**. A partial per-ship payload
  therefore cannot shrink a season.
- When `seasons/shipstats/` returns nothing, `_carry_forward_ranked_totals` keeps each season's
  stored totals where they are higher, so the summary does not flap between the two figures.
- Sprint rows inside a reconciled season are unchanged and no longer sum to the season total.
- Stored rows change only when a player is next refreshed; there was no backfill.

Tests: `server/warships/tests/test_ranked_ship_totals_reconcile.py`.

## Follow-up (v5.13.18): efficiency badges had the same defect

The same account's efficiency data was dark. At 2026-12-28 02:17:20 UTC `ships/badges/` answered
`504 SOURCE_NOT_AVAILABLE`; `_fetch_efficiency_badges_for_player` returned `[]`, and
`update_player_efficiency_data` stored it and stamped it fresh, which held the empty list for
24 hours (`PLAYER_EFFICIENCY_STALE_AFTER`, code constant). A live fetch the same evening returned
79 badge rows. Failed `ships/badges/` calls per day in the journal: 867 (12-26), 1,724 (12-27),
745 (12-28).

The fetch now returns `None` on failure and `[]` only for an account without badges; on `None` the
writer keeps the stored badges and does not stamp. Log line:
`Efficiency badge fetch failed for <name> (<id>) [<realm>]: keeping stored badges`.

Tests: `server/warships/tests/test_efficiency_upstream_failure_preserves_badges.py`.

## Follow-up (v5.13.19): the plain ship-stats fetch had the same defect

An earlier revision of this runbook said `update_battle_data` stores an empty battle list on a
transient failure. **That was wrong**: it calls `_fetch_ship_stats_for_player_with_hidden`, which
returns `None` on failure, and the writer returns without writing. Its "recording empty
battles_json" branch runs only for a completed fetch with no ships.

The gap was in the older `_fetch_ship_stats_for_player`, which returned `{}` for a failed request
and for an account absent from the response alike. Consumers read `{}` as confirmed-empty:

| Caller | Effect of a failed fetch before the fix |
|---|---|
| `_per_player_ship_fallback` (poison-batch fallback) | `{}` passed on as a ships payload; enrichment wrote `battles_json = []` and `ENRICHMENT_EMPTY` |
| `_enrich_player_parallel` (`enrich_player_on_view_task`) | the same |
| `record_observation_and_diff`, `record_ranked_observation_and_diff` | `{}` coerced to `[]` and recorded as an observation with no ships |

The fetch now raises `ShipStatsFetchFailed` on a failed request. All five callers already wrapped
the call in `try/except` and treat an exception as transient ("SKIP", `wg-fetch-failed-or-hidden`,
task `status: error`), so no caller changed. Side effect: the observation poll logs a traceback per
failed fetch, where it previously logged nothing.

**Exception (v5.13.20): `INVALID_ACCOUNT_ID` still returns `{}`.** It is WG's definitive answer
for a deleted account, and the poison-batch fallback relies on it resolving to "no ships" so the
ID is marked `ENRICHMENT_EMPTY` and leaves the candidate queue. v5.13.19 raised on it too, which
would have re-selected every poison ID on every pass; that was live for about 25 minutes.

Measured after the v5.13.19 deploy: 58 `Per-player ship fallback failed` lines in the first six
minutes, every one preceded by `504 SOURCE_NOT_AVAILABLE`, against 0 such lines in the hour
before the deploy. Each of those was previously stored as an empty account.

Tests: `server/warships/tests/test_ship_stats_upstream_failure.py`.
