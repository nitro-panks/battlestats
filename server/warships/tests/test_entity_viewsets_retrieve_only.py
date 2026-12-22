"""The public entity viewsets serve a detail GET and nothing else.

Regression for the 2026-12-21 ops alert: `GET /api/player/` serialised the
whole Player table on the request thread (a gunicorn worker kill each time),
and the same ModelViewSets accepted anonymous writes.
"""
import pytest
from rest_framework.test import APIClient

from warships.models import Clan, Player, Ship

pytestmark = pytest.mark.django_db


@pytest.fixture
def client():
    return APIClient()


@pytest.mark.parametrize("path", ["/api/player/", "/api/clan/", "/api/ship/"])
def test_collection_routes_do_not_exist(client, path):
    assert client.get(path).status_code == 404
    assert client.post(path, {}, format="json").status_code == 404


def test_ship_detail_is_read_only(client):
    ship = Ship.objects.create(ship_id=4242, name="Testship", tier=10)
    url = f"/api/ship/{ship.pk}/"
    assert client.get(url).status_code == 200
    for method in (client.put, client.patch, client.delete):
        assert method(url, {"name": "x"}, format="json").status_code == 405
    assert Ship.objects.filter(pk=ship.pk, name="Testship").exists()


def test_clan_detail_rejects_writes(client):
    clan = Clan.objects.create(clan_id=777, name="Testclan", tag="TST")
    for url in (f"/api/clan/{clan.clan_id}/", f"/api/clan/{clan.clan_id}"):
        for method in (client.put, client.patch, client.delete):
            assert method(url, {"name": "x"}, format="json").status_code == 405
    assert Clan.objects.filter(clan_id=777, name="Testclan").exists()


def test_player_detail_rejects_writes(client):
    player = Player.objects.create(player_id=555, name="Testplayer")
    for url in ("/api/player/Testplayer/", "/api/player/Testplayer"):
        for method in (client.put, client.patch, client.delete):
            assert method(url, {"name": "x"}, format="json").status_code == 405
    assert Player.objects.filter(pk=player.pk, name="Testplayer").exists()
