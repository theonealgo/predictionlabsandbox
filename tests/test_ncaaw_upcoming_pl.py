import ast
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from unittest.mock import Mock

from flask import Flask, render_template_string
from jinja2 import FileSystemLoader
import pytest

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 15, 10, tzinfo=timezone.utc)


def card(**extra):
    return {
        'home_team_id': 'Clemson Tigers', 'away_team_id': 'Western Carolina Catamounts',
        'event_date': '2026-12-15T23:00:00Z', 'home_score': None, 'away_score': None,
        'stored_lock_xs_spread': 8, 'stored_lock_xs_total': 153,
        'xgb_spread': 8, 'xgb_total': 153, 'our_spread': 8, 'our_total': 153,
        **extra,
    }


def attach(game, predictor, sport='NCAAW'):
    from sports.NCAAW import attach_upcoming_pl_projection
    return attach_upcoming_pl_projection(game, sport, lambda sport: predictor, now=NOW)


def test_existing_pl_pipeline_is_not_blocked_by_locked_xsharp():
    game = card()
    predictor = Mock()
    predictor.predict_score.return_value = (63.4, 62.0, 1.4, 125.5)
    assert attach(game, predictor)
    assert game['our_spread'] == 1.5
    assert game['our_total'] == 125.5
    assert (game['xgb_spread'], game['xgb_total']) == (8, 153)
    predictor.predict_score.assert_called_once_with(
        'Clemson Tigers', 'Western Carolina Catamounts', 'NCAAW')
    app = Flask('ncaaw-pl-sign-test')
    app.jinja_loader = FileSystemLoader(ROOT / 'templates')
    with app.app_context():
        rendered = render_template_string(
            "{% from 'includes/score_macros.html' import fmt_spread_line %}"
            "{{ fmt_spread_line(game.our_spread, game.home_team_id, game.away_team_id) }}", game=game)
    assert 'Clemson Tigers' in rendered
    assert '-1.5' in rendered
    assert 'Western Carolina Catamounts' not in rendered


@pytest.mark.parametrize('extra', [
    {'home_score': 0}, {'away_score': 0},
    {'event_date': '2026-12-15T09:00:00Z'}, {'event_date': None},
    {'event_date': '2026-12-15'}, {'event_date': 'invalid'},
])
def test_started_final_or_unverified_games_are_never_regenerated(extra):
    game = card(**extra)
    before = deepcopy(game)
    predictor = Mock()
    assert not attach(game, predictor)
    assert game == before
    predictor.predict_score.assert_not_called()


@pytest.mark.parametrize('snapshot', [False, True])
def test_independent_pl_locks_and_numeric_zero_survive(snapshot):
    extra = {'stored_lock_pl_spread': 0, 'stored_lock_pl_total': 140}
    if snapshot:
        extra = {'lock_card_json': json.dumps({'our_spread': 0, 'our_total': 140})}
    game = card(**extra)
    predictor = Mock()
    assert not attach(game, predictor)
    predictor.predict_score.assert_not_called()


def test_partial_pl_lock_is_preserved_and_only_missing_total_is_generated():
    game = card(stored_lock_pl_spread=0, our_spread=0)
    predictor = Mock()
    predictor.predict_score.return_value = (63.4, 62.0, 1.4, 125.5)
    assert attach(game, predictor)
    assert game['our_spread'] == 0
    assert game['our_total'] == 125.5


def test_missing_genuine_inputs_do_not_copy_other_model_or_change_card():
    game = card()
    before = deepcopy(game)
    predictor = Mock()
    predictor.predict_score.return_value = (None, None, None, None)
    assert not attach(game, predictor)
    assert game == before


def test_other_sports_do_not_run_ncaaw_generation():
    game = card()
    before = deepcopy(game)
    predictor = Mock()
    assert not attach(game, predictor, sport='NCAAB')
    assert game == before
    predictor.predict_score.assert_not_called()


def test_ncaaw_loader_attaches_after_restore_before_display_or_persistence():
    tree = ast.parse((ROOT / 'NHL77FINAL.py').read_text())
    loaders = [n for n in tree.body if isinstance(n, ast.FunctionDef)
               and n.name.startswith('get_upcoming_predictions')]
    calls = {n.name: [c for c in ast.walk(n) if isinstance(c, ast.Call)
                     and isinstance(c.func, ast.Name) and c.func.id == 'attach_upcoming_pl_projection']
             for n in loaders}
    assert len(calls['get_upcoming_predictions__ncaaw']) == 1
    assert all(not nodes for name, nodes in calls.items() if name != 'get_upcoming_predictions__ncaaw')
