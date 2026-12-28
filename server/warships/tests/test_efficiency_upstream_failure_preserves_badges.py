"""Regression: a failed WG badges fetch must not erase stored efficiency badges.

Root cause (2026-12-28 02:17 UTC): ``ships/badges/`` answered 504
SOURCE_NOT_AVAILABLE, the fetch returned ``[]`` exactly as it does for an
account with no badges, and ``update_player_efficiency_data`` stored that and
stamped it fresh. The stamp held the empty list for 24 hours
(PLAYER_EFFICIENCY_STALE_AFTER). Same defect as the ranked writers:
runbook-ranked-upstream-failure-wipe-2026-12-28.md.
"""

from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from warships.api.ships import _fetch_efficiency_badges_for_player
from warships.data import update_player_efficiency_data
from warships.models import Player

PID = 1031615890
BADGES = [{'ship_id': 1, 'top_grade_class': 3}]


class FetchEfficiencyBadgesTests(TestCase):
    @patch('warships.api.ships._make_api_request', return_value=None)
    def test_upstream_failure_returns_none(self, _req):
        self.assertIsNone(_fetch_efficiency_badges_for_player(PID, realm='na'))

    @patch('warships.api.ships._make_api_request', return_value={str(PID): None})
    def test_account_without_badges_returns_empty_list(self, _req):
        self.assertEqual(_fetch_efficiency_badges_for_player(PID, realm='na'), [])

    @patch('warships.api.ships._make_api_request',
           return_value={str(PID): BADGES})
    def test_success_returns_rows(self, _req):
        self.assertEqual(
            _fetch_efficiency_badges_for_player(PID, realm='na'), BADGES)


class UpdateEfficiencyUpstreamFailureTests(TestCase):
    def setUp(self):
        self.stamp = timezone.now() - timedelta(days=2)
        self.player = Player.objects.create(
            name='lil_boots', player_id=PID, realm='na', pvp_battles=100,
            efficiency_json=BADGES, efficiency_updated_at=self.stamp)

    @patch('warships.data._fetch_efficiency_badges_for_player', return_value=None)
    def test_failed_fetch_leaves_badges_and_timestamp_untouched(self, _fetch):
        returned = update_player_efficiency_data(self.player, realm='na')

        row = Player.objects.get(player_id=PID, realm='na')
        self.assertEqual(row.efficiency_json, BADGES)
        self.assertEqual(row.efficiency_updated_at, self.stamp)
        self.assertEqual(returned, BADGES)

    @patch('warships.data._fetch_efficiency_badges_for_player', return_value=[])
    def test_genuinely_empty_account_still_writes_empty(self, _fetch):
        update_player_efficiency_data(self.player, realm='na')

        row = Player.objects.get(player_id=PID, realm='na')
        self.assertEqual(row.efficiency_json, [])
        self.assertGreater(row.efficiency_updated_at, self.stamp)
