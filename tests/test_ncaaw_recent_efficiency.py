import ast
from copy import deepcopy
from datetime import datetime
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace

from flask import Flask, current_app, jsonify
import pytest

ROOT = Path(__file__).resolve().parents[1]


def load_function(path, name, env):
    tree = ast.parse(path.read_text())
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    node.decorator_list = []
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), 'exec'), env)
    return env[name]


@pytest.mark.parametrize('cached', [None, 'memory', 'disk'])
@pytest.mark.parametrize('recorded', [False, True])
def test_react_ncaaw_results_uses_only_saved_efficiency(monkeypatch, cached, recorded):
    from sport_variant import _VariantModule
    spec = importlib.util.spec_from_file_location('recent_efficiency_test', ROOT / 'picks_recent_results.py')
    recent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(recent)
    proxy = _VariantModule('picks_recent_results', str(ROOT / 'picks_recent_results.py'), {
        'ncaaw': str(ROOT / 'sport_variants/ncaaw/picks_recent_results.py'),
    })
    object.__getattribute__(proxy, '_pv_loaded')['default'] = recent
    day = '2026-12-14'
    games = [
        {'game_id': 'saved', 'home_score': 80, 'away_score': 70, 'home_win': True},
        {'game_id': 'missing', 'home_score': 80, 'away_score': 70, 'home_win': True},
    ]
    daily = {day: {'games': games}}
    def shared_pass(sport, daily, **kwargs):
        for bucket in daily.values():
            for game in bucket['games']:
                game['efficiency_prob'] = None
                game['efficiency_correct'] = None
        return {}
    def tally(daily, *args, **kwargs):
        graded = [g['efficiency_correct'] for b in daily.values() for g in b['games']
                  if g.get('efficiency_correct') is not None]
        return {'games': 2, 'efficiency': {'total': len(graded), 'correct': sum(graded)}}
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
        folder = Path(folder)
        database = folder / 'recorded.sqlite'
        with sqlite3.connect(database) as conn:
            conn.execute('CREATE TABLE predictions(sport,game_id,lock_card_json,lock_pl_spread)')
            if recorded:
                conn.execute('INSERT INTO predictions VALUES(?,?,?,?)',
                             ('NCAAW', 'saved', json.dumps({'efficiency_prob': 32.4}), 10))
        site = SimpleNamespace(
            DATABASE=str(database),
            _banner_daily_results_for_range=lambda *args, **kwargs: deepcopy(daily),
            _compute_spread_total_for_daily=shared_pass,
            compute_daily_model_tally=tally, compute_model_tally_for_range=tally,
            parse_date=datetime.fromisoformat,
        )
        site._web_results_html = load_function(
            ROOT / 'NHL77FINAL.py', '_web_results_html', {})
        monkeypatch.setitem(sys.modules, 'NHL77FINAL', site)
        monkeypatch.setitem(sys.modules, 'picks_recent_results', proxy)
        monkeypatch.setitem(sys.modules, 'results_roi', SimpleNamespace(augment=lambda html, *args: html))
        monkeypatch.setitem(sys.modules, 'model_disclosure_privacy',
                            SimpleNamespace(strip_model_disclosures=lambda html: html))
        monkeypatch.setattr(recent, '_DISK_DIR', folder)
        monkeypatch.setattr(recent, '_yesterday_et', lambda: datetime(2026, 12, 14))
        if cached == 'memory':
            recent._CACHE['NCAAW'] = (recent.time.time(), 'OLD EFFICIENCY N/A', '')
        elif cached == 'disk':
            recent._save_disk('NCAAW', 'OLD EFFICIENCY N/A', '')
        view = load_function(ROOT / 'web_api.py', 'api_results', {
            '_sport_for': lambda slug: 'NCAAW', 'jsonify': jsonify, 'current_app': current_app,
        })
        app = Flask('ncaaw-recent-api-test')
        app.testing = True
        app.add_url_rule('/api/web/sports/ncaaw-picks/results', view_func=lambda: view('ncaaw-picks'))
        response = app.test_client().get('/api/web/sports/ncaaw-picks/results')
        assert response.status_code == 200
        html = response.get_json()['html']
        if recorded:
            assert '<th>Efficiency</th><td>0.0% · 0-1</td>' in html
        else:
            assert '<th>Efficiency</th><td>N/A — No saved pregame Efficiency forecast' in html
        assert 'OLD EFFICIENCY' not in html


def test_ncaaw_recent_efficiency_never_copies_ensemble(monkeypatch):
    spec = importlib.util.spec_from_file_location('recent_efficiency_no_ensemble', ROOT / 'picks_recent_results.py')
    recent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(recent)
    daily = {'2026-12-14': {'games': [{'ens_prob': 90, 'home_win': True}]}}
    recent._fill_efficiency_and_grades('NCAAW', daily)
    assert daily['2026-12-14']['games'][0].get('efficiency_prob') is None


def test_unreadable_saved_efficiency_clears_substitutes_without_creating_database():
    from sports.NCAAW import attach_saved_efficiency
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
        path = Path(folder) / 'absent.sqlite'
        game = {'game_id': 'missing', 'efficiency_prob': 99, 'efficiency_correct': True,
                'elo_prob': 61, 'home_score': 80, 'away_score': 70}
        attach_saved_efficiency(path, {'2026-12-14': {'games': [game]}})
        assert game['efficiency_prob'] is None
        assert game['efficiency_correct'] is None
        assert game['elo_prob'] == 61
        assert 'could not be read' in game['efficiency_missing_reason']
        assert not path.exists()


def test_other_sport_efficiency_and_memory_report_behavior_unchanged():
    spec = importlib.util.spec_from_file_location('recent_efficiency_other_sport', ROOT / 'picks_recent_results.py')
    recent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(recent)
    daily = {'2026-12-14': {'games': [{'ens_prob': 90, 'home_win': True}]}}
    recent._fill_efficiency_and_grades('NBA', daily)
    assert daily['2026-12-14']['games'][0]['efficiency_prob'] == 89.9
    recent._CACHE['NBA'] = (recent.time.time(), 'EXISTING NBA REPORT', '')
    assert recent._cached_recent('NBA') == ('EXISTING NBA REPORT', '')
