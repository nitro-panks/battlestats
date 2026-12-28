"""Regression: a failed WG ranked fetch must not erase a player's ranked history.

Root cause (2026-12-28): ``seasons/accountinfo/`` answered 504
SOURCE_NOT_AVAILABLE, the client returned ``None``, and both ranked writers read
that as "this player has no ranked data". ``update_ranked_data`` and the
enrichment path each wrote ``ranked_json = []`` and stamped ``ranked_updated_at``
as fresh, so a player with 23 seasons lost the Ranked tab until the next
refresh happened to land on a healthy upstream. The same second took three
other players with it.

An upstream failure and an account with no ranked battles are different facts:
the first must leave the stored history alone; the second is the only one that
may write an empty list.
"""

from datetime import datetime
from unittest.mock import patch

from django.test import TestCase

from warships.api.players import _fetch_ranked_account_info
from warships.data import update_ranked_data
from warships.management.commands import enrich_player_data as enrich
from warships.models import Player

PID = 1031615890
STAMP = datetime(2026, 12, 28, 21, 13, 2)
HISTORY = [{
    'season_id': 1032, 'total_battles': 16, 'total_wins': 9, 'win_rate': 0.5625,
    'highest_league': 3,
}]


def _player():
    return Player.objects.create(
        name='lil_boots', player_id=PID, realm='na',
        ranked_json=HISTORY, ranked_updated_at=STAMP,
        ranked_last_season_id=1032, ranked_total_battles=16, ranked_win_rate=56.25)


class FetchRankedAccountInfoTests(TestCase):
    @patch('warships.api.players._make_api_request', return_value=None)
    def test_upstream_failure_returns_none(self, _req):
        self.assertIsNone(_fetch_ranked_account_info(PID, realm='na'))

    @patch('warships.api.players._make_api_request', return_value={str(PID): None})
    def test_account_without_ranked_entry_returns_empty_dict(self, _req):
        self.assertEqual(_fetch_ranked_account_info(PID, realm='na'), {})

    @patch('warships.api.players._make_api_request',
           return_value={str(PID): {'rank_info': {'1032': {}}}})
    def test_success_returns_the_account_row(self, _req):
        self.assertEqual(
            _fetch_ranked_account_info(PID, realm='na'), {'rank_info': {'1032': {}}})


class UpdateRankedDataUpstreamFailureTests(TestCase):
    def setUp(self):
        _player()

    @patch('warships.data._get_ranked_seasons_metadata', return_value={})
    @patch('warships.data._fetch_ranked_account_info', return_value=None)
    def test_failed_fetch_leaves_history_and_timestamp_untouched(self, _acct, _meta):
        update_ranked_data(PID, realm='na')

        row = Player.objects.get(player_id=PID, realm='na')
        self.assertEqual(row.ranked_json, HISTORY)
        # Not stamped fresh either: the next visit must be free to retry.
        self.assertEqual(row.ranked_updated_at, STAMP)
        self.assertEqual(row.ranked_last_season_id, 1032)
        self.assertEqual(row.ranked_total_battles, 16)

    @patch('warships.data._get_ranked_seasons_metadata', return_value={})
    @patch('warships.data._fetch_ranked_account_info', return_value={})
    def test_genuinely_empty_account_still_writes_empty(self, _acct, _meta):
        update_ranked_data(PID, realm='na')

        row = Player.objects.get(player_id=PID, realm='na')
        self.assertEqual(row.ranked_json, [])
        self.assertGreater(row.ranked_updated_at, STAMP)


class EnrichmentRankUnavailableTests(TestCase):
    def setUp(self):
        self.player = _player()

    @patch('warships.data.fetch_player_clan_battle_seasons')
    @patch('warships.data.refresh_player_explorer_summary')
    @patch('warships.data.update_snapshot_data')
    @patch.object(enrich, '_process_player_ship_data',
                  return_value=([], enrich.EnrichOutcome.EMPTY))
    def test_bulk_enrich_without_rank_data_preserves_history(
            self, _ships, _snap, mock_summary, _cb):
        enrich._enrich_player_from_bulk(
            PID, 'na', ship_data_list=[], rank_account_data=enrich.RANK_FETCH_FAILED)

        row = Player.objects.get(player_id=PID, realm='na')
        self.assertEqual(row.ranked_json, HISTORY)
        self.assertEqual(row.ranked_updated_at, STAMP)
        # The explorer summary is refreshed from the history we kept, not from [].
        self.assertEqual(mock_summary.call_args.kwargs['ranked_rows'], HISTORY)

    @patch('warships.data.fetch_player_clan_battle_seasons')
    @patch('warships.data.refresh_player_explorer_summary')
    @patch('warships.data.update_snapshot_data')
    @patch.object(enrich, '_process_player_ship_data',
                  return_value=([], enrich.EnrichOutcome.EMPTY))
    def test_bulk_enrich_with_null_account_row_still_writes_empty(
            self, _ships, _snap, _summary, _cb):
        # WG answered, and this account has no ranked record: an empty list is correct.
        enrich._enrich_player_from_bulk(
            PID, 'na', ship_data_list=[], rank_account_data=None)

        self.assertEqual(Player.objects.get(player_id=PID, realm='na').ranked_json, [])

    @patch('warships.api.client.make_api_request', return_value=None)
    def test_per_player_fallback_marks_a_failed_fetch(self, _req):
        out = enrich._per_player_rank_fallback([PID], 'na')
        self.assertIs(out[str(PID)], enrich.RANK_FETCH_FAILED)

    @patch('warships.api.client.make_api_request', return_value={str(PID): None})
    def test_per_player_fallback_keeps_a_null_account_row(self, _req):
        out = enrich._per_player_rank_fallback([PID], 'na')
        self.assertIsNone(out[str(PID)])
