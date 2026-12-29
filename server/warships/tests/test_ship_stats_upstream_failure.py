"""Regression: a failed WG ships/stats fetch must not read as "no ships".

``_fetch_ship_stats_for_player`` returned ``{}`` both when the request failed
and when the account was absent from the response. Its consumers treated ``{}``
as a confirmed-empty account: the enrichment paths wrote ``battles_json = []``
and marked the player ENRICHMENT_EMPTY, and the observation poll recorded an
observation with no ships. A failure now raises ``ShipStatsFetchFailed``; every
caller already treats an exception as "transient, retry later".

Third instance of the failure-as-empty defect:
runbook-ranked-upstream-failure-wipe-2026-12-28.md.
"""

from unittest.mock import patch

from django.test import TestCase

from warships.api.ships import (
    ShipStatsFetchFailed,
    _fetch_ship_stats_for_player,
    _per_player_ship_fallback,
)
from warships.management.commands import enrich_player_data as enrich
from warships.models import Player

PID = 1031615890
BATTLES = [{'ship_id': 1, 'pvp_battles': 10}]


class FetchShipStatsTests(TestCase):
    @patch('warships.api.ships.make_api_request_typed',
           return_value=(None, 'SOURCE_NOT_AVAILABLE'))
    def test_upstream_failure_raises(self, _req):
        with self.assertRaises(ShipStatsFetchFailed):
            _fetch_ship_stats_for_player(PID, realm='na')

    @patch('warships.api.ships.make_api_request_typed', return_value=({}, None))
    def test_account_absent_from_response_is_empty(self, _req):
        self.assertEqual(_fetch_ship_stats_for_player(PID, realm='na'), {})

    @patch('warships.api.ships.make_api_request_typed',
           return_value=({str(PID): None}, None))
    def test_private_account_is_none(self, _req):
        self.assertIsNone(_fetch_ship_stats_for_player(PID, realm='na'))

    @patch('warships.api.ships.make_api_request_typed',
           return_value=({str(PID): [{'ship_id': 1}]}, None))
    def test_success_returns_rows(self, _req):
        self.assertEqual(
            _fetch_ship_stats_for_player(PID, realm='na'), [{'ship_id': 1}])


    @patch('warships.api.ships.make_api_request_typed',
           return_value=(None, 'INVALID_ACCOUNT_ID'))
    def test_invalid_account_is_a_definitive_empty_not_a_failure(self, _req):
        # A poison ID must still resolve to "no ships" so enrichment marks it
        # EMPTY; raising would re-select it on every pass.
        self.assertEqual(_fetch_ship_stats_for_player(PID, realm='na'), {})

    @patch('warships.api.ships.make_api_request_typed',
           return_value=(None, 'TRANSPORT_ERROR'))
    def test_transport_error_raises(self, _req):
        with self.assertRaises(ShipStatsFetchFailed):
            _fetch_ship_stats_for_player(PID, realm='na')


class ConsumersTreatFailureAsTransientTests(TestCase):
    def setUp(self):
        Player.objects.create(
            name='lil_boots', player_id=PID, realm='na', battles_json=BATTLES)

    @patch('warships.api.ships.make_api_request_typed',
           return_value=(None, 'SOURCE_NOT_AVAILABLE'))
    def test_per_player_fallback_marks_skip(self, _req):
        self.assertEqual(
            _per_player_ship_fallback([PID], 'na'), {str(PID): 'SKIP'})

    @patch('warships.api.players._make_api_request', return_value=None)
    @patch('warships.api.ships.make_api_request_typed',
           return_value=(None, 'SOURCE_NOT_AVAILABLE'))
    def test_single_player_enrichment_leaves_battles_untouched(self, _ships, _acct):
        with self.assertRaises(ShipStatsFetchFailed):
            enrich._enrich_player_parallel(PID, 'na')

        row = Player.objects.get(player_id=PID, realm='na')
        self.assertEqual(row.battles_json, BATTLES)
        self.assertNotEqual(row.enrichment_status, Player.ENRICHMENT_EMPTY)
