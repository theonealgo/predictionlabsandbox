import ast
from datetime import date
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile

from flask import Flask
import pytest

from results_roi import entry, settle, finish, report, render_report, install, legacy_range, augment


@pytest.fixture
def database():
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
        path = Path(folder) / "results.sqlite"
        with sqlite3.connect(path) as conn:
            conn.execute("CREATE TABLE predictions(sport,game_id,game_date,home_team_id,away_team_id,"
                         "lock_card_json,lock_pl_spread,lock_pl_total,lock_xs_spread,lock_xs_total)")
            conn.execute("CREATE TABLE games(sport,game_id,game_date,home_team_id,away_team_id,"
                         "home_score,away_score,status)")
            conn.execute("CREATE TABLE price_snapshots(sport,game_id,game_date,captured_at,spread,total,"
                         "spread_price_home,spread_price_away,over_price,under_price,provider)")
        yield path


def add_game(database, sport="NCAAW", gid="1", day="2026-12-14", snapshot=None,
             lines=(8, 215, 2, 195), scores=(110, 100), final_gid=None):
    snapshot = {
        "ensemble_prob": 60, "book_spread": -5, "book_total": 205,
        "book_home_moneyline": -200, "book_away_moneyline": 175,
        "spread_price_home": -120, "spread_price_away": 105,
        "total_over_price": -115, "total_under_price": -105,
        "book_odds_source": "ESPN",
    } if snapshot is None else snapshot
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO predictions VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (sport, gid, day, "Home", "Away", json.dumps(snapshot), *lines))
        conn.execute("INSERT INTO games VALUES (?,?,?,?,?,?,?,?)",
                     (sport, final_gid or gid, day, "Home", "Away", *scores, "final"))


def test_unit_returns_use_actual_positive_negative_odds_and_pushes():
    row = entry()
    settle(row, "win", 150)
    settle(row, "win", -200)
    settle(row, "loss", -110)
    settle(row, "push", -110)
    finish(row)
    assert row["units_won"] == 1
    assert row["units_risked"] == 4
    assert row["roi_pct"] == 25


def test_unpriced_outcomes_do_not_become_flat_unit_roi():
    row = entry()
    settle(row, "win", None)
    settle(row, "loss", None)
    assert finish(row)["roi_pct"] is None
    assert row["wins"] == row["losses"] == 1
    assert row["units_risked"] == 0
    assert "prices" in row["reason"]


def test_unlabelled_legacy_default_prices_are_not_verified_book_prices(database):
    add_game(database, snapshot={"ensemble_prob": 60, "book_spread": -5,
                                "book_total": 205, "book_home_moneyline": -108,
                                "book_away_moneyline": -108, "spread_price_home": -110})
    rows = report(database, "NCAAW", date(2026, 12, 15))["Season"]
    assert rows[("Moneyline", "Market Consensus")]["graded"] == 1
    assert rows[("Moneyline", "Market Consensus")]["roi_pct"] is None
    assert rows[("Spread", "Prediction Lab")]["roi_pct"] is None


def test_pl_and_xsharp_have_independent_spread_and_total_roi(database):
    add_game(database)
    result = report(database, "NCAAW", date(2026, 12, 15))
    for window in ("Last Night", "Last 7 Days", "Season"):
        rows = result[window]
        assert rows[("Spread", "Prediction Lab")]["wins"] == 1
        assert rows[("Spread", "XSharp")]["losses"] == 1
        assert rows[("Total", "Prediction Lab")]["wins"] == 1
        assert rows[("Total", "XSharp")]["losses"] == 1
        assert rows[("Spread", "Prediction Lab")]["roi_pct"] == 83.33
        assert rows[("Spread", "XSharp")]["roi_pct"] == -100
        assert rows[("Moneyline", "Market Consensus")]["roi_pct"] == 50


def test_date_windows_do_not_copy_last_seven_to_season(database):
    add_game(database)
    add_game(database, gid="old", day="2026-11-30", scores=(95, 100))
    rows = report(database, "NCAAW", date(2026, 12, 15))
    assert rows["Last Night"][("Spread", "Prediction Lab")]["graded"] == 1
    assert rows["Last 7 Days"][("Spread", "Prediction Lab")]["graded"] == 1
    assert rows["Season"][("Spread", "Prediction Lab")]["graded"] == 2


def test_push_is_not_a_loss_and_model_equal_market_is_no_selection(database):
    add_game(database, scores=(105, 100))
    rows = report(database, "NCAAW", date(2026, 12, 15))["Last Night"]
    assert rows[("Spread", "Prediction Lab")]["pushes"] == 1
    assert rows[("Total", "XSharp")]["pushes"] == 1
    assert rows[("Spread", "Prediction Lab")]["roi_pct"] == 0


def test_missing_model_is_never_cloned(database):
    add_game(database, lines=(None, None, 2, 195))
    rows = report(database, "NCAAW", date(2026, 12, 15))["Last Night"]
    assert rows[("Spread", "Prediction Lab")]["graded"] == 0
    assert rows[("Total", "Prediction Lab")]["graded"] == 0
    assert rows[("Spread", "XSharp")]["graded"] == 1


def test_kalshi_prices_are_not_claimed_as_sportsbook_roi(database):
    add_game(database, snapshot={"ensemble_prob": 60, "book_home_moneyline": -150,
                                "book_odds_source": "ESPN / Kalshi prediction market"})
    row = report(database, "NCAAW", date(2026, 12, 15))["Season"][("Moneyline", "Market Consensus")]
    assert row["roi_pct"] is None
    assert row["missing_odds"] == 1


def test_postgame_prices_are_not_used(database):
    add_game(database, snapshot={})
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO price_snapshots VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     ("NCAAW", "1", "2026-12-14", "2026-12-15T02:00:00Z",
                      -5, 205, -120, 105, -115, -105, "DraftKings"))
    assert report(database, "NCAAW", date(2026, 12, 15))["Season"][("Spread", "Prediction Lab")]["graded"] == 0


def test_saved_pregame_prices_can_fill_missing_market_fields(database):
    add_game(database, snapshot={})
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO price_snapshots VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     ("NCAAW", "1", "2026-12-14", "2026-12-13T20:00:00Z",
                      -5, 205, -120, 105, -115, -105, "DraftKings"))
    assert report(database, "NCAAW", date(2026, 12, 15))["Season"][("Spread", "Prediction Lab")]["roi_pct"] == 83.33


def test_nhl_alternate_ids_require_unambiguous_matching_teams_and_date(database):
    add_game(database, sport="NHL", final_gid="schedule_1")
    assert report(database, "NHL", date(2026, 12, 15))["Season"][("Spread", "Prediction Lab")]["graded"] == 1
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO games SELECT sport,'duplicate',game_date,home_team_id,away_team_id,home_score,away_score,status FROM games")
    assert report(database, "NHL", date(2026, 12, 15))["Season"][("Spread", "Prediction Lab")]["graded"] == 0


def test_reports_do_not_write_database_and_show_all_requested_rows(database):
    add_game(database)
    before = hashlib.sha256(database.read_bytes()).hexdigest()
    html = render_report(report(database, "NCAAW", date(2026, 12, 15)))
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before
    for text in ("Last Night", "Last 7 Days", "Season", "Prediction Lab", "XSharp", "Priced / Graded"):
        assert text in html
    assert "No saved forecast" in html
    assert "N/A" in html


def test_empty_results_pages_never_gain_an_invented_report_and_dogs_is_unchanged(database):
    app = Flask("results-roi-local")
    for path in ("/nba-results", "/ncaaw-results", "/nhl-results", "/ufc-results", "/golf-results",
                 "/dogs", "/dogs-picks", "/nba-picks"):
        app.add_url_rule(path, endpoint=path, view_func=lambda: "<html><main>Original</main></html>")
    install(app, database)
    with app.test_client() as client:
        for path in ("/nba-results", "/nhl-results", "/ufc-results", "/golf-results",
                     "/ncaaw-results", "/dogs", "/dogs-picks", "/nba-picks"):
            assert client.get(path).data == b"<html><main>Original</main></html>"


def test_existing_grade_roi_is_not_win_percentage_and_not_flat_units():
    daily = {"2026-12-14": {"games": [{
        "home_score": 110, "away_score": 100, "ens_prob": 60,
        "ens_correct": True, "book_home_moneyline": -200,
    }]}}
    assert legacy_range(daily)["moneyline"]["roi_pct"] == 50
    tree = ast.parse((Path(__file__).resolve().parents[1] / "NHL77FINAL.py").read_text())
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef)
             and node.name in ("build_roi_cards", "_align_roi_entry_flat")]
    env = {}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "ROI", "exec"), env)
    result = legacy_range(daily)
    assert env["build_roi_cards"](result, result, result, win_pct_primary=True)["moneyline"]["daily"]["roi"] == "+50.00%"
    original = result["moneyline"].copy()
    assert env["_align_roi_entry_flat"](original, 20, 30) == original


def test_price_for_a_different_spread_cannot_price_the_published_selection(database):
    add_game(database, snapshot={"book_spread": -5})
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO price_snapshots VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     ("NCAAW", "1", "2026-12-14", "2026-12-13T20:00:00Z",
                      -7, 205, -120, 105, -115, -105, "DraftKings"))
    row = report(database, "NCAAW", date(2026, 12, 15))["Season"][("Spread", "Prediction Lab")]
    assert row["wins"] == 1
    assert row["roi_pct"] is None


def test_unrecognized_markup_is_not_rewritten_to_a_nonexistent_report(database):
    html = '<main><p>Accuracy 60%</p><span>ROI +20.0%</span></main>'
    result = augment(html, "NBA", database)
    assert "Accuracy 60%" in result
    assert result == html
    assert "see Model Results" not in result
    assert augment(result, "NBA", database) == result


def test_wnba_does_not_gain_models_it_never_published(database):
    html = render_report(report(database, "WNBA", date(2026, 12, 15)))
    assert "Grinder2" not in html
    assert "Takedown" not in html
    assert "Prediction Lab" in html and "XSharp" in html
