from copy import deepcopy
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
import tempfile
import time
from types import SimpleNamespace

import pytest
from flask import Flask, render_template_string
from jinja2 import ChoiceLoader, FileSystemLoader

from sports.NCAAW import saved_efficiency_fields, _restore_saved_efficiency


def row(snapshot=None, spread=None, home=80, away=70):
    return {
        'efficiency_lock_card_json': json.dumps(snapshot or {}),
        'efficiency_lock_pl_spread': spread,
        'home_score': home,
        'away_score': away,
    }


def test_saved_probability_wins_over_spread_and_other_models():
    result = saved_efficiency_fields(row({'efficiency_prob': 32.4, 'ensemble_prob': 90}, 8))
    assert result['efficiency_prob'] == 32.4
    assert result['efficiency_pick'] == 'away'
    assert result['efficiency_correct'] is False


def test_saved_probability_fraction_and_true_zero_are_preserved():
    assert saved_efficiency_fields(row({'efficiency_prob': .624}))['efficiency_prob'] == 62.4
    assert saved_efficiency_fields(row({'efficiency_prob': 0}))['efficiency_prob'] == 0


def test_locked_pregame_spread_can_restore_efficiency_without_a_model_call():
    result = saved_efficiency_fields(row(spread=10))
    assert result['efficiency_prob'] == 84.1
    assert result['efficiency_correct'] is True
    away = saved_efficiency_fields(row(spread=-10, home=0, away=70))
    assert away['efficiency_prob'] == 15.9
    assert away['efficiency_correct'] is True


def test_displayed_saved_spread_wins_over_raw_lock_sign():
    result = saved_efficiency_fields(row({'disp_pl_spread': -10, 'our_spread': 10}, 10))
    assert result['efficiency_pick'] == 'away'


def test_missing_history_does_not_copy_ensemble_or_invent_a_forecast():
    result = saved_efficiency_fields(row({'ensemble_prob': 90}))
    assert result['efficiency_prob'] is None
    assert result['efficiency_correct'] is None
    assert 'No pregame' in result['efficiency_missing_reason']


def test_bad_snapshot_and_nonfinite_inputs_stay_unavailable():
    for raw in ('{bad', '[]', 'null'):
        record = row()
        record['efficiency_lock_card_json'] = raw
        assert saved_efficiency_fields(record)['efficiency_prob'] is None
    assert saved_efficiency_fields(row({'efficiency_prob': 'nan'}, float('inf')))['efficiency_prob'] is None


def test_draw_or_missing_final_is_not_graded():
    assert saved_efficiency_fields(row({'efficiency_prob': 60}, home=80, away=80))['efficiency_correct'] is None
    assert saved_efficiency_fields(row({'efficiency_prob': 60}, home=None))['efficiency_correct'] is None


def test_shared_pass_cannot_override_saved_efficiency_or_change_other_models():
    saved = saved_efficiency_fields(row({'efficiency_prob': 32.4}))
    game = {'_ncaaw_saved_efficiency': saved, 'efficiency_prob': 99, 'elo_prob': 55}
    original = deepcopy(saved)
    _restore_saved_efficiency({'2026-12-14': {'games': [game]}})
    assert game['efficiency_prob'] == 32.4
    assert game['elo_prob'] == 55
    assert saved == original


@pytest.mark.parametrize('cached_age', [None, 0, 1000])
def test_local_results_route_renders_saved_efficiency_and_correct_grade(monkeypatch, cached_age):
    import sports.NCAAW as page
    root = Path(__file__).resolve().parents[1]
    day = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
        database = str(Path(folder) / 'results.sqlite')
        with sqlite3.connect(database) as conn:
            conn.execute('CREATE TABLE games (sport,game_id,game_date,home_team_id,away_team_id,home_score,away_score)')
            conn.execute('CREATE TABLE predictions (sport,game_id,win_probability,lock_card_json,lock_pl_spread)')
            conn.execute('INSERT INTO games VALUES (?,?,?,?,?,?,?)',
                         ('NCAAW', 'NCAAW_1', day, 'Home Team', 'Away Team', 80, 70))
            conn.execute('INSERT INTO predictions VALUES (?,?,?,?,?)',
                         ('NCAAW', 'NCAAW_1', .6, json.dumps({'efficiency_prob': 67.2}), -10))
        def connection():
            conn = sqlite3.connect(database)
            conn.row_factory = sqlite3.Row
            return conn
        def clear_efficiency(sport, daily, **kwargs):
            for bucket in daily.values():
                for game in bucket['games']:
                    game['efficiency_prob'] = None
                    game['efficiency_correct'] = None
            return {}
        def tally(daily, *args, **kwargs):
            assert args and args[0].time() == datetime.min.time()
            game = daily[day]['games'][0]
            assert game['efficiency_prob'] == 67.2
            assert game['efficiency_correct'] is True
            return dict(daily_tally={}, daily_tally_date=day, daily_tally_games=1,
                        weekly_tally={}, weekly_tally_date_range=day, weekly_tally_games=1,
                        weekly_start_dt=datetime.now(), weekly_end_dt=datetime.now(),
                        results_stale_notice=None)
        noop = lambda *args, **kwargs: None
        m = SimpleNamespace(
            _SPORT_MIN_LIVE_DATES={}, _SPORT_RESULTS_TTL_BY_SPORT={}, _SPORT_RESULTS_CACHE={},
            _results_date_query_active=lambda: False, _load_sport_season_snapshot=noop,
            _stats_from_season_snapshot=noop, _start_background_score_sync=noop,
            get_db_connection=connection, _predictions_prob_select_sql=lambda conn: 'p.win_probability',
            _results_season_bounds=lambda *args: (None, None),
            _sort_game_rows_by_date_desc=lambda rows: rows, _to_float_safe=lambda value: float(value),
            _normalize_game_date_key=lambda value: value,
            _model_probs_for_grading=lambda *args: (.6, .6, .6, .6, .6),
            _soccer_sport=SimpleNamespace(_apply_soccer_ml_grading=noop),
            _recent_result_dates=lambda *args, **kwargs: [day], _ou_stats=lambda *args: (0, 0, 0, 0, 0),
            _attach_book_odds_to_daily_results=noop, _cache_market_lines_for_results=noop,
            _attach_engine_odds_to_daily_results=noop, _compute_spread_total_for_daily=clear_efficiency,
            compute_overall_stats_from_daily=lambda *args: {},
            _merge_snapshot_efficiency_into_overall=lambda stats, sport: stats,
            _finalize_daily_result_cards=clear_efficiency,
            _build_season_performance_summary=lambda *args: {},
            compute_roi_for_range=lambda *args: {}, _compute_results_tally_bundle=tally,
            build_roi_cards=lambda *args: {}, _results_page_meta=lambda sport: {},
            _results_page_date_kwargs=lambda daily, dates: {'daily_results': daily},
            SPORTS={'NCAAW': {'name': 'NCAAW'}}, SPORT_BG_IMAGES={}, SPORT_SEO_SLUGS={},
            _SPORT_RESULTS_SLUGS={}, logger=logging.getLogger('ncaaw-test'),
            render_template_string=render_template_string, _daily_results_game_count=lambda daily: 1,
            _results_page_html_usable=lambda html: True, _trim_cache=noop,
        )
        m.DAILY_RESULTS_TEMPLATE = """{% for bucket in daily_results.values() %}{% for card in bucket.games %}
{% set is_results=true %}{% set is_final=true %}{% set is_premium=true %}
{% set home_score=card.home_score %}{% set away_score=card.away_score %}
{% set home_wins=true %}{% set away_wins=false %}{% set actual_total=150 %}
{% set conf_models=[{'key':'efficiency','name':'Efficiency','prob':card.efficiency_prob,'correct':card.efficiency_correct}] %}
{% include 'includes/game_card_body.html' %}{% endfor %}{% endfor %}"""
        if cached_age is not None:
            old_html = '<div class="game-card">Efficiency N/A</div>'
            m._SPORT_RESULTS_CACHE['NCAAW_daily_results_html_v3'] = {
                'ts': time.time() - cached_age, 'html': old_html,
            }
            m._stale_page_cache_get = lambda *args: (old_html, cached_age)
        monkeypatch.setattr(page, 'main', lambda: m)
        app = Flask('ncaaw-efficiency-test')
        app.jinja_loader = ChoiceLoader([
            FileSystemLoader(root / 'sport_variants/ncaaw/templates'), FileSystemLoader(root / 'templates')])
        app.jinja_env.globals['team_logo_url'] = lambda *args: ''
        app.add_url_rule('/ncaaw-results', view_func=lambda: page.render_sport_results_page('NCAAW'))
        response = app.test_client().get('/ncaaw-results')
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert '67.2%' in html
        assert '✅' in html
        assert page.EFFICIENCY_RESULTS_MARKER in html
        with sqlite3.connect(database) as conn:
            assert json.loads(conn.execute('SELECT lock_card_json FROM predictions').fetchone()[0]) == {'efficiency_prob': 67.2}


@pytest.mark.parametrize('storage', ['memory', 'disk'])
@pytest.mark.parametrize('compatible', [False, True])
def test_ncaaw_variant_rejects_pre_efficiency_saved_cards(monkeypatch, storage, compatible):
    import importlib.util
    root = Path(__file__).resolve().parents[1]
    path = root / 'sport_variants/ncaaw/isolate_checker_fixes.py'
    spec = importlib.util.spec_from_file_location('ncaaw_cache_regression', path)
    cache = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cache)
    monkeypatch.setattr(cache, '_schedule_served_refresh', lambda *args: None)
    key = cache.results_serve_key('NCAAW')
    html = cache._REPAIRED_MARK + '<div class="game-card">' + 'x' * 600 + '</div>'
    if compatible:
        from sports.NCAAW import EFFICIENCY_RESULTS_MARKER
        html += EFFICIENCY_RESULTS_MARKER
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
        monkeypatch.setattr(cache, '_CARDS_CACHE_DIR', Path(folder))
        if storage == 'memory':
            cache._SERVED[key] = (time.time(), html)
        else:
            cache._served_path(key).write_text(html)
        assert cache.lookup_served_results(key) == (html if compatible else '')
