from django.contrib import admin
from django.urls import path, include, re_path, register_converter
from rest_framework import routers
from warships.views import PlayerViewSet, ClanViewSet, ShipViewSet
from warships.views import tier_data, activity_data, type_data, randoms_data, ranked_data, ranked_season_catalog, clan_members, clan_data, clan_tier_distribution, clan_member_tiers, clan_battle_seasons, player_clan_battle_seasons, player_name_suggestions, clan_name_suggestions, player_summary, wr_distribution, player_distribution, player_correlation_distribution, db_stats, analytics_entity_view, sitemap_entities, streamer_submission_view, feedback_view, battle_history, realm_top_ships, realm_ships_by_tier_type, ship_leaderboard, ship_combat_stats
from django.conf import settings
from django.conf.urls.static import static

class PlayerIdConverter:
    """Match a WG account id: digits only, kept as ``str``.

    The ``/api/fetch/*`` views hand their ``player_id`` straight to a numeric ORM
    filter, so a non-numeric segment used to escape as an unhandled 500
    (``ValueError: Field 'player_id' expected a number but got 'Detralon'``) --
    once per chart endpoint, so a single bad id broke the whole player page.
    Constraining the segment here turns that into a routing-level 404.

    ``to_python`` deliberately returns the **string**, not ``int``: the views and
    everything downstream of them are typed ``player_id: str`` and build cache keys
    from it, so widening the type would be a contract change this guard does not
    need. The only job here is rejecting non-numeric input at the boundary.
    """

    regex = r'[0-9]+'

    def to_python(self, value: str) -> str:
        return value

    def to_url(self, value) -> str:
        return str(value)


register_converter(PlayerIdConverter, 'player_id')

router = routers.DefaultRouter()
router.register(r'player', PlayerViewSet, basename='player')
router.register(r'clan', ClanViewSet, basename='clan')
router.register(r'ship', ShipViewSet, basename='ship')

player_detail_view = PlayerViewSet.as_view({'get': 'retrieve'})
clan_detail_view = ClanViewSet.as_view({'get': 'retrieve'})

urlpatterns = [
    path('admin/', admin.site.urls),
    re_path(r'^api/player/(?P<pk>[^/]+)$',
            player_detail_view, name='player_detail_no_slash'),
    re_path(r'^api/clan/(?P<clan_id>[^/]+)$',
            clan_detail_view, name='clan_detail_no_slash'),
    path('api/', include(router.urls)),  # Include the router URLs
    path('api-auth/', include('rest_framework.urls', namespace='rest_framework')),
    path('api/fetch/tier_data/<player_id:player_id>/',
         tier_data, name='fetch_tier_data'),
    path('api/fetch/tier_data/<player_id:player_id>',
         tier_data, name='fetch_tier_data_no_slash'),
    path('api/fetch/activity_data/<player_id:player_id>/',
         activity_data, name='fetch_activity_data'),
    path('api/fetch/activity_data/<player_id:player_id>',
         activity_data, name='fetch_activity_data_no_slash'),
    path('api/fetch/type_data/<player_id:player_id>/',
         type_data, name='fetch_type_data'),
    path('api/fetch/type_data/<player_id:player_id>',
         type_data, name='fetch_type_data_no_slash'),
    path('api/fetch/randoms_data/<player_id:player_id>/',
         randoms_data, name='fetch_randoms_data'),
    path('api/fetch/randoms_data/<player_id:player_id>',
         randoms_data, name='fetch_randoms_data_no_slash'),
    path('api/fetch/ranked_data/<player_id:player_id>/',
         ranked_data, name='fetch_ranked_data'),
    path('api/fetch/ranked_data/<player_id:player_id>',
         ranked_data, name='fetch_ranked_data_no_slash'),
    # Player-independent season catalog (every ranked season WG has run) —
    # the lattice the ranked-tab timeline draws played seasons onto.
    path('api/ranked_seasons/',
         ranked_season_catalog, name='ranked_season_catalog'),
    path('api/ranked_seasons',
         ranked_season_catalog, name='ranked_season_catalog_no_slash'),
    path('api/fetch/player_summary/<player_id:player_id>/',
         player_summary, name='fetch_player_summary'),
    path('api/fetch/player_summary/<player_id:player_id>',
         player_summary, name='fetch_player_summary_no_slash'),
    path('api/player/<str:player_name>/battle-history/',
         battle_history, name='battle_history'),
    path('api/player/<str:player_name>/battle-history',
         battle_history, name='battle_history_no_slash'),
    path('api/player/<str:player_name>/ship/<int:ship_id>/combat-stats/',
         ship_combat_stats, name='ship_combat_stats'),
    path('api/player/<str:player_name>/ship/<int:ship_id>/combat-stats',
         ship_combat_stats, name='ship_combat_stats_no_slash'),
    path('api/realm/<str:realm>/top-ships/',
         realm_top_ships, name='realm_top_ships'),
    path('api/realm/<str:realm>/top-ships',
         realm_top_ships, name='realm_top_ships_no_slash'),
    path('api/realm/<str:realm>/ships/',
         realm_ships_by_tier_type, name='realm_ships_by_tier_type'),
    path('api/realm/<str:realm>/ships',
         realm_ships_by_tier_type, name='realm_ships_by_tier_type_no_slash'),
    path('api/realm/<str:realm>/ship/<int:ship_id>/leaderboard/',
         ship_leaderboard, name='ship_leaderboard'),
    path('api/realm/<str:realm>/ship/<int:ship_id>/leaderboard',
         ship_leaderboard, name='ship_leaderboard_no_slash'),
    path('api/fetch/clan_members/<str:clan_id>/',
         clan_members, name='fetch_clan_members'),
    path('api/fetch/clan_members/<str:clan_id>',
         clan_members, name='fetch_clan_members_no_slash'),
    path('api/fetch/clan_data/<str:clan_filter>',
         clan_data, name='fetch_clan_data'),
    path('api/fetch/clan_tiers/<str:clan_id>/',
         clan_tier_distribution, name='fetch_clan_tiers'),
    path('api/fetch/clan_tiers/<str:clan_id>',
         clan_tier_distribution, name='fetch_clan_tiers_no_slash'),
    path('api/fetch/clan_member_tiers/<str:clan_id>/',
         clan_member_tiers, name='fetch_clan_member_tiers'),
    path('api/fetch/clan_member_tiers/<str:clan_id>',
         clan_member_tiers, name='fetch_clan_member_tiers_no_slash'),
    path('api/fetch/clan_battle_seasons/<str:clan_id>/',
         clan_battle_seasons, name='fetch_clan_battle_seasons'),
    path('api/fetch/clan_battle_seasons/<str:clan_id>',
         clan_battle_seasons, name='fetch_clan_battle_seasons_no_slash'),
    path('api/fetch/player_clan_battle_seasons/<player_id:player_id>/',
         player_clan_battle_seasons, name='fetch_player_clan_battle_seasons'),
    path('api/fetch/player_clan_battle_seasons/<player_id:player_id>',
         player_clan_battle_seasons, name='fetch_player_clan_battle_seasons_no_slash'),
    path('api/landing/player-suggestions/',
         player_name_suggestions, name='player_name_suggestions'),
    path('api/landing/player-suggestions',
         player_name_suggestions, name='player_name_suggestions_no_slash'),
    path('api/landing/clan-suggestions/',
         clan_name_suggestions, name='clan_name_suggestions'),
    path('api/landing/clan-suggestions',
         clan_name_suggestions, name='clan_name_suggestions_no_slash'),
    path('api/sitemap-entities/',
         sitemap_entities, name='sitemap_entities'),
    path('api/sitemap-entities',
         sitemap_entities, name='sitemap_entities_no_slash'),
    path('api/fetch/wr_distribution/',
         wr_distribution, name='fetch_wr_distribution'),
    path('api/fetch/wr_distribution',
         wr_distribution, name='fetch_wr_distribution_no_slash'),
    path('api/fetch/player_distribution/<str:metric>/',
         player_distribution, name='fetch_player_distribution'),
    path('api/fetch/player_distribution/<str:metric>',
         player_distribution, name='fetch_player_distribution_no_slash'),
    path('api/fetch/player_correlation/<str:metric>/<player_id:player_id>/',
         player_correlation_distribution, name='fetch_player_correlation_distribution_for_player'),
    path('api/fetch/player_correlation/<str:metric>/<player_id:player_id>',
         player_correlation_distribution, name='fetch_player_correlation_distribution_for_player_no_slash'),
    path('api/fetch/player_correlation/<str:metric>/',
         player_correlation_distribution, name='fetch_player_correlation_distribution'),
    path('api/fetch/player_correlation/<str:metric>',
         player_correlation_distribution, name='fetch_player_correlation_distribution_no_slash'),
    path('api/stats/',
         db_stats, name='db_stats'),
    path('api/stats',
         db_stats, name='db_stats_no_slash'),
    path('api/streamer-submissions/',
         streamer_submission_view, name='streamer_submission'),
    path('api/streamer-submissions',
         streamer_submission_view, name='streamer_submission_no_slash'),
    path('api/feedback/',
         feedback_view, name='feedback'),
    path('api/feedback',
         feedback_view, name='feedback_no_slash'),
    path('api/analytics/entity-view/',
         analytics_entity_view, name='analytics_entity_view'),
    path('api/analytics/entity-view',
         analytics_entity_view, name='analytics_entity_view_no_slash'),

]

if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL,
                          document_root=settings.STATIC_ROOT)
