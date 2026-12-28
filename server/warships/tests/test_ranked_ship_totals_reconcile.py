"""WG's account-level ranked record lost battle counts for some early seasons.

Measured 2026-12-28 on one NA account: ``seasons/accountinfo/`` reports season
1002 as sprints with 12, 12 and 9 victories but 0 battles, plus one sprint with
4 battles; ``seasons/shipstats/`` reports 80 battles and 42 wins for the same
season. Across 32 seasons the two sources agree exactly on 28 and the per-ship
source is higher on 4 (861 vs 1,028 battles). The per-ship source matches the
game client, so a season whose per-ship battle total exceeds its account-level
total takes battles and wins from the per-ship data.
"""

from datetime import datetime
from unittest.mock import patch

from django.test import TestCase

from warships.data import (
    _aggregate_ranked_seasons,
    _build_ranked_ship_totals_by_season,
    update_ranked_data,
)
from warships.models import Player

PID = 1031615890


def _league(battles, victories):
    return {'3': {'battles': battles, 'victories': victories, 'rank': 5,
                  'best_rank_in_sprint': 5}}


# Season 1002 as WG reports it: victories without battles, then 4 battles.
RANK_INFO = {
    '1002': {'1': _league(0, 12), '2': _league(0, 12), '4': _league(4, 0)},
    '1032': {'3': _league(16, 9)},
}


def _ship(ship_id, seasons):
    return {'ship_id': ship_id, 'seasons': seasons}


def _solo(battles, wins):
    return {'rank_solo': {'battles': battles, 'wins': wins},
            'rank_div2': None, 'rank_div3': None}


SHIP_ROWS = [
    _ship(1, {'1002': {'-1': _solo(50, 30)}, '1032': {'0': _solo(10, 6)}}),
    _ship(2, {'1002': {'-1': _solo(30, 12)}, '1032': {'0': _solo(6, 3)}}),
]


class ShipTotalsTests(TestCase):
    def test_sums_battles_and_wins_across_ships_and_sprints(self):
        totals = _build_ranked_ship_totals_by_season(SHIP_ROWS, [1002, 1032])
        self.assertEqual(totals, {1002: (80, 42), 1032: (16, 9)})

    def test_reads_the_flat_shape_too(self):
        rows = [_ship(1, {'1002': {'battles': 7, 'wins': 4}})]
        self.assertEqual(
            _build_ranked_ship_totals_by_season(rows, [1002]), {1002: (7, 4)})

    def test_non_list_input_is_empty(self):
        self.assertEqual(_build_ranked_ship_totals_by_season(None, [1002]), {})


class AggregateReconcileTests(TestCase):
    def _by_season(self, ship_totals):
        rows = _aggregate_ranked_seasons(
            RANK_INFO, {}, ship_totals_by_season=ship_totals)
        return {row['season_id']: row for row in rows}

    def test_short_season_takes_per_ship_totals(self):
        row = self._by_season({1002: (80, 42), 1032: (16, 9)})[1002]
        self.assertEqual(row['total_battles'], 80)
        self.assertEqual(row['total_wins'], 42)
        self.assertEqual(row['win_rate'], 0.525)

    def test_agreeing_season_is_unchanged(self):
        row = self._by_season({1002: (80, 42), 1032: (16, 9)})[1032]
        self.assertEqual((row['total_battles'], row['total_wins']), (16, 9))

    def test_account_level_wins_when_per_ship_is_lower(self):
        # A partial per-ship payload must never shrink a season.
        row = self._by_season({1032: (5, 5)})[1032]
        self.assertEqual((row['total_battles'], row['total_wins']), (16, 9))

    def test_without_ship_totals_behaviour_is_as_before(self):
        row = self._by_season(None)[1002]
        self.assertEqual((row['total_battles'], row['total_wins']), (4, 0))

    def test_season_with_only_per_ship_battles_is_kept(self):
        rows = _aggregate_ranked_seasons(
            {'1003': {'1': _league(0, 9)}}, {},
            ship_totals_by_season={1003: (90, 44)})
        self.assertEqual(
            [(r['season_id'], r['total_battles'], r['total_wins']) for r in rows],
            [(1003, 90, 44)])


class UpdateRankedDataReconcileTests(TestCase):
    def setUp(self):
        Player.objects.create(name='lil_boots', player_id=PID, realm='na')

    def _run(self, ship_rows):
        with patch('warships.data._get_ranked_seasons_metadata', return_value={
                1002: {}, 1032: {}}), \
                patch('warships.data._fetch_ranked_account_info',
                      return_value={'rank_info': RANK_INFO}), \
                patch('warships.data._fetch_ranked_ship_stats_for_player',
                      return_value=ship_rows), \
                patch('warships.data._impute_ranked_season_from_activity'), \
                patch('warships.data.refresh_player_explorer_summary'):
            update_ranked_data(PID, realm='na')
        return Player.objects.get(player_id=PID, realm='na')

    def test_stored_summary_uses_per_ship_totals(self):
        row = self._run(SHIP_ROWS)
        by_season = {r['season_id']: r for r in row.ranked_json}
        self.assertEqual(by_season[1002]['total_battles'], 80)
        self.assertEqual(row.ranked_total_battles, 96)

    def test_failed_ship_fetch_does_not_shrink_a_stored_season(self):
        self._run(SHIP_ROWS)
        row = self._run([])  # seasons/shipstats/ failed on the next refresh
        by_season = {r['season_id']: r for r in row.ranked_json}
        self.assertEqual(by_season[1002]['total_battles'], 80)
        self.assertEqual(by_season[1002]['total_wins'], 42)
        self.assertEqual(row.ranked_total_battles, 96)
