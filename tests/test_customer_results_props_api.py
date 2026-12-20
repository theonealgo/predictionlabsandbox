from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from flask import Flask
import pytest

SPORTS = ('NBA', 'NHL', 'NFL', 'MLB', 'NCAAB', 'NCAAW', 'NCAAF', 'WNBA',
          'CFL', 'SOCCER', 'TENNIS', 'UFC', 'GOLF')


def api_app():
    import web_api
    app = Flask('customer-api-regression')
    app.testing = True
    app.register_blueprint(web_api.api)
    return app


@pytest.mark.parametrize('sport', SPORTS)
def test_actual_results_api_preserves_rollback_sports_and_other_reports(monkeypatch, sport):
    from results_board_rows import TEAM_MARKETS
    from tests.test_existing_results_boards import page, assert_all_markets
    day = (datetime.now(ZoneInfo('America/New_York')).date() - timedelta(days=1)).isoformat()
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
        database = Path(folder) / 'recorded.sqlite'
        with sqlite3.connect(database) as conn:
            conn.execute('CREATE TABLE predictions(sport,game_id,game_date,home_team_id,away_team_id,'
                         'lock_card_json,lock_pl_spread,lock_pl_total,lock_xs_spread,lock_xs_total)')
            conn.execute('CREATE TABLE games(sport,game_id,game_date,home_team_id,away_team_id,home_score,away_score,status)')
            snapshot = {'ensemble_prob': 60, 'book_spread': -5, 'book_total': 205,
                        'book_home_moneyline': -200, 'book_away_moneyline': 175,
                        'spread_price_home': -120, 'spread_price_away': 105,
                        'total_over_price': -115, 'total_under_price': -105,
                        'book_odds_source': 'ESPN'}
            conn.execute('INSERT INTO predictions VALUES(?,?,?,?,?,?,?,?,?,?)',
                         (sport, 'saved', day, 'Home', 'Away', json.dumps(snapshot), 8, 215, 2, 195))
            conn.execute('INSERT INTO games VALUES(?,?,?,?,?,?,?,?)',
                         (sport, 'saved', day, 'Home', 'Away', 110, 100, 'final'))
        original = page(day) if sport in TEAM_MARKETS else '<section>Existing recent results</section>'
        monkeypatch.setitem(sys.modules, 'NHL77FINAL', SimpleNamespace(
            DATABASE=str(database), _SEO_SLUG_TO_SPORT={sport.lower() + '-picks': sport},
            _web_results_html=lambda requested: original))
        before = hashlib.sha256(database.read_bytes()).hexdigest()
        response = api_app().test_client().get(f'/api/web/sports/{sport.lower()}-picks/results')
        assert response.status_code == 200
        html = response.get_json()['html']
        if sport not in TEAM_MARKETS:
            assert html == '<section>Existing recent results</section>'
            assert hashlib.sha256(database.read_bytes()).hexdigest() == before
            return
        assert_all_markets(html)
        assert 'id="published-results-roi"' not in html
        assert '+83.33%' in html  # PL spread win at recorded -120.
        assert '-100.00%' in html  # Independent XS spread/total losses.
        assert '+50.00%' in html  # Moneyline profit at recorded -200, not win%.
        assert hashlib.sha256(database.read_bytes()).hexdigest() == before


def test_actual_props_navigation_distinguishes_known_soccer_games_and_ufc_unloaded(monkeypatch):
    import props_navigation
    day = datetime.now(ZoneInfo('America/New_York')).date().isoformat()
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
        database = Path(folder) / 'catalog.sqlite'
        with sqlite3.connect(database) as conn:
            conn.execute('CREATE TABLE games(sport,game_id,game_date,home_team_id,away_team_id)')
            conn.execute('CREATE TABLE predictions(sport,game_id,game_date)')
            conn.executemany('INSERT INTO games VALUES(?,?,?,?,?)', [
                ('SOCCER', f'SOCCER_{n}', day, f'Home{n}', f'Away{n}') for n in range(12)
            ] + [('UFC', 'UFC_1', day, 'Home Fighter', 'Away Fighter')])
        entries = {
            'SOCCER': {'payload': {'requested_date': day, 'availability': 'no_fixtures', 'props': []}},
            'UFC': {'payload': {'requested_date': day, 'availability': 'building', 'props': []}},
        }
        monkeypatch.setitem(sys.modules, 'NHL77FINAL', SimpleNamespace(DATABASE=str(database)))
        monkeypatch.setitem(sys.modules, 'props_service', SimpleNamespace(entries=lambda site, day: entries))
        monkeypatch.setattr(props_navigation, '_in_season_flags',
                            lambda day: {sport: sport != 'MLB' for sport in SPORTS})
        response = api_app().test_client().get('/api/web/props-navigation?date=' + day)
        assert response.status_code == 200
        data = response.get_json()
        sports = {row['league']: row for row in data['sports']}
        assert sports['SOCCER']['note'] == '12 games · no props yet'
        assert sports['UFC']['note'] == '1 fight · no props yet'
        assert sports['UFC']['status'] == 'no_verified_props'
        assert sports['MLB']['in_season'] is False
        assert sports['MLB']['note'] == 'Off season'
