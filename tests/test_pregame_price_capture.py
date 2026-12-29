import ast
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3

import price_snapshots as prices
from tests.test_full_slate_market_integrity import extract

ROOT = Path(__file__).resolve().parents[1]


def test_upcoming_uses_actual_current_schema_and_retains_known_start():
    tomorrow = (datetime.now(prices.ET).date() + timedelta(days=1)).isoformat()
    start = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    with sqlite3.connect(":memory:") as conn:
        conn.execute("CREATE TABLE predictions(game_id,game_date,home_team_id,away_team_id,league,sport,lock_card_json)")
        conn.execute("CREATE TABLE games(game_id,sport,home_score,away_score,status)")
        conn.execute("INSERT INTO predictions VALUES(?,?,?,?,?,?,?)",
                     ("NBA_1", tomorrow, "Home", "Away", "NBA", "NBA", json.dumps({"event_date": start})))
        rows = prices._upcoming(conn, "NBA")
    assert len(rows) == 1
    assert rows[0]["event_date"] == start


def test_upcoming_excludes_final_games_even_when_scores_are_missing():
    tomorrow = (datetime.now(prices.ET).date() + timedelta(days=1)).isoformat()
    with sqlite3.connect(":memory:") as conn:
        conn.execute("CREATE TABLE predictions(game_id,game_date,home_team_id,away_team_id,league,sport)")
        conn.execute("CREATE TABLE games(game_id,sport,home_score,away_score,status)")
        conn.execute("INSERT INTO predictions VALUES(?,?,?,?,?,?)", ("NBA_1", tomorrow, "Home", "Away", "NBA", "NBA"))
        conn.execute("INSERT INTO games VALUES(?,?,?,?,?)", ("NBA_1", "NBA", None, None, "final"))
        assert prices._upcoming(conn, "NBA") == []


def test_known_started_game_cannot_capture_a_poststart_price():
    game = {"game_date": datetime.now(prices.ET).date().isoformat(),
            "event_date": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()}
    assert prices._not_started(game) is False


def test_started_game_cannot_overwrite_current_book_lines(monkeypatch):
    from unittest.mock import Mock
    connect = Mock(side_effect=AssertionError("Must not open a write connection"))
    monkeypatch.setattr(prices, "_db_path", "unused")
    monkeypatch.setattr(prices, "_connect", connect)
    game = {"game_id": "NBA_finished", "game_date": datetime.now(prices.ET).date().isoformat(),
            "event_date": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()}
    assert prices.save_book_line("NBA", game, {"home_moneyline": -150, "away_moneyline": 130}) is False
    connect.assert_not_called()


def test_legacy_predictions_score_column_is_still_supported():
    tomorrow = (datetime.now(prices.ET).date() + timedelta(days=1)).isoformat()
    with sqlite3.connect(":memory:") as conn:
        conn.execute("CREATE TABLE predictions(game_id,game_date,home_team_id,away_team_id,league,sport,actual_home_score)")
        conn.execute("INSERT INTO predictions VALUES(?,?,?,?,?,?,?)", ("NBA_1", tomorrow, "Home", "Away", "NBA", "NBA", None))
        assert len(prices._upcoming(conn, "NBA")) == 1


def snapshotter():
    tree = ast.parse((ROOT / "NHL77FINAL.py").read_text())
    keys = next(ast.literal_eval(node.value) for node in tree.body
                if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_LOCK_CARD_KEYS" for t in node.targets))
    return extract({"_snapshot_lock_card"}, namespace={"_LOCK_CARD_KEYS": keys})["_snapshot_lock_card"]


def test_first_forecast_snapshot_keeps_real_start_source_and_all_side_prices():
    card = {"ensemble_prob": 60, "event_date": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
            "spread_price_home": -120, "spread_price_away": 105,
            "total_over_price": -115, "total_under_price": -105,
            "book_odds_source": "ESPN", "book_home_moneyline": -200}
    before = deepcopy(card)
    snapshot = snapshotter()(card)
    assert all(snapshot.get(key) == value for key, value in card.items())
    assert datetime.fromisoformat(snapshot["published_at"]).tzinfo is not None
    assert card == before


def test_first_forecast_cannot_be_published_after_verified_start():
    card = {"ensemble_prob": 60,
            "event_date": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()}
    assert snapshotter()(card) is None


def test_new_schedule_metadata_alone_does_not_become_a_forecast():
    assert snapshotter()({
        "event_date": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
        "book_provider": "DraftKings",
    }) is None
