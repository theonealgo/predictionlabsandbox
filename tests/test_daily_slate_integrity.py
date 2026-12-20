from copy import deepcopy

import pytest

from daily_slate_integrity import source_manifest, reconcile

DAY = '2026-12-15'


def competition(identity='1', start='2026-12-16T01:00:00Z', status='STATUS_SCHEDULED'):
    return {'id': identity, 'date': start,
            'status': {'type': {'name': status, 'state': 'post' if status == 'STATUS_FINAL' else 'pre',
                                'completed': status == 'STATUS_FINAL'}},
            'competitors': [
                {'homeAway': 'home', 'team': {'id': '100', 'displayName': 'Home Team'}},
                {'homeAway': 'away', 'team': {'id': '200', 'displayName': 'Away Team'}},
            ]}


def payload(*competitions):
    return {'events': [{'id': c['id'], 'date': c['date'], 'competitions': [c]} for c in competitions]}


def card(identity='1', sport='NCAAW'):
    return {'date': DAY, 'home': 'Home Team', 'away': 'Away Team',
            'html': f'<div data-pick-card data-game-id="{sport}_{identity}" data-date="{DAY}">N/A</div>'}


def test_missing_one_of_forty_eight_is_identified_not_silently_complete():
    manifest = source_manifest('NCAAW', payload(*(competition(str(n)) for n in range(48))), DAY)
    report = reconcile(manifest, [card(str(n)) for n in range(47)])
    assert report['state'] == 'incomplete'
    assert report['expected'] == 48
    assert report['missing_ids'] == ['NCAAW:47']


def test_missing_models_or_odds_do_not_disqualify_a_scheduled_fixture():
    manifest = source_manifest('NCAAW', payload(competition()), DAY)
    assert reconcile(manifest, [card()])['state'] == 'complete'


def test_failed_or_malformed_provider_is_not_a_verified_empty_day():
    for raw in (None, {}, {'events': None}):
        manifest = source_manifest('NBA', raw, DAY)
        result = reconcile(manifest, [])
        assert result['state'] == 'unverified'
        assert result['expected'] is None
    assert reconcile(source_manifest('NBA', {'events': []}, DAY), [])['state'] == 'complete'


def test_utc_start_is_converted_to_eastern_calendar_day():
    manifest = source_manifest('NBA', payload(
        competition('1', '2026-12-16T02:00:00Z'),
        competition('2', '2026-12-16T06:00:00Z')), DAY)
    assert [g['id'] for g in manifest['fixtures']] == ['NBA:1']
    assert manifest['fixtures'][0]['date'] == DAY


def test_unknown_or_naive_event_time_prevents_verified_completeness():
    for stamp in ('invalid', '2026-12-15', '2026-12-15T20:00:00', ''):
        assert source_manifest('NBA', payload(competition(start=stamp)), DAY)['verified'] is False


def test_finals_cancellations_and_postponements_are_accounted_separately():
    manifest = source_manifest('NBA', payload(
        competition('1'), competition('2', status='STATUS_FINAL'),
        competition('3', status='STATUS_CANCELED'), competition('4', status='STATUS_POSTPONED')), DAY)
    assert reconcile(manifest, [card('1', 'NBA')])['state'] == 'complete'
    assert manifest['status_counts'] == {'scheduled': 1, 'final': 1, 'cancelled': 1, 'postponed': 1}


def test_doubleheader_preserves_both_event_identities_and_rejects_ambiguous_pair_fallback():
    manifest = source_manifest('MLB', payload(competition('1'), competition('2')), DAY)
    assert reconcile(manifest, [card('1', 'MLB')])['missing_ids'] == ['MLB:2']
    assert reconcile(manifest, [card('1', 'MLB'), card('2', 'MLB')])['state'] == 'complete'
    ambiguous = {'date': DAY, 'home': 'Home Team', 'away': 'Away Team', 'html': ''}
    assert reconcile(manifest, [ambiguous])['state'] == 'incomplete'


def test_duplicate_delivered_ids_are_reported_not_counted_as_more_games():
    manifest = source_manifest('NBA', payload(competition()), DAY)
    report = reconcile(manifest, [card('1', 'NBA'), card('1', 'NBA')])
    assert report['state'] == 'incomplete'
    assert report['duplicate_ids'] == ['NBA:1']


def test_source_duplicates_deduplicate_but_conflicting_identity_is_unverified():
    raw = payload(competition(), competition())
    assert len(source_manifest('NBA', raw, DAY)['fixtures']) == 1
    raw['events'][1]['competitions'][0]['competitors'][0]['team']['displayName'] = 'Different Team'
    assert source_manifest('NBA', raw, DAY)['verified'] is False


def test_unambiguous_custom_local_id_can_match_exact_date_and_participants():
    manifest = source_manifest('NHL', payload(competition()), DAY)
    custom = card('local_schedule_99', 'NHL')
    assert reconcile(manifest, [custom])['state'] == 'complete'


def test_tennis_counts_atp_wta_singles_competitions_not_tournaments_or_doubles():
    one, two, doubles = competition('1'), competition('2'), competition('3')
    raw = {'events': [{'id': 'tournament', 'groupings': [
        {'grouping': {'displayName': "Women's Singles"}, 'competitions': [one, two]},
        {'grouping': {'displayName': "Women's Doubles"}, 'competitions': [doubles]},
    ]}]}
    manifest = source_manifest('TENNIS', raw, DAY)
    assert manifest['unit'] == 'matches'
    assert len(manifest['fixtures']) == 2


def test_ufc_counts_each_bout_not_one_event_header():
    raw = {'events': [{'id': 'event', 'date': '2026-12-16T01:00:00Z',
                       'competitions': [competition('1'), competition('2'), competition('3')]}]}
    manifest = source_manifest('UFC', raw, DAY)
    assert manifest['unit'] == 'bouts'
    assert len(manifest['fixtures']) == 3


def test_golf_counts_active_tournament_and_field_separately():
    raw = {'events': [{'id': 'pga1', 'name': 'PGA Tournament', 'date': '2026-12-14T12:00:00Z',
                       'endDate': '2026-12-17T23:00:00Z',
                       'status': {'type': {'name': 'STATUS_IN_PROGRESS', 'state': 'in'}},
                       'competitions': [{'competitors': [{'athlete': {'id': str(n)}} for n in range(4)]}]}]}
    manifest = source_manifest('GOLF', raw, DAY)
    assert manifest['unit'] == 'tournaments'
    assert len(manifest['fixtures']) == 1
    assert manifest['fixtures'][0]['field_count'] == 4
    assert reconcile(manifest, [{'id': 'pga1', 'date': DAY}])['state'] == 'complete'


def test_soccer_scope_comes_from_entire_configured_catalog():
    from soccer_league_catalog import SOCCER_LEAGUE_NUMERIC_IDS
    events = []
    for n, league in enumerate(SOCCER_LEAGUE_NUMERIC_IDS):
        event = payload(competition(str(n)))['events'][0]
        event['uid'] = f's:600~l:{league}~e:{n}'
        events.append(event)
    outside = deepcopy(events[0])
    outside['id'] = 'outside'
    outside['uid'] = 's:600~l:999999999~e:outside'
    events.append(outside)
    manifest = source_manifest('SOCCER', {'events': events}, DAY)
    assert len(manifest['fixtures']) == len(SOCCER_LEAGUE_NUMERIC_IDS)
    assert manifest['excluded_scope'] == 1


@pytest.mark.parametrize('sport', ['NFL', 'NBA', 'NHL', 'MLB', 'WNBA', 'CFL', 'NCAAB', 'NCAAW', 'NCAAF'])
def test_team_sport_adapters_share_fixture_unit_without_requiring_forecasts(sport):
    manifest = source_manifest(sport, payload(competition()), DAY)
    assert manifest['unit'] == 'fixtures'
    assert reconcile(manifest, [card('1', sport)])['state'] == 'complete'


@pytest.mark.parametrize('bad', [
    {'events': [{'competitions': 7}]},
    {'events': [{'competitions': [{'competitors': 7}]}]},
    {'events': [None]},
])
def test_malformed_nested_provider_fields_are_unverified_not_zero_or_an_exception(bad):
    assert reconcile(source_manifest('NBA', bad, DAY), [])['state'] == 'unverified'


def test_official_cfl_rounds_use_their_real_ids_dates_and_squads():
    from daily_slate_integrity import official_cfl_manifest
    raw = [{'tournaments': [{'cflId': '123', 'date': DAY + 'T23:00:00Z',
                            'homeSquad': {'name': 'Home'}, 'awaySquad': {'name': 'Away'}}]}]
    manifest = official_cfl_manifest(raw, DAY)
    assert manifest['verified'] and manifest['fixtures'][0]['id'] == 'CFL:123'
    assert reconcile(manifest, [dict(card('123', 'CFL'), home='Home', away='Away')])['state'] == 'complete'
    assert official_cfl_manifest(None, DAY)['verified'] is False
