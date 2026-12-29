from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from unittest.mock import Mock

import pytest

from qa import espn_slate_checker as checker

DAY = '2026-12-15'


def event(n):
    return {'id': str(n), 'date': DAY + 'T23:00:00Z', 'competitions': [{
        'id': str(n), 'date': DAY + 'T23:00:00Z', 'competitors': [
            {'homeAway': 'home', 'team': {'displayName': f'Home{n}'}},
            {'homeAway': 'away', 'team': {'displayName': f'Away{n}'}},
        ]}]}


def card(n):
    return {'date': DAY, 'home': f'Home{n}', 'away': f'Away{n}',
            'html': f'<div data-pick-card data-game-id="NBA_{n}" data-date="{DAY}" '
                    f'data-home="Home{n}" data-away="Away{n}"></div>'}


def run_check(monkeypatch, expected=1, delivered=0, malformed=False):
    urls = []
    def get(url, **kwargs):
        urls.append(url)
        if '/api/web/' not in url:
            return SimpleNamespace(status_code=200, text='<html><div id="root"></div></html>')
        query = parse_qs(urlsplit(url).query)
        offset = int(query.get('offset', ['0'])[0])
        rows = [card(n) for n in range(offset, min(offset + 50, delivered))]
        data = {'cards': rows, 'total': delivered, 'hasMore': offset + len(rows) < delivered,
                'nextOffset': offset + len(rows) if offset + len(rows) < delivered else None}
        if malformed:
            data.update(hasMore=True, nextOffset=offset)
        return SimpleNamespace(status_code=200, json=lambda: data)
    page_session = SimpleNamespace(get=get)
    provider = SimpleNamespace(headers={}, get=Mock())
    monkeypatch.setattr(checker.requests, 'Session', lambda: provider)
    monkeypatch.setattr(checker, 'SLATES', (
        ('NBA', '/nba-picks', 'https://example.test/scoreboard', ''),
    ))
    from daily_slate_integrity import source_manifest
    monkeypatch.setattr(checker, 'fetch_daily_manifest',
                        lambda *args: source_manifest('NBA', {'events': [event(n) for n in range(expected)]}, DAY))
    rows = []
    audit = checker.EspnSlateChecker(
        page_session, 'http://fixture.test', SimpleNamespace(add=rows.append),
        lambda **kwargs: SimpleNamespace(**kwargs))
    audit.day = DAY
    audit.run()
    return rows, urls


def test_react_shell_is_not_a_pass_without_its_scheduled_games(monkeypatch):
    rows, urls = run_check(monkeypatch)
    assert any(row.status == checker.FAIL for row in rows)
    assert any('/api/web/sports/nba-picks/cards?' in url for url in urls)
    assert all('cached=1' not in url for url in urls)


def test_checker_follows_real_api_nextoffset_until_all_pages_checked(monkeypatch):
    rows, urls = run_check(monkeypatch, expected=51, delivered=51)
    assert rows and all(row.status == checker.PASS for row in rows)
    assert any('offset=50' in url for url in urls)
    assert '51' in rows[0].message


def test_missing_final_page_is_not_a_complete_slate(monkeypatch):
    rows, _ = run_check(monkeypatch, expected=51, delivered=50)
    assert any(row.status == checker.FAIL for row in rows)


def test_nonadvancing_pagination_is_failure_not_infinite_loop_or_pass(monkeypatch):
    rows, _ = run_check(monkeypatch, expected=1, delivered=1, malformed=True)
    assert any(row.status == checker.FAIL for row in rows)


@pytest.mark.parametrize('sport', ['NCAAB', 'NCAAW', 'NCAAF', 'Soccer', 'Tennis', 'UFC'])
def test_all_fixture_sports_require_the_complete_expected_slate(sport):
    assert checker.slate_mismatch_issues(
        [('Away One', 'Home One'), ('Away Two', 'Home Two')],
        [('Away One', 'Home One')], sport=sport)


def test_soccer_audit_uses_entire_configured_catalog_not_fifteen_leagues():
    from soccer_league_catalog import SOCCER_LEAGUE_NUMERIC_IDS
    events = [
        {'uid': f's:600~l:{identity}~e:{n}', 'competitions': event(n)['competitions']}
        for n, identity in enumerate(SOCCER_LEAGUE_NUMERIC_IDS)
    ]
    assert len(checker.soccer_league_games_today(events)) == len(SOCCER_LEAGUE_NUMERIC_IDS)


def test_provider_failure_cannot_be_a_green_empty_slate(monkeypatch):
    from daily_slate_integrity import source_manifest
    audit = checker.EspnSlateChecker(
        SimpleNamespace(get=lambda *a, **k: SimpleNamespace(
            status_code=200, text='<div id="root"></div>',
            json=lambda: {'cards': [], 'hasMore': False, 'total': 0})),
        'http://fixture.test', SimpleNamespace(add=lambda row: rows.append(row)),
        lambda **kwargs: SimpleNamespace(**kwargs))
    rows = []
    monkeypatch.setattr(checker.requests, 'Session', lambda: SimpleNamespace(headers={}))
    monkeypatch.setattr(checker, 'SLATES', (('NBA', '/nba-picks', 'fixture', ''),))
    monkeypatch.setattr(checker, 'fetch_daily_manifest', lambda *args: source_manifest('NBA', None, DAY))
    audit.run()
    assert rows and rows[0].status == checker.FAIL


def test_api_cannot_claim_more_games_than_its_last_page_delivers():
    audit = checker.EspnSlateChecker(
        SimpleNamespace(get=lambda *a, **k: SimpleNamespace(status_code=200, json=lambda: {
            'cards': [card(1)], 'total': 48, 'hasMore': False,
        })), 'http://fixture.test', None, None)
    with pytest.raises(ValueError, match='reported total'):
        audit.fetch_api_cards('NBA')


def test_golf_uses_actual_tournament_api_not_event_name_on_empty_react_shell(monkeypatch):
    rows = []
    audit = checker.EspnSlateChecker(
        SimpleNamespace(get=lambda *a, **k: SimpleNamespace(
            status_code=200, text='<div id="root"></div>', json=lambda: {'events': []})),
        'http://fixture.test', SimpleNamespace(add=rows.append),
        lambda **kwargs: SimpleNamespace(**kwargs))
    audit.day = DAY
    monkeypatch.setattr(checker, 'fetch_espn_payload', lambda *args: {'events': [{
        'id': 'pga1', 'name': 'Tournament', 'date': '2026-12-13T12:00:00Z',
        'endDate': '2026-12-17T23:00:00Z',
    }]})
    audit._check_golf(None, '/golf-picks', 'fixture', '')
    assert rows and rows[0].status == checker.FAIL
