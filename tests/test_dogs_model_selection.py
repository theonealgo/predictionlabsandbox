import hashlib
from pathlib import Path

from dogs_tracker.scan import _ml_dog_rows, _spread_dog_rows
import pytest


def spreads(pl, xs, book_spread=-5, *, card=None, home_ml=-170, away_ml=150):
    row = {'lock_pl_spread': pl, 'lock_xs_spread': xs,
           'win_probability': .9, 'xgboost_home_prob': .9}
    return _spread_dog_rows(
        'NBA', 'NBA_1', '2026-12-15', 'Home', 'Away', row, card or {},
        {'spread': book_spread, 'home_ml': home_ml, 'away_ml': away_ml,
         'spread_price_home': -115, 'spread_price_away': 105, 'source': 'price_snapshots'}, 'saved')


def test_scanner_only_changes_authorized_nba_xsharp_spread_gate():
    root = Path(__file__).resolve().parents[1]
    text = (root / 'dogs_tracker/scan.py').read_text()
    addition = (
        '        if sport == "NBA" and mid == "xgboost":\n'
        '            if abs(proj) < 1e-9:\n'
        '                continue\n'
        '            fav_home = proj > 0\n'
        '        elif mid == "xgboost":\n'
    )
    original = text.replace(addition, '        if mid == "xgboost":\n')
    assert hashlib.sha256(original.encode()).hexdigest() == (
        '6daad2f7fca6265f9bbe4068d47da2d530d059fad65f931fb3bcca37da365588'
    )


@pytest.mark.parametrize('line', [0, None])
def test_pickem_or_missing_market_has_no_spread_underdog(line):
    assert spreads(2, 2, book_spread=line) == []


def test_existing_xsharp_plus_money_rule_and_no_plus_money_exclusion_unchanged():
    args = ('NBA', 'NBA_1', '2026-12-15', 'Home', 'Away', {}, {'xgb_prob': 20})
    assert _ml_dog_rows(*args, {'home_ml': -170, 'away_ml': 150}, 'saved')[0]['model_id'] == 'xgboost'
    assert _ml_dog_rows(*args, {'home_ml': -115, 'away_ml': -105}, 'saved') == []


def test_denver_portland_xsharp_spread_is_not_vetoed_by_its_moneyline_lean():
    row = {'lock_pl_spread': 1.5, 'lock_xs_spread': 3.0,
           'xgboost_home_prob': .3129999923706055, 'win_probability': .437}
    snapshot = {'xgb_spread': 3.0, 'xgb_prob': '31.3', 'ensemble_prob': 43.7}
    rows = _spread_dog_rows(
        'NBA', 'NBA_401910116', '2026-12-15',
        'Portland Trail Blazers', 'Denver Nuggets', row, snapshot,
        {'spread': 1.5, 'home_ml': 105, 'away_ml': -124}, 'recorded')
    picks = [p for p in rows if p['model_id'] == 'xgboost']
    assert len(picks) == 1
    assert picks[0]['pick_side'] == 'HOME'
    assert picks[0]['selection'] == 'Portland Trail Blazers +1.5'


def test_away_nba_xsharp_spread_also_uses_its_own_projection():
    rows = _spread_dog_rows(
        'NBA', 'NBA_away', '2026-12-15', 'Home', 'Away',
        {'lock_pl_spread': -1.5, 'lock_xs_spread': -3.0, 'xgboost_home_prob': .7},
        {}, {'spread': -1.5, 'home_ml': -124, 'away_ml': 105}, 'recorded')
    assert any(p['model_id'] == 'xgboost' and p['pick_side'] == 'AWAY' for p in rows)
